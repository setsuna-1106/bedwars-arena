"""The profiling harness must preserve the ordinary L1 recording and replay."""

import importlib.util
from pathlib import Path
import tempfile
import unittest


PATH = Path(__file__).resolve().parents[1] / 'examples' / 'l2-s0-probe.py'
SPEC = importlib.util.spec_from_file_location('l2_s0_probe', PATH)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class S0ProbeTests(unittest.TestCase):
    def test_instrumentation_preserves_records_and_replay(self):
        with tempfile.TemporaryDirectory(prefix='bedwars-s0-test-') as directory:
            root = Path(directory)
            for scenario in probe.SCENARIOS:
                with self.subTest(scenario=scenario):
                    plain = probe.run_case(scenario, 3, 101, root / (scenario + '-plain'),
                                           instrumented=False)
                    measured = probe.run_case(scenario, 3, 101, root / (scenario + '-measured'),
                                              instrumented=True, profile=True)
                    self.assertEqual(plain['hashes'], measured['hashes'])
                    self.assertTrue(plain['replay']['valid'] and measured['replay']['valid'])
                    self.assertEqual(measured['replay']['ticks_compared'], 3)
                    self.assertEqual(measured['fallback_count'], 0)
                    self.assertTrue(measured['summary']['truncated'])
                    self.assertEqual(measured['temporary_l1_limits_not_l2'], probe.TEMPORARY_LIMITS)
                    self.assertGreater(measured['cprofile_summary']['validate_state_calls'], 0)
                    self.assertIn('30', measured['phase_seconds_inclusive'])
                    peaks = measured['peak_counts_sampled_at_commits_and_input']
                    if scenario == 'entity_dense':
                        self.assertGreaterEqual(peaks['ground_entities'], 48)
                    if scenario == 'continuous':
                        self.assertEqual(peaks['active_movements'], 4)
                        self.assertGreaterEqual(peaks['request_records'], 24)

    def test_rejects_bad_case_or_existing_output(self):
        with tempfile.TemporaryDirectory(prefix='bedwars-s0-test-') as directory:
            with self.assertRaises(ValueError):
                probe.run_case('unknown', 1, 101, Path(directory) / 'out', instrumented=False)
            with self.assertRaises(ValueError):
                probe.run_case('standard', 0, 101, Path(directory) / 'out', instrumented=False)
            with self.assertRaises(FileExistsError):
                probe.run_case('standard', 1, 101, directory, instrumented=False)
            with self.assertRaises(ValueError):
                probe.run_case('standard', 1, 101, Path(directory) / 'out', instrumented=False, profile=True)


if __name__ == '__main__':
    unittest.main()
