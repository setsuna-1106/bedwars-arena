"""Exercise tactical decisions and session recovery in the L2 engine."""

import json
import unittest

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.agents.l2_tactical import TacticalRaider
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import L2MatchRunner


class L2TacticalRaiderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.definitions = load_l2_definitions()

    def policies(self):
        policies = make_l2_script_policies(self.definitions)
        policies['red_3'] = TacticalRaider(builder_id=policies['red_3'].builder_id)
        return policies

    def runner(self, focus_x, opponent_x, *, health=20, limit):
        preset = {'players': {
            'red_3': {'x': focus_x, 'z': 0.5, 'facing_x': -1, 'facing_z': 0,
                      'health': health, 'protection_ticks': 0},
            'blue_2': {'x': opponent_x, 'z': 0.5, 'facing_x': 1, 'facing_z': 0, 'protection_ticks': 0},
        }}
        world = L2MatchEngine.create(self.definitions, seed=53, limits=load_formal_l2_limits(),
                                     match_id='tactical-raider-test', preset=preset)
        match = L2MatchBoundary(world, episode_limit_ticks=limit)
        return L2MatchRunner(match, self.policies(), soft_timeout_ms=10000)

    def test_low_health_raider_steps_out_of_melee_range(self):
        runner = self.runner(0.5, -2.15, health=4, limit=1)
        runner.run()
        life = runner.match.state['players']['red_3']['life']
        self.assertEqual(life['vitality']['health'], 4)
        self.assertGreater(life['spatial']['x'], 0.5)
        self.assertFalse(runner.rounds[0]['faults'])

    def test_edge_combat_recovers_a_session_with_residual_knockback(self):
        runner = self.runner(8.55, 6.55, limit=17)
        runner.decision_step()
        self.assertEqual(runner.match.state['players']['red_3']['life']['vitality']['health'], 16)
        runner.decision_step()
        checkpoint = json.loads(json.dumps(runner.checkpoint(), allow_nan=False))
        self.assertGreater(checkpoint['sessions']['red_3']['state']['motion_history']['knockback'][0], 0)

        resumed = L2MatchRunner.restore_checkpoint(checkpoint, self.definitions, self.policies())
        runner.run()
        resumed.run()
        self.assertEqual(runner.trace(), resumed.trace())
        self.assertEqual(runner.match.state['players']['red_3']['life']['kind'], 'alive')
        self.assertFalse(any(row['faults'] for row in runner.rounds))
