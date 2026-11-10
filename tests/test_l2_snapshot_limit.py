"""Whole-match snapshot limits preserve and replay the previous boundary."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_observation_geometry_limit import observation_limits
from test_l2_runner import Policy


def snapshot_limits():
    return {**observation_limits(),'schema_version':7,'match_snapshot_utf8_bytes':100000000}


class L2SnapshotLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def match(self,limits=None,*,episode_limit=2):
        world=L2MatchEngine.create(self.definitions,seed=167,limits=limits or snapshot_limits(),
                                   match_id='snapshot-limit-猫')
        return L2MatchBoundary(world,episode_limit_ticks=episode_limit)

    def runner(self,limits=None,*,episode_limit=2):
        match=self.match(limits,episode_limit=episode_limit)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        policies['red_1']=Policy(lambda _obs,_n:[{'request_id':'move','kind':'move','payload':{'x':1,'z':0}}])
        return L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=1)

    def test_schema_is_explicit_and_formal_remains_closed(self):
        limits=snapshot_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['match_snapshot_utf8_bytes'];cases.append(missing)
        boolean=deepcopy(limits);boolean['match_snapshot_utf8_bytes']=True;cases.append(boolean)
        negative=deepcopy(limits);negative['match_snapshot_utf8_bytes']=-1;cases.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for candidate in cases:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError):validate_limits(candidate)

    def test_exact_snapshot_bytes_and_restore_rejection(self):
        limits=snapshot_limits();required=_bytes(self.match(limits).snapshot())
        for _ in range(4):
            limits['match_snapshot_utf8_bytes']=required
            snapshot=self.match(limits).snapshot();actual=_bytes(snapshot)
            if actual==required:break
            required=actual
        self.assertEqual(_bytes(snapshot),required)
        restored=L2MatchBoundary.restore(snapshot,self.definitions,world_type=L2MatchEngine)
        self.assertEqual(restored.snapshot(),snapshot)
        lower=deepcopy(snapshot);lower['world']['state']['execution_limits']['match_snapshot_utf8_bytes']=required-1
        with self.assertRaisesRegex(ValueError,'snapshot utf8_bytes'):
            L2MatchBoundary.restore(lower,self.definitions,world_type=L2MatchEngine)
        limits['match_snapshot_utf8_bytes']=required-1;match=self.match(limits);before=match.state
        with self.assertRaisesRegex(WorldFault,'snapshot utf8_bytes'):match.snapshot()
        self.assertEqual(match.state,before)

    def test_recording_limit_fault_replays_prior_boundary_and_preserves_outcome(self):
        for episode_limit in (1,2):
            with self.subTest(episode_limit=episode_limit):
                baseline=self.runner(episode_limit=episode_limit)
                before=_bytes(baseline.initial_snapshot);baseline.decision_step();after=_bytes(baseline.match.snapshot())
                self.assertGreater(after,before+100)
                limits=snapshot_limits();limits['match_snapshot_utf8_bytes']=(before+after)//2
                runner=self.runner(limits,episode_limit=episode_limit);initial=deepcopy(runner.initial_snapshot)
                with self.assertRaisesRegex(WorldFault,'snapshot utf8_bytes'):runner.decision_step()
                trace=runner.trace()
                self.assertEqual(trace['summary']['failure']['stage'],'recording')
                self.assertEqual(trace['summary']['tick'],1)
                self.assertEqual(trace['summary']['truncated'],episode_limit==1)
                self.assertEqual(trace['final_snapshot'],initial)
                restored=L2MatchBoundary.restore(trace['final_snapshot'],self.definitions,world_type=L2MatchEngine)
                self.assertEqual(restored.snapshot(),initial)
                report=verify_trace(trace,self.definitions)
                self.assertTrue(report['failure_reproduced'])
                self.assertEqual(report['final_tick'],1)
                self.assertEqual(report['truncated'],episode_limit==1)

    def test_recording_fault_replays_from_a_later_indexed_snapshot(self):
        baseline=self.runner(episode_limit=6);sizes=[]
        for _ in range(3):
            baseline.decision_step();sizes.append(_bytes(baseline.match.snapshot()))
        self.assertGreater(sizes[2],sizes[1]+10)
        limits=snapshot_limits();limits['match_snapshot_utf8_bytes']=(sizes[1]+sizes[2])//2
        runner=self.runner(limits,episode_limit=6)
        runner.decision_step();runner.decision_step()
        with self.assertRaisesRegex(WorldFault,'snapshot utf8_bytes'):runner.decision_step()
        trace=runner.trace();self.assertEqual(trace['final_snapshot']['world']['state']['tick'],2)
        report=verify_trace(trace,self.definitions,from_tick=2)
        self.assertTrue(report['failure_reproduced']);self.assertEqual(report['final_tick'],3)

    def test_natural_winner_survives_recording_fault_and_replays(self):
        def make_runner(limits):
            preset={'beds':{'red':False,'blue':False,'green':False,'yellow':False}}
            world=L2MatchEngine.create(self.definitions,seed=169,limits=limits,
                                       match_id='snapshot-natural',preset=preset)
            plan=ChangeSet.from_state(world.state)
            for team in ('blue','green','yellow'):
                for index in (1,2,3):
                    pid=f'{team}_{index}';player=deepcopy(world.state['players'][pid])
                    player['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
                    plan.players[pid]=player
            world.commit(plan);match=L2MatchBoundary(world,episode_limit_ticks=2)
            policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
            return L2MatchRunner(match,policies,soft_timeout_ms=10000)
        baseline=make_runner(snapshot_limits());before=_bytes(baseline.initial_snapshot)
        baseline.decision_step();after=_bytes(baseline.match.snapshot())
        self.assertTrue(baseline.terminated);self.assertGreater(after,before+100)
        limits=snapshot_limits();limits['match_snapshot_utf8_bytes']=(before+after)//2
        runner=make_runner(limits)
        with self.assertRaisesRegex(WorldFault,'snapshot utf8_bytes'):runner.decision_step()
        trace=runner.trace()
        self.assertTrue(trace['summary']['terminated'])
        self.assertEqual(trace['summary']['result']['winner_team_id'],'red')
        report=verify_trace(trace,self.definitions)
        self.assertTrue(report['failure_reproduced']);self.assertTrue(report['terminated'])

    def test_generous_limit_preserves_authorized_match(self):
        runners=[]
        for limits in (observation_limits(),snapshot_limits()):
            runner=self.runner(limits);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],2)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second)
        self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual([frame['events'] for frame in runners[0].frames],
                         [frame['events'] for frame in runners[1].frames])


if __name__=='__main__':unittest.main()
