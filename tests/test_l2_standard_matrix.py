"""The planned standard matrix is explicit, reproducible and never starts on plan."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'examples' / 'l2-standard-matrix.py'
SPEC = importlib.util.spec_from_file_location('l2_standard_matrix', SCRIPT)
matrix = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(matrix)


class L2StandardMatrixTests(unittest.TestCase):
    def test_plan_covers_seeds_bases_and_rotated_seats(self):
        value = matrix.make_plan((53, 71), matrix.DRIVER.read_bytes())
        cases = value['cases']
        self.assertEqual(len(cases), 24)
        self.assertEqual(len({case['name'] for case in cases}), 24)
        self.assertEqual(value['episode_limit_ticks'], 20000)
        self.assertIsNone(value['preset'])
        for seed in (53, 71):
            for focus in ('red', 'blue', 'green', 'yellow'):
                rows = [case for case in cases if case['seed'] == seed and case['focus_team'] == focus]
                self.assertEqual({case['seat_rotation'] for case in rows}, {0, 1, 2})
                for seat in range(1, 4):
                    self.assertEqual({case['role_by_player'][f'{focus}_{seat}'] for case in rows},
                                     set(matrix.BASELINE))
                for case in rows:
                    for team, roles in case['roles_by_team'].items():
                        if team != focus:
                            self.assertEqual(roles, list(matrix.BASELINE))
        # The r0 configurations are deliberately identical across focus labels.
        first = [case for case in cases if case['seed'] == 53 and case['seat_rotation'] == 0]
        self.assertTrue(all(case['role_by_player'] == first[0]['role_by_player'] for case in first))

    def test_plan_and_dry_run_do_not_start_a_game(self):
        with tempfile.TemporaryDirectory(prefix='l2-matrix-') as directory:
            root = Path(directory) / 'plan'
            with patch.object(matrix.subprocess, 'run', side_effect=AssertionError('unexpected game')):
                self.assertEqual(matrix.main(['plan', str(root)]), 0)
                output = Path(directory) / 'selected-game'
                self.assertEqual(matrix.main(['case', str(root), 's53-blue-r1', '--output', str(output),
                                              '--dry-run']), 0)
            self.assertFalse(output.exists())
            command = matrix.case_command(root, 's53-blue-r1', output)
            self.assertEqual(command[command.index('--episode-limit') + 1], '20000')
            self.assertEqual(command[command.index('--focus-team') + 1], 'blue')
            self.assertEqual(command[command.index('--seat-rotation') + 1], '1')
            self.assertNotIn('--stop-after', command)
            with self.assertRaises(ValueError):
                matrix.case_command(root, 'does-not-exist', output)
            output.mkdir()
            with self.assertRaises(FileExistsError):
                matrix.case_command(root, 's53-blue-r1', output)

    def test_tampered_plan_driver_and_limits_are_rejected(self):
        with tempfile.TemporaryDirectory(prefix='l2-matrix-') as directory:
            root = Path(directory) / 'plan'
            matrix.prepare(root, (53, 71))
            output = Path(directory) / 'game'
            for path, mutate in (
                    (root / 'matrix-plan.json', lambda text: text.replace('l2-tool-raider', 'modified', 1)),
                    (root / 'trial-driver.py', lambda text: text + '\n# changed\n'),
                    (root / 'limits.json', lambda text: text.replace('l2-standard-cpu-v1', 'changed', 1))):
                original = path.read_text(encoding='utf-8')
                path.write_text(mutate(original), encoding='utf-8')
                with self.subTest(path=path.name), self.assertRaises(ValueError):
                    matrix.case_command(root, 's53-blue-r1', output)
                path.write_text(original, encoding='utf-8')

    def test_invalid_seeds_leave_no_plan(self):
        with tempfile.TemporaryDirectory(prefix='l2-matrix-') as directory:
            for seeds in ((53, 53), (-1, 4), (1, 2**64)):
                root = Path(directory) / str(seeds[0])
                with self.subTest(seeds=seeds), self.assertRaises(ValueError):
                    matrix.prepare(root, seeds)
                self.assertFalse(root.exists())


if __name__ == '__main__':
    unittest.main()
