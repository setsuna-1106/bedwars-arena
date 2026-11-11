"""Runner boundaries remain isolated when retaining an already detached snapshot."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_external_binding import binding_limits
from test_l2_runner import StatefulPolicy


class L2RunnerSnapshotOwnershipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def runner(self,limits=None):
        world=L2MatchEngine.create(self.definitions,seed=211,limits=limits or binding_limits(),match_id='ownership')
        policies={row['player_id']:StatefulPolicy() for row in self.definitions.scenario.data['players']}
        return L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=3),policies,
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)

    def test_public_checkpoints_and_index_are_independent_of_private_boundary(self):
        runner=self.runner();runner.decision_step();expected=runner.match.snapshot()
        checkpoint=runner.checkpoint();public=runner.match.snapshot()
        checkpoint['match']['world']['state']['tick']=999
        public['world']['state']['tick']=999
        self.assertEqual(runner._last_complete_snapshot,expected)
        indexed=deepcopy(runner.snapshots[-1])
        runner.snapshots[-1]['snapshot']['world']['state']['tick']=999
        self.assertEqual(runner._last_complete_snapshot,expected)
        runner.snapshots[-1]=indexed
        runner.run();trace=runner.trace();trace['final_snapshot']['world']['state']['tick']=999
        self.assertEqual(runner.trace()['final_snapshot']['world']['state']['tick'],3)
        self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)

    def test_recorded_retry_preserves_an_independent_checkpoint(self):
        runner=self.runner();runner.decision_step()
        packet={'protocol_version':1,'match_id':'ownership','player_id':'red_1',
                'decision_round_id':'round-0','observed_tick':0,'life_index':1,
                'requests':[{'request_id':'late','kind':'turn','payload':{'x':1,'z':0}}]}
        runner.receive_recorded(packet,bound_player_id='red_1')
        expected=runner.match.snapshot();checkpoint=runner.checkpoint()
        checkpoint['match']['world']['state']['execution']['request_records']['red_1'].clear()
        self.assertEqual(runner._last_complete_snapshot,expected)
        self.assertIn('late',runner.match.state['execution']['request_records']['red_1'])
        runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)

    def test_frame_fault_retains_the_previous_detached_boundary(self):
        limits=binding_limits();limits['frame_record_limits']['count']=1
        runner=self.runner(limits);runner.decision_step();prior=runner.match.snapshot()
        with self.assertRaisesRegex(ValueError,'frame record count'):runner.decision_step()
        current=runner.match.snapshot();current['world']['state']['tick']=999
        trace=runner.trace();self.assertEqual(trace['final_snapshot'],prior)
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=1)['failure_reproduced'])


if __name__=='__main__':unittest.main()
