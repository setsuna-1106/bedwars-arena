"""L2 shared PPO rollout, passive seats, checkpointing and frozen evaluation."""
from copy import deepcopy
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import importlib.util
import json
import tempfile
import unittest
from unittest.mock import patch

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.cli import main
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import L2MatchRunner
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from test_l2_life import LIMITS
from test_l2_runner import Policy
from test_l2_s3_engine import req

HAS_NUMPY=importlib.util.find_spec('numpy') is not None
if HAS_NUMPY:
    import numpy as np
    from bedwars_arena.training.l2_checkpoint import load_l2_checkpoint, save_l2_checkpoint
    from bedwars_arena.training.l2_model import PPOConfig, initial_parameters, parameter_hash
    from bedwars_arena.training.l2_policy import L2PPOPolicy
    from bedwars_arena.training.l2_trainer import L2PPOTrainer
    from bedwars_arena.training.l2_trajectory import trajectory

@unittest.skipUnless(HAS_NUMPY,'NumPy is an optional training dependency')
class L2PPOTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def trainer(self):
        return L2PPOTrainer(self.definitions,seed=101,limits=LIMITS,episode_limit_ticks=2,
                            config=PPOConfig(epochs=1,minibatch_size=6))

    def test_real_shared_episode_update_checkpoint_resume_and_frozen_evaluation(self):
        trainer=self.trainer();episode=trainer.collect_episode(learner_team='green')
        self.assertEqual((episode['samples'],episode['tick'],episode['truncated']),(6,2,True))
        self.assertEqual(len(episode['seat_decisions']),3);self.assertEqual(episode['excluded_fallback_seats'],[])
        self.assertEqual(set(episode['seat_final_rewards'].values()),{0})
        first=trainer.model_sha256;updated=trainer.update()
        self.assertEqual(updated['samples'],6);self.assertNotEqual(first,trainer.model_sha256)
        with tempfile.TemporaryDirectory(prefix='l2-ppo-') as directory:
            root=Path(directory);checkpoint=save_l2_checkpoint(trainer,root/'checkpoint')
            restored=load_l2_checkpoint(checkpoint,self.definitions)
            self.assertEqual(restored.model_sha256,trainer.model_sha256)
            self.assertEqual((restored.episodes,restored.updates),(1,1))
            self.assertEqual(restored.rng.bit_generator.state,trainer.rng.bit_generator.state)
            with self.assertRaises(FileExistsError): save_l2_checkpoint(trainer,checkpoint)
            left=trainer.collect_episode(learner_team='blue');right=restored.collect_episode(learner_team='blue')
            for key in ('seed_hex','world_seed_hex','seat_policy_seed_hex','seat_decisions','samples'):
                self.assertEqual(left[key],right[key])
            np.testing.assert_array_equal(trainer.pending[0]['features'],restored.pending[0]['features'])
            self.assertEqual(trainer.pending[0]['action'],restored.pending[0]['action'])
            trainer.update();restored.update();self.assertEqual(trainer.model_sha256,restored.model_sha256)
            before=restored.model_sha256;rng=deepcopy(restored.rng.bit_generator.state)
            report=restored.evaluate(seeds=[23],learner_teams=['red'])
            self.assertEqual(report['counts']['truncated'],1);self.assertEqual(report['model_sha256'],before)
            self.assertEqual(restored.model_sha256,before);self.assertEqual(restored.rng.bit_generator.state,rng)

    def test_checkpoint_rejects_pending_rollout_legacy_and_tampering(self):
        trainer=self.trainer();trainer.collect_episode()
        with tempfile.TemporaryDirectory(prefix='l2-ppo-invalid-') as directory:
            root=Path(directory)
            with self.assertRaisesRegex(ValueError,'after updating'): save_l2_checkpoint(trainer,root/'pending')
            trainer.update();checkpoint=save_l2_checkpoint(trainer,root/'checkpoint')
            manifest=checkpoint/'manifest.json';original=json.loads(manifest.read_text())
            edited=deepcopy(original);edited['kind']='l1-ppo-checkpoint'
            manifest.write_text(json.dumps(edited),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'Unsupported L2 checkpoint'): load_l2_checkpoint(checkpoint,self.definitions)
            edited=deepcopy(original);edited['last_update']['after_sha256']='wrong'
            manifest.write_text(json.dumps(edited),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'last update'): load_l2_checkpoint(checkpoint,self.definitions)
            manifest.write_text(json.dumps(original),encoding='utf-8')
            with (checkpoint/'parameters.npz').open('ab') as out: out.write(b'tampered')
            with self.assertRaisesRegex(ValueError,'file hash mismatch'): load_l2_checkpoint(checkpoint,self.definitions)

    def test_training_with_team_and_generator_preset_is_replayable_and_restored(self):
        preset={'source':'ppo-team-preset',
                'teams':{'red':{'upgrades':{'forge':1},
                                'trap_queue':[{'trap_type':'reveal','purchased_by':'red_1'}]}},
                'generators':{'north_iron':{'next_spawn_at':2}}}
        trainer=L2PPOTrainer(self.definitions,seed=101,limits=LIMITS,episode_limit_ticks=2,preset=preset,
                             config=PPOConfig(epochs=1,minibatch_size=6))
        with tempfile.TemporaryDirectory(prefix='l2-ppo-team-preset-') as directory:
            root=Path(directory);report=trainer.collect_episode(learner_team='red',output=root/'trace')
            self.assertTrue(report['truncated']);self.assertEqual(report['samples'],6)
            trace=read_trace(root/'trace');initial=trace['initial_snapshot']['world']['state']
            self.assertEqual(initial['teams']['red']['upgrades'],{'forge':1})
            self.assertEqual(initial['teams']['red']['trap_queue'][0]['trap_type'],'reveal')
            self.assertEqual(initial['generators']['north_iron']['next_spawn_at'],2)
            self.assertEqual(verify_trace(trace,self.definitions)['checked_ticks'],2)
            trainer.update();checkpoint=save_l2_checkpoint(trainer,root/'checkpoint')
            restored=load_l2_checkpoint(checkpoint,self.definitions)
            self.assertEqual(restored.preset,preset)
            self.assertEqual(restored.model_sha256,trainer.model_sha256)

    def test_eliminated_seat_receives_later_team_reward_and_tick_discount(self):
        preset={'beds':{team:False for team in ('red','blue','green','yellow')},'players':{
            'red_1':{'x':0,'z':0,'health':1,'protection_ticks':0},
            'red_2':{'x':3,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0},
            'blue_1':{'x':1,'z':0,'facing_x':-1,'facing_z':0,'health':1,'protection_ticks':0}}}
        world=L2MatchEngine.create(self.definitions,seed=8,limits=LIMITS,match_id='l2-ppo-passive',preset=preset)
        plan=ChangeSet.from_state(world.state)
        for pid in ['red_3','blue_2','blue_3']+[f'{team}_{i}' for team in ('green','yellow') for i in range(1,4)]:
            player=deepcopy(world.state['players'][pid]);player['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
            plan.players[pid]=player
        world.commit(plan);match=L2MatchBoundary(world,episode_limit_ticks=5)
        params=initial_parameters(np.random.default_rng(7))
        for array in params.values(): array.fill(0)
        params['actor_b'][0]=20;learner=L2PPOPolicy(params,version='passive-test',seed=7,deterministic=True)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']};policies['red_1']=learner
        policies['blue_1']=Policy(lambda obs,n:[req('blue-hit','attack',{})] if n==1 else [])
        policies['red_2']=Policy(lambda obs,n:[req('red-hit','attack',{})] if n==2 else [])
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000);summary=runner.run()
        self.assertEqual((summary['tick'],summary['result']['winner_team_id']),(2,'red'))
        self.assertEqual(match.state['players']['red_1']['life']['kind'],'eliminated')
        self.assertEqual(learner.end['reward'],1);self.assertEqual(len(learner.decisions),1)
        final=L2MatchBoundary.restore(match.snapshot(),self.definitions,world_type=L2MatchEngine).observe('red_1')
        samples=trajectory(learner,final,summary,PPOConfig(gamma_per_tick=0.9,epochs=1))
        self.assertAlmostEqual(samples[0]['reward'],1);self.assertAlmostEqual(samples[0]['return'],0.9)
        self.assertTrue(samples[0]['terminated']);self.assertFalse(samples[0]['truncated'])

    def test_runner_checkpoint_restores_ppo_sessions_and_rng(self):
        params=initial_parameters(np.random.default_rng(11))
        def policies():
            result=make_l2_script_policies(self.definitions)
            for index in (1,2,3):
                result[f'red_{index}']=L2PPOPolicy(params,version='l2-checkpoint',seed=index)
            return result
        world=L2MatchEngine.create(self.definitions,seed=9,limits=LIMITS,match_id='l2-ppo-live')
        runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=3),policies(),soft_timeout_ms=5000,
                             snapshot_interval_ticks=1)
        runner.decision_step();checkpoint=runner.checkpoint()
        resumed=L2MatchRunner.restore_checkpoint(checkpoint,self.definitions,policies())
        runner.run();resumed.run();self.assertEqual(runner.trace(),resumed.trace())
        for index in (1,2,3):
            a=runner.policies[f'red_{index}'];b=resumed.policies[f'red_{index}']
            self.assertEqual(a.rng.bit_generator.state,b.rng.bit_generator.state)
            self.assertEqual([item['action'] for item in a.decisions],[item['action'] for item in b.decisions])
            self.assertTrue(all(not value.flags.writeable for value in b.parameters.values()))

    def test_truncated_episode_bootstraps_local_value_without_terminal_reward(self):
        params=initial_parameters(np.random.default_rng(17))
        for array in params.values(): array.fill(0)
        params['value_b'][0]=0.25;learner=L2PPOPolicy(params,version='bootstrap-test',seed=7,deterministic=True)
        world=L2MatchEngine.create(self.definitions,seed=10,limits=LIMITS,match_id='l2-ppo-bootstrap')
        match=L2MatchBoundary(world,episode_limit_ticks=1)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']};policies['red_1']=learner
        summary=L2MatchRunner(match,policies,soft_timeout_ms=5000).run()
        final=L2MatchBoundary.restore(match.snapshot(),self.definitions,world_type=L2MatchEngine).observe('red_1')
        samples=trajectory(learner,final,summary,PPOConfig(gamma_per_tick=0.9,epochs=1))
        self.assertEqual(samples[0]['reward'],0);self.assertAlmostEqual(samples[0]['next_value'],0.25)
        self.assertAlmostEqual(samples[0]['return'],0.225)
        self.assertFalse(samples[0]['terminated']);self.assertTrue(samples[0]['truncated'])

    def test_fallback_seat_rollout_is_excluded_from_ppo_samples(self):
        trainer=L2PPOTrainer(self.definitions,seed=102,limits=LIMITS,episode_limit_ticks=2,soft_timeout_ms=50,
                             config=PPOConfig(epochs=1,minibatch_size=6))
        original=L2PPOPolicy.act;clock=[0.0]
        def slow_one(policy,observation):
            result=original(policy,observation)
            if observation['self_player_id']=='red_1' and observation['observed_tick']==0:clock[0]+=0.15
            return result
        with patch.object(L2PPOPolicy,'act',slow_one),patch('bedwars_arena.runner.l2_match.time.perf_counter',
                                                           side_effect=lambda:clock[0]):
            metrics=trainer.collect_episode()
        self.assertEqual(metrics['excluded_fallback_seats'],['red_1'])
        self.assertEqual(metrics['samples'],4)
        self.assertEqual({sample['player_id'] for sample in trainer.pending},{'red_2','red_3'})

    def test_cli_run_records_rollout_replays_and_resumes(self):
        with tempfile.TemporaryDirectory(prefix='l2-ppo-cli-') as directory:
            root=Path(directory);limits=root/'limits.json';limits.write_text(json.dumps(LIMITS),encoding='utf-8')
            output=StringIO()
            with redirect_stdout(output):
                status=main(['train-l2','--output',str(root/'first'),'--limits',str(limits),'--episode-limit','2',
                             '--epochs','1','--minibatch-size','6','--eval-games','1','--json'])
            first=json.loads(output.getvalue());self.assertEqual(status,0)
            self.assertEqual((first['episodes'],first['updates']),(1,1))
            self.assertEqual(first['evaluation']['model_sha256'],first['final_model_sha256'])
            self.assertEqual(verify_trace(read_trace(root/'first'/'episodes'/'episode-000001'))['checked_ticks'],2)
            with np.load(root/'first'/'rollouts'/'update-000001.npz',allow_pickle=False) as data:
                self.assertEqual(data['features'].shape[0],6);self.assertFalse(any(data[key].dtype.hasobject for key in data.files))
            checkpoint=root/'first'/'checkpoints'/'update-000001';output=StringIO()
            with redirect_stdout(output):
                status=main(['train-l2','--output',str(root/'next'),'--resume',str(checkpoint),'--eval-games','1'])
            resumed=json.loads(output.getvalue());self.assertEqual(status,0)
            self.assertEqual((resumed['episodes'],resumed['updates']),(2,2))
            self.assertEqual(resumed['initial_model_sha256'],first['final_model_sha256'])
            self.assertNotEqual(resumed['initial_model_sha256'],resumed['final_model_sha256'])
            with redirect_stderr(StringIO()),self.assertRaises(SystemExit):
                main(['train-l2','--output',str(root/'wrong'),'--resume',str(checkpoint),'--episode-limit','3'])
            self.assertFalse((root/'wrong').exists())


if __name__=='__main__': unittest.main()
