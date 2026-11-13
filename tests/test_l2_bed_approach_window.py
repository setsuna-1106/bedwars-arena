"""An indexed window verifies actual observations, inputs and each boundary."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('l2_bed_approach_window',
                                              ROOT / 'examples/l2-bed-approach-window.py')
window = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(window)


class L2BedApproachWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.definitions = load_l2_definitions()
        world = L2MatchEngine.create(cls.definitions, seed=53, limits=LIMITS, match_id='window-test')
        runner = L2MatchRunner(L2MatchBoundary(world, episode_limit_ticks=4),
                               make_l2_script_policies(cls.definitions), soft_timeout_ms=10000,
                               snapshot_interval_ticks=1)
        runner.run()
        cls.trace = runner.trace()

    def values(self):
        trace = self.trace
        return (deepcopy(trace['snapshots'][1]['snapshot']), deepcopy(trace['frames'][0]),
                deepcopy(trace['frames'][1:3]), deepcopy(trace['rounds'][1:3]))

    def test_short_window_checks_recorded_observations_and_frames(self):
        result = window.replay_window(*self.values(), self.definitions, 'red_3')
        self.assertEqual((result['start_tick'], result['end_tick'], result['verified_ticks']), (1, 3, 2))
        self.assertEqual(result['observations_verified'], 24)
        self.assertEqual([row['tick'] for row in result['samples']], [1, 2])
        self.assertTrue(all(row['player'] == 'red_3' for row in result['samples']))

    def test_modified_snapshot_observation_and_fact_are_rejected(self):
        snapshot, prior, frames, rounds = self.values()
        prior['match_sha256'] = 'bad'
        with self.assertRaisesRegex(ValueError, 'indexed boundary'):
            window.replay_window(snapshot, prior, frames, rounds, self.definitions, 'red_3')
        snapshot, prior, frames, rounds = self.values()
        rounds[0]['observation_sha256']['red_3'] = 'bad'
        with self.assertRaises(ValueError):
            window.replay_window(snapshot, prior, frames, rounds, self.definitions, 'red_3')
        snapshot, prior, frames, rounds = self.values()
        frames[0]['events'].append({'kind': 'not-a-recorded-fact'})
        with self.assertRaisesRegex(ValueError, 'Replay mismatch'):
            window.replay_window(snapshot, prior, frames, rounds, self.definitions, 'red_3')

    def test_unverified_audit_is_rejected_before_reading_a_file(self):
        with self.assertRaisesRegex(ValueError, 'fully replayed'):
            window.probe(Path('missing'), {}, {}, start=1, end=2, player_id='red_3')


if __name__ == '__main__':
    unittest.main()
