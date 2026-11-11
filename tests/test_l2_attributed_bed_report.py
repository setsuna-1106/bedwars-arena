"""Both report paths handle actual committed, player-attributed bed facts."""
import importlib.util
from pathlib import Path
import unittest

from bedwars_arena.agents.l2_scripts import ToolRaider
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS

ROOT=Path(__file__).resolve().parents[1]


def load_script(name,filename):
    spec=importlib.util.spec_from_file_location(name,ROOT/'examples'/filename)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


class Idle:
    name='bed-report-idle';version='1'
    def act(self,observation):return []


class L2AttributedBedReportTests(unittest.TestCase):
    def test_real_player_bed_fact_uses_happened_at_in_both_reports(self):
        definitions=load_l2_definitions();bag={'wooden_sword':1,'shears':1,'pickaxe_1':1}
        preset={'players':{'red_1':{'x':38.5,'z':-0.5,'facing_x':1,'facing_z':0,'held_item':'shears',
                                    'inventory':bag,'pickaxe_tier':1,'protection_ticks':0}}}
        world=L2MatchEngine.create(definitions,seed=53,limits=LIMITS,match_id='bed-report',preset=preset)
        policies={row['player_id']:Idle() for row in definitions.scenario.data['players']}
        policies['red_1']=ToolRaider()
        runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=41),policies,
                             soft_timeout_ms=10000,snapshot_interval_ticks=20)
        outcome=runner.run();trace=runner.trace()
        self.assertTrue(outcome['truncated'])
        self.assertEqual(verify_trace(trace,definitions)['checked_ticks'],41)
        facts=[event for frame in trace['frames'] for event in frame['events']]
        real=[event for event in facts if event['kind']=='bed_destroyed']
        self.assertEqual(len(real),1)
        self.assertEqual(real[0]['happened_at'],41)
        self.assertNotIn('tick',real[0])
        expected=[{'tick':41,'player_id':'red_1','team_id':'blue','attacker_team_id':'red'}]
        matrix=load_script('l2_matrix_report_for_bed','l2-standard-matrix-report.py')
        trial=load_script('l2_trial_report_for_bed','l2-standard-trial-report.py')
        self.assertEqual(matrix.attributed_beds(facts),expected)
        self.assertEqual(trial.attributed_beds(iter(facts)),expected)


if __name__=='__main__':unittest.main()
