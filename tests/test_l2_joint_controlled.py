"""The S7 joint example proves a replayable multi-mechanism controlled episode."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'examples' / 'l2-joint-controlled.py'


class L2JointControlledTests(unittest.TestCase):
    def test_joint_episode_and_existing_output_protection(self):
        with tempfile.TemporaryDirectory(prefix='l2-joint-') as directory:
            root = Path(directory) / 'run'
            command = [sys.executable, str(SCRIPT), '--output', str(root)]
            environment = {**os.environ, 'OPENBLAS_NUM_THREADS': '1'}
            result = subprocess.run(command, cwd=directory, env=environment,
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((root / 'summary.json').read_text())
            self.assertEqual(report['kind'], 'l2-joint-controlled')
            self.assertEqual(len(report['checks']), 15)
            self.assertTrue(all(report['checks'].values()))
            self.assertEqual((report['summary']['tick'], report['summary']['terminated'],
                              report['summary']['truncated']), (6, False, True))
            self.assertEqual((report['full_replay']['checked_ticks'], report['suffix_replay']['checked_ticks']),
                             (6, 4))
            self.assertEqual(report['facts']['trap_triggered'], 1)
            before = (root / 'summary.json').read_bytes()
            second = subprocess.run(command, cwd=directory, env=environment,
                                    capture_output=True, text=True, timeout=30)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual((root / 'summary.json').read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
