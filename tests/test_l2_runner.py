"""Twelve-seat L2 runner, policy boundary and recorded fallback behavior."""
from copy import deepcopy
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import L2MatchRunner
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.replay.verify import ReplayMismatch
from test_l2_life import LIMITS
from test_l2_s3_engine import req


class Policy:
    name='test-policy'; version='1'
    def __init__(self,fn=None): self.fn=fn; self.seen=[]; self.ended=[]; self.started=[]
    def on_start(self,context): self.started.append(context)
    def act(self,observation):
        self.seen.append(observation)
        return [] if self.fn is None else self.fn(observation,len(self.seen))
    def on_end(self,context): self.ended.append(context)


class StatefulPolicy(Policy):
    name='stateful-test-policy'
    def __init__(self): super().__init__(); self.count=0; self.restored=False
    def act(self,observation):
        self.seen.append(observation); self.count+=1
        direction={'x':1,'z':0} if self.count%2 else {'x':0,'z':1}
        return [req(f'turn-{self.count}','turn',direction)]
    def save_session(self): return {'count':self.count}
    def restore_session(self,state): self.count=state['count']; self.restored=True


class L2RunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def match(self,*,limit=3,interval=1,preset=None):
        world=L2MatchEngine.create(self.defs,seed=31,limits=LIMITS,match_id='runner',preset=preset)
        return L2MatchBoundary(world,episode_limit_ticks=limit,decision_interval=interval)

    def policies(self): return {row['player_id']:Policy() for row in self.defs.scenario.data['players']}

    def test_replay_progress_reports_only_verified_frames_and_suffix_count(self):
        runner=L2MatchRunner(self.match(limit=3),self.policies(),soft_timeout_ms=2000,snapshot_interval_ticks=1)
        runner.run();trace=runner.trace();progress=[]
        report=verify_trace(trace,self.defs,on_frame_verified=lambda tick,count:progress.append((tick,count)))
        self.assertEqual(progress,[(1,1),(2,2),(3,3)]);self.assertEqual(report['checked_ticks'],3)
        progress.clear()
        report=verify_trace(trace,self.defs,from_tick=2,on_frame_verified=lambda tick,count:progress.append((tick,count)))
        self.assertEqual(progress,[(3,1)]);self.assertEqual(report['verified_from_tick'],2)
        bad=deepcopy(trace);bad['frames'][1]['events'].append({'kind':'deliberate-mismatch'});progress.clear()
        with self.assertRaises(ReplayMismatch):
            verify_trace(bad,self.defs,on_frame_verified=lambda tick,count:progress.append((tick,count)))
        self.assertEqual(progress,[(1,1)])
        bad=deepcopy(trace);bad['summary']['tick']=4;progress.clear()
        with self.assertRaises(ReplayMismatch):
            verify_trace(bad,self.defs,on_frame_verified=lambda tick,count:progress.append((tick,count)))
        self.assertEqual(progress,[(1,1),(2,2),(3,3)])

    def test_twelve_sessions_receive_only_projections_and_k_stops_at_limit(self):
        match=self.match(limit=3,interval=2); policies=self.policies()
        runner=L2MatchRunner(match,policies,soft_timeout_ms=2000,snapshot_interval_ticks=1)
        self.assertEqual(runner.decision_step()['tick'],2)
        result=runner.decision_step()
        self.assertEqual((result['tick'],result['terminated'],result['truncated']),(3,False,True))
        self.assertEqual(len(runner.rounds),2); self.assertEqual(len(runner.frames),3)
        self.assertEqual([item['tick'] for item in runner.snapshots],[0,1,2,3])
        for pid,policy in policies.items():
            self.assertEqual(len(policy.seen),2); self.assertEqual(len(policy.ended),1)
            self.assertEqual(policy.ended[0]['reward'],0)
            for obs in policy.seen:
                self.assertEqual(obs['self_player_id'],pid)
                self.assertTrue(obs['action_required'])
                self.assertNotIn('execution',obs); self.assertNotIn('entities',obs)
                self.assertNotIn('public_references',obs)
        trace=runner.trace()
        self.assertEqual(trace['summary'],result)
        self.assertEqual(sum(event['kind']=='player_spawned' for event in trace['initial_events']),12)
        self.assertEqual(len(trace['rounds'][0]['observation_sha256']),12)
        self.assertEqual(trace['final_snapshot']['world']['state']['tick'],3)
        with self.assertRaisesRegex(ValueError,'finished'): runner.decision_step()

    def test_exception_cancels_both_channels_without_affecting_other_player(self):
        def failing(obs,count):
            if count==1: return [req('r1-move','move',{'x':1,'z':0}),req('r1-attack','attack',{})]
            raise RuntimeError('deliberate policy failure')
        def moving(obs,count):
            return [req('blue-move','move',{'x':0,'z':1})] if count==1 else []
        policies=self.policies(); policies['red_1']=Policy(failing); policies['blue_1']=Policy(moving)
        runner=L2MatchRunner(self.match(limit=2),policies,soft_timeout_ms=2000)
        runner.decision_step(); state=runner.match.state
        self.assertIsNotNone(state['players']['red_1']['life']['movement'])
        self.assertEqual(state['players']['red_1']['life']['interaction']['kind'],'attack')
        runner.decision_step(); state=runner.match.state
        self.assertIsNone(state['players']['red_1']['life']['movement'])
        self.assertIsNone(state['players']['red_1']['life']['interaction'])
        self.assertIsNotNone(state['players']['blue_1']['life']['movement'])
        self.assertEqual(runner.rounds[1]['faults']['red_1']['reason'],'policy_exception')
        packet=next(item for item in runner.rounds[1]['batch'] if 'red_1' in item.get('json',''))
        self.assertIn('fallback-m',packet['json']); self.assertIn('fallback-i',packet['json'])

    def test_soft_timeout_missing_and_invalid_child_are_distinct(self):
        def slow(obs,count): time.sleep(0.08); return [req('discarded','turn',{'x':1,'z':0})]
        policies=self.policies(); policies['red_1']=Policy(slow); policies['red_2']=Policy(lambda o,n:None)
        policies['red_3']=Policy(lambda o,n:[req('bad','unknown_action',{})])
        runner=L2MatchRunner(self.match(limit=1),policies,soft_timeout_ms=30)
        runner.decision_step(); faults=runner.rounds[0]['faults']
        self.assertEqual(faults['red_1']['reason'],'soft_timeout')
        self.assertEqual(faults['red_2']['reason'],'missing_or_malformed_packet')
        self.assertNotIn('red_3',faults)
        record=runner.match.state['execution']['request_records']['red_3']['bad']['result']
        self.assertEqual(record['reason'],'UNKNOWN_ACTION')
        self.assertNotIn('discarded',runner.match.state['execution']['request_records'].get('red_1',{}))

    def test_start_and_end_callback_timeouts_are_recorded(self):
        class SlowStart(Policy):
            def on_start(self,context): time.sleep(0.08)
        class SlowEnd(Policy):
            def on_end(self,context): time.sleep(0.08)
        policies=self.policies(); policies['red_1']=SlowStart(); policies['red_2']=SlowEnd()
        runner=L2MatchRunner(self.match(limit=1),policies,soft_timeout_ms=30); runner.run()
        self.assertEqual(runner.rounds[0]['faults']['red_1']['reason'],'startup_soft_timeout')
        self.assertEqual(policies['red_1'].seen,[])
        self.assertEqual(runner.trace()['end_errors'][0]['player_id'],'red_2')
        self.assertIn('soft_timeout',runner.trace()['end_errors'][0]['error'])
        self.assertEqual(verify_trace(runner.trace(),self.defs)['checked_ticks'],1)

    def test_sealed_snapshot_is_not_recollected_or_reexecuted(self):
        match=self.match(limit=2); match.open_round('presealed'); state=match.state
        packets=[{'protocol_version':1,'match_id':'runner','player_id':pid,'decision_round_id':'presealed',
                  'observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('move','move',{'x':1,'z':0})] if pid=='red_1' else []}
                 for pid,p in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round()
        restored=L2MatchBoundary.restore(match.snapshot(),self.defs,world_type=L2MatchEngine)
        policies=self.policies(); runner=L2MatchRunner(restored,policies,soft_timeout_ms=2000)
        runner.decision_step()
        self.assertEqual(len(runner.rounds),0)
        self.assertTrue(all(not policy.seen for policy in policies.values()))
        self.assertAlmostEqual(runner.match.state['players']['red_1']['life']['spatial']['x'],0.2)
        self.assertEqual(len(runner.match.state['execution']['request_records']['red_1']),1)

    def test_policy_identity_change_faults_before_opening_round(self):
        policies=self.policies(); runner=L2MatchRunner(self.match(),policies,soft_timeout_ms=2000)
        policies['red_1'].version='changed'
        with self.assertRaisesRegex(ValueError,'identity changed'): runner.decision_step()
        self.assertEqual(runner.failure['tick'],0)
        self.assertEqual(runner.trace()['final_snapshot'],runner.initial_snapshot)
        self.assertIsNone(runner.match.state['execution']['round'])
        self.assertTrue(all(len(policy.ended)==1 for policy in policies.values()))
        self.assertFalse(verify_trace(runner.trace(),self.defs)['failure_reproduced'])

    def test_collection_failure_retains_previous_sealed_boundary(self):
        policies=self.policies()
        def sabotage(obs,count):
            policies['red_2'].version='changed'
            return []
        policies['red_1']=Policy(sabotage)
        runner=L2MatchRunner(self.match(),policies,soft_timeout_ms=2000)
        with self.assertRaisesRegex(ValueError,'identity changed'): runner.decision_step()
        trace=runner.trace()
        self.assertEqual(trace['summary']['failure']['stage'],'round_collection')
        self.assertEqual(trace['final_snapshot'],trace['initial_snapshot'])
        self.assertFalse(verify_trace(trace,self.defs)['failure_reproduced'])

    def test_reference_capacity_fault_stops_opening_and_replays(self):
        limits=deepcopy(LIMITS);limits['public_references_per_team']=1
        preset={'ground_items':[{'item_key':'iron','quantity':1,'x':0,'z':47},
                                {'item_key':'gold','quantity':1,'x':1,'z':47}]}
        world=L2MatchEngine.create(self.defs,seed=31,limits=limits,match_id='reference-fault',preset=preset)
        match=L2MatchBoundary(world,episode_limit_ticks=3);before=match.snapshot()
        policies=self.policies();runner=L2MatchRunner(match,policies,soft_timeout_ms=2000)
        with self.assertRaisesRegex(WorldFault,'Public reference capacity exceeded'): runner.decision_step()
        self.assertIn('Public reference capacity exceeded',world.fault)
        self.assertEqual(match.snapshot(),before)
        self.assertEqual(runner.failure['stage'],'round_open')
        self.assertTrue(all(not policy.seen for policy in policies.values()))
        with self.assertRaises(WorldFault): match.open_round('retry')
        with self.assertRaises(WorldFault): world.step()
        trace=runner.trace()
        self.assertEqual(trace['final_snapshot'],before)
        self.assertTrue(verify_trace(trace,self.defs)['failure_reproduced'])
        bad=deepcopy(trace);bad['summary']['failure']['message']='different failure'
        with self.assertRaises(ReplayMismatch): verify_trace(bad,self.defs)
        with tempfile.TemporaryDirectory(prefix='l2-opening-fault-') as directory:
            saved=runner.write_trace(Path(directory)/'trace')
            self.assertTrue(verify_trace(read_trace(saved),self.defs)['failure_reproduced'])

    def test_invalid_open_round_id_does_not_fault_world(self):
        match=self.match();before=match.snapshot()
        with self.assertRaises(ValueError): match.open_round('')
        self.assertIsNone(match._world.fault)
        self.assertEqual(match.snapshot(),before)
        match.open_round('valid')
        with self.assertRaisesRegex(ValueError,'Unknown player'):match.observe('not-a-player')
        self.assertIsNone(match._world.fault)
        self.assertEqual(match.observe('red_1')['self_player_id'],'red_1')

    def test_observation_fault_stops_and_replays_from_prior_boundary(self):
        match=self.match(limit=5);world=match._world;match.open_round('seed');state=match.state
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':'seed',
                  'observed_tick':0,'life_index':player['life_index'],'requests':[]}
                 for pid,player in state['players'].items()]
        match.receive_actions_batch(packets);match.seal_round();match.advance()
        state=world.state;plan=ChangeSet.from_state(state)
        # A malformed internal event is used to force a deterministic projection
        # failure after the prior complete boundary has been saved.
        plan.emit(kind='trap_triggered',tick=state['tick'],phase=90,payload={'team_id':'blue'})
        world.commit(plan);before=match.snapshot();policies=self.policies()
        runner=L2MatchRunner(match,policies,soft_timeout_ms=2000)
        with patch.object(match,'observe',wraps=match.observe) as observed:
            with self.assertRaisesRegex(WorldFault,'projecting observation'):runner.decision_step()
        self.assertEqual([call.args[0] for call in observed.call_args_list],['red_1','red_2','red_3','blue_1'])
        self.assertEqual(runner.failure['stage'],'round_observation')
        self.assertTrue(all(not policy.seen for policy in policies.values()))
        self.assertEqual(runner.trace()['final_snapshot'],before)
        with self.assertRaises(WorldFault):match.observe('red_1')
        with self.assertRaises(WorldFault):world.step()
        report=verify_trace(runner.trace(),self.defs)
        self.assertTrue(report['failure_reproduced']);self.assertEqual(report['final_tick'],1)
        bad=deepcopy(runner.trace());bad['summary']['failure']['message']='different failure'
        with self.assertRaises(ReplayMismatch):verify_trace(bad,self.defs)

    def test_terminal_observation_capacity_failure_preserves_boundary(self):
        limits=deepcopy(LIMITS);limits['public_references_per_team']=1
        preset={'ground_items':[{'item_key':'iron','quantity':1,'x':0,'z':43},
                                {'item_key':'gold','quantity':1,'x':1,'z':43}]}
        world=L2MatchEngine.create(self.defs,seed=31,limits=limits,match_id='terminal-ref',preset=preset)
        match=L2MatchBoundary(world,episode_limit_ticks=1)
        result=match.advance();self.assertTrue(result['truncated']);self.assertFalse(result['terminated'])
        before=match.snapshot()
        with self.assertRaises(ValueError):match.observe('not-a-player')
        self.assertIsNone(world.fault)
        with self.assertRaisesRegex(WorldFault,'preparing terminal observation'):match.observe('red_1')
        self.assertEqual(match.snapshot(),before);self.assertIsNone(world.state['result'])
        with self.assertRaises(WorldFault):match.observe('red_1')

    def test_terminal_observation_failure_preserves_natural_winner(self):
        limits=deepcopy(LIMITS);limits['public_references_per_team']=1
        preset={'beds':{'blue':False,'green':False,'yellow':False},
                'ground_items':[{'item_key':'iron','quantity':1,'x':0,'z':43},
                                {'item_key':'gold','quantity':1,'x':1,'z':43}]}
        world=L2MatchEngine.create(self.defs,seed=31,limits=limits,match_id='terminal-win',preset=preset)
        state=world.state;plan=ChangeSet.from_state(state)
        for team in ('blue','green','yellow'):
            for index in (1,2,3):
                pid=f'{team}_{index}';player=deepcopy(state['players'][pid])
                player['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
                plan.players[pid]=player
        world.commit(plan);match=L2MatchBoundary(world,episode_limit_ticks=3)
        result=match.advance();self.assertTrue(result['terminated']);self.assertFalse(result['truncated'])
        before=match.snapshot();winner=deepcopy(world.state['result'])
        self.assertEqual((winner['kind'],winner['winner_team_id']),('win','red'))
        with self.assertRaisesRegex(WorldFault,'preparing terminal observation'):match.observe('red_1')
        self.assertEqual(match.snapshot(),before);self.assertEqual(world.state['result'],winner)

    def test_engine_capacity_fault_is_reproduced_from_recorded_inputs(self):
        limits=deepcopy(LIMITS); limits['work_items_per_tick']=13
        world=L2MatchEngine.create(self.defs,seed=31,limits=limits,match_id='fault')
        match=L2MatchBoundary(world,episode_limit_ticks=2); runner=L2MatchRunner(match,self.policies(),soft_timeout_ms=2000)
        with self.assertRaisesRegex(WorldFault,'Work budget exceeded'): runner.decision_step()
        trace=runner.trace()
        self.assertEqual(trace['summary']['failure']['stage'],'advance')
        self.assertEqual(trace['final_snapshot']['world']['state']['tick'],0)
        self.assertTrue(trace['final_snapshot']['world']['state']['execution']['round']['sealed'])
        report=verify_trace(trace,self.defs)
        self.assertTrue(report['failure_reproduced']); self.assertEqual(report['checked_ticks'],0)
        self.assertFalse(report['terminated']); self.assertFalse(report['truncated'])
        bad=deepcopy(trace); bad['summary']['failure']['message']='different failure'
        with self.assertRaises(ReplayMismatch): verify_trace(bad,self.defs)

    def test_recording_failure_keeps_actual_end_flags_and_prior_safe_snapshot(self):
        match=self.match(limit=1); runner=L2MatchRunner(match,self.policies(),soft_timeout_ms=2000)
        with patch.object(match,'snapshot',side_effect=OSError('recording failure')):
            with self.assertRaisesRegex(OSError,'recording failure'): runner.decision_step()
        trace=runner.trace()
        self.assertEqual(trace['summary']['failure']['stage'],'recording')
        self.assertEqual(trace['summary']['tick'],1); self.assertTrue(trace['summary']['truncated'])
        self.assertEqual(trace['final_snapshot']['world']['state']['tick'],0)
        with self.assertRaisesRegex(ValueError,'recording failure'):
            verify_trace(trace,self.defs)

    def test_replay_from_each_snapshot_without_calling_policies_and_detects_tampering(self):
        policies=self.policies(); runner=L2MatchRunner(self.match(limit=3,interval=2),policies,
                                                      soft_timeout_ms=2000,snapshot_interval_ticks=1)
        runner.run(); trace=runner.trace(); calls={pid:len(policy.seen) for pid,policy in policies.items()}
        for tick in (0,1,2,3):
            with self.subTest(tick=tick):
                checked=verify_trace(trace,self.defs,from_tick=tick)
                self.assertEqual((checked['final_tick'],checked['checked_ticks']),(3,3-tick))
        self.assertEqual({pid:len(policy.seen) for pid,policy in policies.items()},calls)
        tampered=deepcopy(trace); tampered['rounds'][0]['observation_sha256']['red_1']='wrong'
        with self.assertRaises(ReplayMismatch): verify_trace(tampered,self.defs)
        tampered=deepcopy(trace); tampered['frames'][0]['match_sha256']='wrong'
        with self.assertRaises(ValueError): verify_trace(tampered,self.defs)
        tampered=deepcopy(trace); tampered['initial_events'].pop()
        with self.assertRaises(ReplayMismatch): verify_trace(tampered,self.defs)
        tampered=deepcopy(trace); tampered['snapshots'][1]['round_cursor']=0
        with self.assertRaisesRegex(ValueError,'snapshot does not match'):
            verify_trace(tampered,self.defs,from_tick=1)
        tampered=deepcopy(trace); tampered['definitions']['profile']['shop']['products']['wool']['price']+=1
        with self.assertRaises(ValueError): verify_trace(tampered)
        with tempfile.TemporaryDirectory(prefix='l2-runner-test-') as directory:
            target=runner.write_trace(f'{directory}/run')
            self.assertEqual(verify_trace(read_trace(target))['checked_ticks'],3)
            with self.assertRaises(FileExistsError): runner.write_trace(target)

    def test_replay_uses_recorded_fallback_without_policy_reexecution(self):
        def failed(obs,count): raise RuntimeError('expected')
        policies=self.policies(); policies['red_1']=Policy(failed)
        runner=L2MatchRunner(self.match(limit=1),policies,soft_timeout_ms=2000); runner.run()
        calls=len(policies['red_1'].seen)
        self.assertEqual(runner.rounds[0]['faults']['red_1']['reason'],'policy_exception')
        self.assertEqual(verify_trace(runner.trace(),self.defs)['checked_ticks'],1)
        self.assertEqual(len(policies['red_1'].seen),calls)

    def test_unserializable_packet_uses_and_replays_explicit_fallback(self):
        policies=self.policies()
        policies['red_1']=Policy(lambda obs,count:[req('broken','turn',{'x':object(),'z':0})])
        runner=L2MatchRunner(self.match(limit=1),policies,soft_timeout_ms=2000); runner.run()
        self.assertEqual(runner.rounds[0]['faults']['red_1']['reason'],'malformed_packet')
        self.assertEqual(runner.rounds[0]['batch'][0],{'invalid_envelope':True})
        self.assertEqual(len(runner.rounds[0]['replacements']),1)
        self.assertEqual(verify_trace(runner.trace(),self.defs)['checked_ticks'],1)

    def test_replay_restores_team_references_and_in_progress_breaking(self):
        from bedwars_arena.core.transactions import ChangeSet
        preset={'players':{'red_1':{'x':3.5,'z':0.5,'facing_x':1,'facing_z':0,'held_item':'shears'}}}
        match=self.match(limit=3,preset=preset); plan=ChangeSet.from_state(match.state)
        plan.terrain['5,0,0']={'instance_id':plan.allocate(),'kind':'wool'}; match._world.commit(plan)
        def break_visible(obs,count):
            if count>1: return []
            cell=next(cell for cell in obs['visible_cells'] if (cell['x'],cell['z'])==(5,0))
            return [req('break','break_block',{'reference':cell['wall']['reference']})]
        policies=self.policies(); policies['red_1']=Policy(break_visible)
        runner=L2MatchRunner(match,policies,soft_timeout_ms=2000,snapshot_interval_ticks=1); runner.run()
        self.assertEqual(runner.match.state['players']['red_1']['life']['interaction']['progress'],40)
        report=verify_trace(runner.trace(),self.defs,from_tick=1)
        self.assertEqual((report['verified_from_tick'],report['checked_ticks']),(1,2))

    def test_joint_snapshot_replays_entities_effects_chest_and_breaking(self):
        from bedwars_arena.core.transactions import ChangeSet
        preset={'players':{
            'red_1':{'x':3.5,'z':0.5,'facing_x':1,'facing_z':0,'held_item':'shears','absorption':4,
                     'effects':[{'kind':'absorption','duration_ticks':100},{'kind':'mining_fatigue','duration_ticks':200}]},
            'red_2':{'x':-5,'z':46}},'containers':{'red':{'iron':4}},
            'entities':[{'kind':'arrow','player_id':'red_1','x':0.5,'z':0.5,'direction_x':1,'direction_z':0},
                        {'kind':'tnt','player_id':'red_1','x':6,'z':0}]}
        match=self.match(limit=3,preset=preset); plan=ChangeSet.from_state(match.state)
        plan.terrain['5,0,0']={'instance_id':plan.allocate(),'kind':'wool'}; match._world.commit(plan)
        def break_visible(obs,count):
            if count>1: return []
            cell=next(cell for cell in obs['visible_cells'] if (cell['x'],cell['z'])==(5,0))
            return [req('break','break_block',{'reference':cell['wall']['reference']})]
        def withdraw(obs,count):
            return [req('chest','chest_transfer',{'team_id':'red','direction':'withdraw','item':'iron','quantity':4})] if count==1 else []
        policies=self.policies(); policies['red_1']=Policy(break_visible); policies['red_2']=Policy(withdraw)
        runner=L2MatchRunner(match,policies,soft_timeout_ms=2000,snapshot_interval_ticks=1); runner.run()
        snapshot=runner.snapshots[1]['snapshot']['world']['state']
        self.assertEqual({e['kind'] for e in snapshot['entities'].values()},{'arrow','tnt'})
        self.assertEqual(snapshot['players']['red_1']['life']['vitality']['absorption'],4)
        self.assertTrue({'absorption','mining_fatigue'} <= {e['effect_type'] for e in snapshot['players']['red_1']['life']['effects']})
        self.assertEqual(snapshot['players']['red_1']['life']['regeneration']['next_trigger_at'],80)
        self.assertEqual(snapshot['players']['red_2']['life']['inventory']['iron'],4)
        self.assertEqual(snapshot['containers']['red']['inventory'],{})
        self.assertEqual(runner.match.state['players']['red_1']['life']['interaction']['progress'],16)
        self.assertEqual(verify_trace(runner.trace(),self.defs,from_tick=1)['checked_ticks'],2)

    def test_replay_sealed_initial_round_does_not_resubmit(self):
        match=self.match(limit=1); match.open_round('sealed'); state=match.state
        packets=[{'protocol_version':1,'match_id':'runner','player_id':pid,'decision_round_id':'sealed',
                  'observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('move','move',{'x':1,'z':0})] if pid=='red_1' else []}
                 for pid,p in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round()
        runner=L2MatchRunner(match,self.policies(),soft_timeout_ms=2000); runner.run()
        self.assertEqual(runner.rounds,[])
        self.assertEqual(verify_trace(runner.trace(),self.defs)['checked_ticks'],1)

    def test_policy_cannot_change_world_by_mutating_its_projection(self):
        def mutate(obs,count):
            me=next(player for player in obs['teammates'] if player['player_id']=='red_1')
            me['inventory']['iron']=999
            return [req('buy','buy',{'product':'wool'})]
        policies=self.policies(); policies['red_1']=Policy(mutate)
        runner=L2MatchRunner(self.match(limit=1),policies,soft_timeout_ms=2000); runner.run()
        player=runner.match.state['players']['red_1']
        self.assertNotIn('iron',player['life']['inventory'])
        self.assertNotIn('wool',player['life']['inventory'])

    def test_finished_team_rewards_include_eliminated_seats(self):
        from bedwars_arena.core.transactions import ChangeSet
        match=self.match(limit=2); plan=ChangeSet.from_state(match.state)
        for team in ('blue','green','yellow'):
            for index in range(1,4):
                pid=f'{team}_{index}'; player=deepcopy(match.state['players'][pid])
                player['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
                plan.players[pid]=player
        match._world.commit(plan)
        policies=self.policies(); runner=L2MatchRunner(match,policies,soft_timeout_ms=2000); summary=runner.run()
        self.assertTrue(summary['terminated']); self.assertFalse(summary['truncated'])
        self.assertEqual({summary['rewards'][f'red_{i}'] for i in range(1,4)},{1})
        self.assertEqual({summary['rewards'][f'blue_{i}'] for i in range(1,4)},{-1})
        self.assertEqual(policies['blue_1'].seen,[])
        self.assertEqual(policies['blue_1'].ended[0]['reward'],-1)
        self.assertTrue(verify_trace(runner.trace(),self.defs)['terminated'])

    def test_checkpoint_restores_policy_sessions_and_verifies_prefix_before_use(self):
        policies={row['player_id']:StatefulPolicy() for row in self.defs.scenario.data['players']}
        runner=L2MatchRunner(self.match(limit=3),policies,soft_timeout_ms=2000,snapshot_interval_ticks=1)
        runner.decision_step(); checkpoint=runner.checkpoint()
        fresh={row['player_id']:StatefulPolicy() for row in self.defs.scenario.data['players']}
        bad=deepcopy(checkpoint); bad['runner']['frames'][0]['events'].append({'invalid':'event'})
        with self.assertRaises(ValueError): L2MatchRunner.restore_checkpoint(bad,self.defs,fresh)
        self.assertTrue(all(not policy.restored for policy in fresh.values()))
        resumed=L2MatchRunner.restore_checkpoint(checkpoint,self.defs,fresh)
        self.assertTrue(all(not policy.restored for policy in fresh.values()))
        self.assertTrue(all(policy.restored and policy.count==1 and not policy.started for policy in resumed.policies.values()))
        runner.run(); resumed.run()
        self.assertEqual(runner.trace(),resumed.trace())
        self.assertEqual(verify_trace(resumed.trace(),self.defs)['checked_ticks'],3)

    def test_failed_session_restore_does_not_mutate_supplied_policies(self):
        class BrokenPolicy(StatefulPolicy):
            def restore_session(self,state):
                self.count=999
                raise RuntimeError('failed restore')
        policies={row['player_id']:StatefulPolicy() for row in self.defs.scenario.data['players']}
        runner=L2MatchRunner(self.match(),policies,soft_timeout_ms=2000); runner.decision_step()
        fresh={row['player_id']:StatefulPolicy() for row in self.defs.scenario.data['players']}
        fresh['red_2']=BrokenPolicy()
        with self.assertRaisesRegex(ValueError,'restore failed'): L2MatchRunner.restore_checkpoint(runner.checkpoint(),self.defs,fresh)
        self.assertTrue(all(not policy.restored and policy.count==0 for policy in fresh.values()))

    def test_live_checkpoint_requires_explicit_policy_session_support(self):
        runner=L2MatchRunner(self.match(),self.policies(),soft_timeout_ms=2000)
        with self.assertRaisesRegex(ValueError,'not serializable'): runner.checkpoint()

    def test_retry_and_late_input_survive_checkpoint_and_input_replay(self):
        policies={row['player_id']:StatefulPolicy() for row in self.defs.scenario.data['players']}
        runner=L2MatchRunner(self.match(limit=3),policies,soft_timeout_ms=2000,snapshot_interval_ticks=1)
        runner.decision_step()
        packet={'protocol_version':1,'match_id':'runner','player_id':'red_1','decision_round_id':'round-0',
                'observed_tick':0,'life_index':1,'requests':[req('turn-1','turn',{'x':1,'z':0})]}
        retry=runner.receive_recorded(packet)
        self.assertEqual(retry['request_results'][0]['status'],'applied')
        late={**packet,'requests':[req('late','turn',{'x':0,'z':1})]}
        receipt=runner.receive_recorded(late)
        self.assertEqual(receipt['request_results'][0]['reason'],'ROUND_CLOSED')
        checkpoint=runner.checkpoint()
        fresh={row['player_id']:StatefulPolicy() for row in self.defs.scenario.data['players']}
        resumed=L2MatchRunner.restore_checkpoint(checkpoint,self.defs,fresh)
        runner.run(); resumed.run()
        self.assertEqual(runner.trace(),resumed.trace())
        self.assertEqual(len(runner.trace()['external_inputs']),2)
        self.assertEqual(verify_trace(runner.trace(),self.defs,from_tick=1)['checked_ticks'],2)
        bad=deepcopy(runner.trace()); bad['external_inputs'][1]['receipt']['request_results'][0]['reason']='OK'
        with self.assertRaises(ReplayMismatch): verify_trace(bad,self.defs)

    def test_external_input_capacity_failure_is_recorded_and_reproduced(self):
        probe=L2MatchEngine.create(self.defs,seed=31,limits=LIMITS,match_id='probe')
        limits=deepcopy(LIMITS); limits['seen_messages_and_requests']=len(probe.state['execution']['seen_messages'])
        world=L2MatchEngine.create(self.defs,seed=31,limits=limits,match_id='external-fault')
        match=L2MatchBoundary(world,episode_limit_ticks=2); runner=L2MatchRunner(match,self.policies(),soft_timeout_ms=2000)
        packet={'protocol_version':1,'match_id':'external-fault','player_id':'red_1','decision_round_id':'late',
                'observed_tick':0,'life_index':1,'requests':[req('new','turn',{'x':1,'z':0})]}
        before=match.snapshot()
        with self.assertRaisesRegex(WorldFault,'budget exceeded'): runner.receive_recorded(packet)
        self.assertIn('budget exceeded',world.fault)
        self.assertEqual(match.snapshot(),before)
        with self.assertRaises(WorldFault): world.receive_actions(packet)
        with self.assertRaises(WorldFault): world.step()
        trace=runner.trace(); self.assertEqual(trace['summary']['failure']['stage'],'external_input')
        self.assertIsNone(trace['external_inputs'][0]['receipt'])
        report=verify_trace(trace,self.defs)
        self.assertTrue(report['failure_reproduced']); self.assertEqual(report['final_tick'],0)

    def test_input_batch_capacity_fault_is_atomic_until_explicit_restore(self):
        probe=L2MatchEngine.create(self.defs,seed=32,limits=LIMITS,match_id='probe')
        limits=deepcopy(LIMITS);limits['seen_messages_and_requests']=len(probe.state['execution']['seen_messages'])+1
        world=L2MatchEngine.create(self.defs,seed=32,limits=limits,match_id='batch-fault')
        world.open_round('r0')
        malformed=world.receive_actions({'invalid':'packet'})
        self.assertEqual(malformed['packet_errors'][0]['reason'],'MALFORMED')
        self.assertIsNone(world.fault)
        packet=lambda pid:{'protocol_version':1,'match_id':'batch-fault','player_id':pid,
            'decision_round_id':'r0','observed_tick':0,'life_index':1,
            'requests':[req('turn','turn',{'x':1,'z':0})]}
        before=world.snapshot()
        with self.assertRaisesRegex(WorldFault,'budget exceeded'):
            world.receive_actions_batch([packet('red_1'),packet('red_2')])
        self.assertEqual(world.snapshot(),before)
        self.assertIn('budget exceeded',world.fault)
        for retry in (lambda:world.receive_actions(packet('red_1')),world.seal_round,
                      lambda:world.open_round('another'),world.step):
            with self.assertRaises(WorldFault): retry()
        restored=L2MatchEngine.restore(before,self.defs)
        self.assertIsNone(restored.fault)
        self.assertEqual(restored.receive_actions(packet('red_1'))['request_results'][0]['status'],'accepted')


if __name__=='__main__': unittest.main()
