"""The diagnostic reads indexed boundaries and keeps observations authorized."""
import importlib.util
import mmap
from pathlib import Path
import tempfile
import unittest

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import L2MatchRunner, _hash
from test_l2_life import LIMITS


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('l2_bed_approach_probe', ROOT / 'examples/l2-bed-approach-probe.py')
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class L2BedApproachProbeTests(unittest.TestCase):
    def test_rejects_malformed_audit_before_reading_the_trace(self):
        with self.assertRaisesRegex(ValueError, 'passed trial audit'):
            probe.probe(Path('missing-trace.json'), {'game': None}, {}, [0])
        with self.assertRaisesRegex(ValueError, 'passed trial audit'):
            probe.probe(Path('missing-trace.json'), None, {}, [0])

    def test_json_reader_handles_chunked_unicode_and_rejects_truncation(self):
        prefix = b'{"text":"'
        content = prefix + b'x' * (1024 * 1024 - len(prefix) - 1) + '猫'.encode() + b'"}'
        with tempfile.TemporaryFile() as source:
            source.write(content); source.flush()
            with mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                self.assertTrue(probe.json_at(data, 0)['text'].endswith('猫'))
        with tempfile.TemporaryFile() as source:
            source.write(b'{"text":'); source.flush()
            with mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                with self.assertRaisesRegex(ValueError, 'incomplete'):
                    probe.json_at(data, 0)
        with tempfile.TemporaryFile() as source:
            source.write(b'{"text":"ok"}\xe7'); source.flush()
            with mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                with self.assertRaisesRegex(ValueError, 'encoding'):
                    probe.json_at(data, 0)

    def test_actual_index_restores_all_recorded_observations(self):
        definitions = load_l2_definitions()
        world = L2MatchEngine.create(definitions, seed=53, limits=LIMITS, match_id='bed-probe-test')
        runner = L2MatchRunner(L2MatchBoundary(world, episode_limit_ticks=3),
                               make_l2_script_policies(definitions), soft_timeout_ms=10000,
                               snapshot_interval_ticks=1)
        runner.run()
        with tempfile.TemporaryDirectory(prefix='l2-bed-probe-') as directory:
            trace = runner.write_trace(Path(directory) / 'trace') / 'trace.json'
            with trace.open('rb') as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                snapshots = data.find(b',"snapshots":['); rounds = data.find(b',"rounds":[')
                snapshot, record = probe.indexed_boundary(data, 1, snapshots, rounds)
                with self.assertRaisesRegex(ValueError, 'No indexed'):
                    probe.indexed_boundary(data, 4, snapshots, rounds)
            match = L2MatchBoundary.restore(snapshot, definitions, world_type=L2MatchEngine)
            match.open_round(record['round_id'])
            roster = [player['player_id'] for player in definitions.scenario.data['players']]
            observations = {pid: match.observe(pid) for pid in roster}
            self.assertEqual({pid: _hash(obs) for pid, obs in observations.items()}, record['observation_sha256'])
            sample = probe.raider_sample(observations['red_3'], [], 'red_3', 1)
            self.assertEqual((sample['team'], sample['target']), ('red', 'blue'))
            self.assertIsNotNone(sample['target_distance'])


if __name__ == '__main__':
    unittest.main()
