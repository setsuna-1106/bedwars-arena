"""A failed snapshot must not discard an already received external input."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_round_record_bytes import round_byte_limits
from test_l2_runner import Policy
from test_l2_snapshot_limit import snapshot_limits


class L2ExternalSnapshotFaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def runner(self,limits):
        world=L2MatchEngine.create(self.definitions,seed=229,limits=limits,match_id='external-snapshot-猫')
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        return L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=4),policies,
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)

    @staticmethod
    def packet(request_id):
        return {'protocol_version':1,'match_id':'external-snapshot-猫','player_id':'red_1',
                'decision_round_id':'round-0','observed_tick':0,'life_index':1,
                'requests':[{'request_id':request_id,'kind':'turn','payload':{'x':1,'z':0}}]}

    def receive(self,runner,request_id):
        args=({'bound_player_id':'red_1'} if runner.match.state['execution_limits']['schema_version']>=12 else {})
        return runner.receive_recorded(self.packet(request_id),**args)

    def test_external_snapshot_fault_preserves_input_and_prior_boundary(self):
        for factory in (snapshot_limits,round_byte_limits):
            with self.subTest(schema=factory()['schema_version']):
                baseline=self.runner(factory());baseline.decision_step()
                first=self.receive(baseline,'late-1');before=_bytes(baseline.match.snapshot())
                second=self.receive(baseline,'late-2');after=_bytes(baseline.match.snapshot())
                self.assertGreater(after,before+100)
                limits=factory();limits['match_snapshot_utf8_bytes']=(before+after)//2
                runner=self.runner(limits);runner.decision_step()
                self.assertEqual(self.receive(runner,'late-1'),first)
                prior=runner.match.snapshot()
                with self.assertRaisesRegex(WorldFault,'match snapshot utf8_bytes'):
                    self.receive(runner,'late-2')
                trace=runner.trace();self.assertEqual(trace['summary']['failure']['stage'],'external_recording')
                self.assertEqual(trace['final_snapshot'],prior)
                self.assertEqual([item['receipt'] for item in trace['external_inputs']],[first,second])
                self.assertFalse(trace['summary']['terminated']);self.assertFalse(trace['summary']['truncated'])
                for tick in (0,1):
                    report=verify_trace(trace,self.definitions,from_tick=tick)
                    self.assertTrue(report['failure_reproduced']);self.assertEqual(report['final_tick'],1)
                altered=deepcopy(trace);altered['external_inputs'][-1]['receipt']['request_results'][0]['reason']='OK'
                with self.assertRaises(ReplayMismatch):verify_trace(altered,self.definitions)

    def test_first_external_input_can_trigger_snapshot_limit(self):
        baseline=self.runner(round_byte_limits());before=_bytes(baseline.initial_snapshot)
        expected=self.receive(baseline,'late');after=_bytes(baseline.match.snapshot())
        self.assertGreater(after,before+100)
        limits=round_byte_limits();limits['match_snapshot_utf8_bytes']=(before+after)//2
        runner=self.runner(limits);prior=deepcopy(runner.initial_snapshot)
        with self.assertRaisesRegex(WorldFault,'match snapshot utf8_bytes'):self.receive(runner,'late')
        trace=runner.trace();self.assertEqual(trace['final_snapshot'],prior)
        self.assertEqual(trace['external_inputs'][0]['receipt'],expected)
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_unexpected_snapshot_failure_is_recorded_but_not_claimed_verified(self):
        runner=self.runner(round_byte_limits());runner.decision_step()
        with patch.object(runner.match,'snapshot',side_effect=RuntimeError('unexpected recording error')):
            with self.assertRaisesRegex(RuntimeError,'unexpected'):self.receive(runner,'late')
        trace=runner.trace();self.assertEqual(len(trace['external_inputs']),1)
        self.assertIsNotNone(trace['external_inputs'][0]['receipt'])
        self.assertEqual(trace['summary']['failure']['stage'],'external_recording')
        with self.assertRaisesRegex(ValueError,'cannot yet be replay-verified'):
            verify_trace(trace,self.definitions)


if __name__=='__main__':unittest.main()
