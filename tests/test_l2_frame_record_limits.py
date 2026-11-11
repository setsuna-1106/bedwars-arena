"""Cumulative L2 frames stop and replay at a deterministic capacity boundary."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.l2_viewer import build_l2_viewer_data, materialize_l2_observation
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner, _frame_size_after, _hash, _stream_hash
from test_l2_runner import Policy, StatefulPolicy
from test_l2_snapshot_index_limits import index_limits


def frame_limits():
    return {**index_limits(),'schema_version':10,
            'frame_record_limits':{'count':100,'utf8_bytes':100000000}}


class L2FrameRecordLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self,policy=Policy):
        return {row['player_id']:policy() for row in self.definitions.scenario.data['players']}

    def runner(self,limits=None,*,episode_limit=5,decision_interval=1,policy=Policy):
        world=L2MatchEngine.create(self.definitions,seed=191,limits=limits or frame_limits(),
                                   match_id='frame-limit-猫')
        match=L2MatchBoundary(world,episode_limit_ticks=episode_limit,decision_interval=decision_interval)
        return L2MatchRunner(match,self.policies(policy),soft_timeout_ms=10000,snapshot_interval_ticks=1)

    def test_explicit_schema(self):
        limits=frame_limits();self.assertEqual(validate_limits(limits),limits)
        candidates=[]
        missing=deepcopy(limits);del missing['frame_record_limits']['count'];candidates.append(missing)
        extra=deepcopy(limits);extra['frame_record_limits']['other']=1;candidates.append(extra)
        boolean=deepcopy(limits);boolean['frame_record_limits']['count']=True;candidates.append(boolean)
        negative=deepcopy(limits);negative['frame_record_limits']['utf8_bytes']=-1;candidates.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';candidates.append(formal)
        for candidate in candidates:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError):validate_limits(candidate)

    def test_utf8_bytes_and_count_are_exact(self):
        frame={'猫':'中文\n\\\"' * 5000,'events':[None,True,False,0,-4,1.5,{},[]]}
        required=_bytes(frame);limits={'count':2,'utf8_bytes':required+9}
        self.assertEqual(_stream_hash(frame),_hash(frame))
        self.assertEqual(_frame_size_after(frame,1,9,limits),required+9)
        with self.assertRaisesRegex(ValueError,'utf8_bytes'):_frame_size_after(frame,1,10,limits)
        with self.assertRaisesRegex(ValueError,'count'):_frame_size_after(frame,2,0,limits)

    def test_count_fault_keeps_prior_boundary_and_replays_later_index(self):
        limits=frame_limits();limits['frame_record_limits']['count']=2
        runner=self.runner(limits,episode_limit=3)
        runner.decision_step();runner.decision_step();prior=runner.match.snapshot()
        with self.assertRaisesRegex(ValueError,'frame record count'):runner.decision_step()
        trace=runner.trace();self.assertEqual(trace['final_snapshot'],prior)
        self.assertEqual(trace['summary']['tick'],3);self.assertTrue(trace['summary']['truncated'])
        self.assertEqual(len(trace['frames']),2);self.assertEqual(len(trace['rounds']),3)
        for start in (0,2):
            report=verify_trace(trace,self.definitions,from_tick=start)
            self.assertTrue(report['failure_reproduced']);self.assertTrue(report['truncated'])
            self.assertEqual(report['final_tick'],3)
        viewer=build_l2_viewer_data(trace,self.definitions)
        self.assertEqual([frame['tick'] for frame in viewer['frames']],[0,1,2])
        self.assertEqual(materialize_l2_observation(viewer,2,'red_1'),runner.policies['red_1'].seen[-1])
        wrong=deepcopy(trace);wrong['summary']['failure']['message']='invented'
        with self.assertRaises(ReplayMismatch):verify_trace(wrong,self.definitions)
        wrong=deepcopy(trace);wrong['summary']['failure']['frame_sha256']='0'*64
        with self.assertRaises(ReplayMismatch):verify_trace(wrong,self.definitions)
        overflow=deepcopy(trace);overflow['frames'].append(deepcopy(overflow['frames'][-1]))
        with self.assertRaisesRegex(ValueError,'frame record count'):verify_trace(overflow,self.definitions)

    def test_utf8_fault_and_checkpoint_rebuild_cumulative_bytes(self):
        baseline=self.runner(policy=StatefulPolicy);baseline.decision_step();first=_bytes(baseline.frames[0])
        limits=frame_limits();limits['frame_record_limits']['utf8_bytes']=first+20
        runner=self.runner(limits,policy=StatefulPolicy);runner.decision_step()
        checkpoint=runner.checkpoint()
        restored=L2MatchRunner.restore_checkpoint(checkpoint,self.definitions,self.policies(StatefulPolicy))
        self.assertEqual(restored._frame_record_bytes,sum(_bytes(frame) for frame in restored.frames))
        with self.assertRaisesRegex(ValueError,'frame record utf8_bytes'):restored.decision_step()
        trace=restored.trace();self.assertEqual(len(trace['frames']),1)
        self.assertEqual(trace['final_snapshot']['world']['state']['tick'],1)
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=1)['failure_reproduced'])

    def test_decision_interval_can_fault_between_decisions(self):
        limits=frame_limits();limits['frame_record_limits']['count']=1
        runner=self.runner(limits,decision_interval=3)
        with self.assertRaisesRegex(ValueError,'frame record count'):runner.decision_step()
        trace=runner.trace();self.assertEqual(len(trace['rounds']),1)
        self.assertEqual(len(trace['frames']),1);self.assertEqual(trace['summary']['tick'],2)
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=1)['failure_reproduced'])

    def test_natural_winner_is_not_lost_when_frame_is_over_limit(self):
        limits=frame_limits();limits['frame_record_limits']['count']=0
        world=L2MatchEngine.create(self.definitions,seed=193,limits=limits,match_id='frame-natural',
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
        with self.assertRaisesRegex(ValueError,'frame record count'):runner.decision_step()
        trace=runner.trace();self.assertTrue(trace['summary']['terminated'])
        self.assertEqual(trace['summary']['result']['winner_team_id'],'red')
        report=verify_trace(trace,self.definitions)
        self.assertTrue(report['failure_reproduced']);self.assertTrue(report['terminated'])

    def test_generous_limit_preserves_observations_actions_and_events(self):
        runners=[]
        for limits in (index_limits(),frame_limits()):
            runner=self.runner(limits,episode_limit=2);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],2)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second);self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual([frame['events'] for frame in runners[0].frames],
                         [frame['events'] for frame in runners[1].frames])


if __name__=='__main__':unittest.main()
