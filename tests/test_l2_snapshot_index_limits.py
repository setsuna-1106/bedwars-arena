"""Bound cumulative indexed snapshots without losing a completed frame."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_capacity import _bytes, _chunked_json_size
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner, _index_size_after
from test_l2_input_shape_limits import input_shape_limits
from test_l2_runner import Policy, StatefulPolicy


def index_limits():
    return {**input_shape_limits(),'schema_version':9,
            'snapshot_index_limits':{'count':100,'utf8_bytes':100000000}}


class L2SnapshotIndexLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self,policy=Policy):
        return {row['player_id']:policy() for row in self.definitions.scenario.data['players']}

    def runner(self,limits=None,*,episode_limit=5,policy=Policy,interval=1):
        world=L2MatchEngine.create(self.definitions,seed=181,limits=limits or index_limits(),
                                   match_id='index-limit-猫')
        match=L2MatchBoundary(world,episode_limit_ticks=episode_limit)
        return L2MatchRunner(match,self.policies(policy),soft_timeout_ms=10000,
                             snapshot_interval_ticks=interval)

    def test_explicit_schema_and_initial_index_capacity(self):
        limits=index_limits();self.assertEqual(validate_limits(limits),limits)
        candidates=[]
        missing=deepcopy(limits);del missing['snapshot_index_limits']['count'];candidates.append(missing)
        extra=deepcopy(limits);extra['snapshot_index_limits']['other']=1;candidates.append(extra)
        boolean=deepcopy(limits);boolean['snapshot_index_limits']['count']=True;candidates.append(boolean)
        negative=deepcopy(limits);negative['snapshot_index_limits']['utf8_bytes']=-1;candidates.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';candidates.append(formal)
        for candidate in candidates:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError):validate_limits(candidate)
        zero=deepcopy(limits);zero['snapshot_index_limits']['count']=0
        with self.assertRaisesRegex(ValueError,'snapshot index count'):self.runner(zero)
        zero=deepcopy(limits);zero['snapshot_index_limits']['utf8_bytes']=0
        with self.assertRaisesRegex(ValueError,'snapshot index utf8_bytes'):self.runner(zero)

    def test_utf8_count_is_exact_and_limit_is_inclusive(self):
        entry={'猫':'中文\n\\\"' * 5000,'nested':[None,True,False,0,-4,1.5,{},[]]}
        required=_bytes(entry)
        self.assertEqual(_chunked_json_size(entry),required)
        limits={'count':2,'utf8_bytes':required+9}
        self.assertEqual(_index_size_after(entry,1,9,limits),required+9)
        with self.assertRaisesRegex(ValueError,'utf8_bytes'):
            _index_size_after(entry,1,10,limits)
        with self.assertRaisesRegex(ValueError,'count'):
            _index_size_after(entry,2,0,limits)

    def test_count_fault_keeps_frame_and_replays_from_later_snapshot(self):
        limits=index_limits();limits['snapshot_index_limits']['count']=3
        runner=self.runner(limits,episode_limit=3)
        runner.decision_step();runner.decision_step()
        with self.assertRaisesRegex(ValueError,'snapshot index count'):runner.decision_step()
        trace=runner.trace()
        self.assertEqual(trace['schema_version'],2)
        self.assertEqual(trace['snapshot_interval_ticks'],1)
        self.assertEqual([item['tick'] for item in trace['snapshots']],[0,1,2])
        self.assertEqual([item['tick'] for item in trace['frames']],[1,2,3])
        self.assertEqual(trace['final_snapshot']['world']['state']['tick'],3)
        self.assertTrue(trace['summary']['truncated'])
        for tick in (0,2):
            report=verify_trace(trace,self.definitions,from_tick=tick)
            self.assertTrue(report['failure_reproduced'])
            self.assertTrue(report['truncated']);self.assertEqual(report['final_tick'],3)
        wrong=deepcopy(trace);wrong['summary']['failure']['message']='invented'
        with self.assertRaises(ReplayMismatch):verify_trace(wrong,self.definitions)
        missing=deepcopy(trace);del missing['snapshots'][1]
        with self.assertRaisesRegex(ValueError,'schedule mismatch'):verify_trace(missing,self.definitions)

    def test_bytes_fault_replays_and_does_not_add_oversized_index(self):
        baseline=self.runner();baseline.decision_step()
        amount=sum(_bytes(item) for item in baseline.snapshots)
        limits=index_limits();limits['snapshot_index_limits']['utf8_bytes']=amount+100
        runner=self.runner(limits);runner.decision_step()
        with self.assertRaisesRegex(ValueError,'snapshot index utf8_bytes'):runner.decision_step()
        trace=runner.trace()
        self.assertEqual(len(trace['snapshots']),2);self.assertEqual(len(trace['frames']),2)
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=1)['failure_reproduced'])

    def test_checkpoint_restores_cumulative_index_accounting(self):
        limits=index_limits();limits['snapshot_index_limits']['count']=3
        runner=self.runner(limits,policy=StatefulPolicy);runner.decision_step()
        checkpoint=runner.checkpoint()
        restored=L2MatchRunner.restore_checkpoint(checkpoint,self.definitions,self.policies(StatefulPolicy))
        self.assertEqual(restored._snapshot_index_bytes,sum(_bytes(item) for item in restored.snapshots))
        restored.decision_step()
        with self.assertRaisesRegex(ValueError,'snapshot index count'):restored.decision_step()
        self.assertTrue(verify_trace(restored.trace(),self.definitions,from_tick=2)['failure_reproduced'])

    def test_natural_winner_survives_an_index_failure(self):
        limits=index_limits();limits['snapshot_index_limits']['count']=1
        world=L2MatchEngine.create(self.definitions,seed=183,limits=limits,match_id='index-natural',
            preset={'beds':{'red':False,'blue':False,'green':False,'yellow':False}})
        plan=ChangeSet.from_state(world.state)
        for team in ('blue','green','yellow'):
            for number in (1,2,3):
                pid=f'{team}_{number}';player=deepcopy(world.state['players'][pid])
                player['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
                plan.players[pid]=player
        world.commit(plan)
        runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=2),self.policies(),
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)
        with self.assertRaisesRegex(ValueError,'snapshot index count'):runner.decision_step()
        trace=runner.trace();self.assertTrue(trace['summary']['terminated'])
        self.assertEqual(trace['summary']['result']['winner_team_id'],'red')
        report=verify_trace(trace,self.definitions)
        self.assertTrue(report['failure_reproduced']);self.assertTrue(report['terminated'])

    def test_index_schedule_is_recorded_and_checked(self):
        runner=self.runner(episode_limit=3,interval=2);runner.run();trace=runner.trace()
        self.assertEqual([item['tick'] for item in trace['snapshots']],[0,2])
        self.assertEqual(verify_trace(trace,self.definitions)['checked_ticks'],3)
        trace['snapshot_interval_ticks']=1
        with self.assertRaisesRegex(ValueError,'schedule mismatch'):verify_trace(trace,self.definitions)

    def test_generous_capacity_preserves_match_and_replay(self):
        runners=[]
        for limits in (input_shape_limits(),index_limits()):
            runner=self.runner(limits,episode_limit=2);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],2)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second)
        self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual([f['events'] for f in runners[0].frames],[f['events'] for f in runners[1].frames])


if __name__=='__main__':unittest.main()
