"""A saved prefix must not hide a bad frame in the resumed suffix."""
from contextlib import redirect_stdout
from copy import deepcopy
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bedwars_arena.replay.verify import ReplayMismatch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('l2_checkpointed_suffix', ROOT / 'examples/l2-checkpointed-recovery.py')
recovery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(recovery)


class CheckpointedSuffixGuardTests(unittest.TestCase):
    def test_corrupt_suffix_is_rejected_after_a_valid_durable_prefix(self):
        with tempfile.TemporaryDirectory(prefix='l2-checkpoint-suffix-') as tmp:
            root = Path(tmp)
            plan = recovery.audit.matrix.make_plan((53, 71), recovery.audit.matrix.DRIVER.read_bytes())
            case = next(row for row in plan['cases'] if row['name'] == 's53-blue-r1')
            plan = deepcopy(plan)
            plan.update(episode_limit_ticks=5, snapshot_every=2, checkpoint_every=1, progress_every=1)
            record, proof = root / 'record', root / 'proof'
            command = [sys.executable, str(recovery.audit.matrix.DRIVER), '--limits',
                       str(ROOT / 'src/bedwars_arena/data/l2/execution-limits-standard-v1.json'),
                       '--output', str(record), '--seed', '53', '--focus-team', 'blue', '--seat-rotation', '1',
                       '--episode-limit', '5', '--snapshot-every', '2', '--checkpoint-every', '1', '--progress-every', '1']
            result = subprocess.run(command, cwd=root, env={**os.environ, 'OPENBLAS_NUM_THREADS': '1'},
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            trace_path = record / 'trace/trace.json'
            trace = json.loads(trace_path.read_text())
            trace['frames'][2]['match_sha256'] = '0' * 64  # Tick 3 is between indexed snapshots 2 and 4.
            trace_path.write_text(json.dumps(trace), encoding='utf-8')
            def stop(tick):
                if tick == 2:
                    raise InterruptedError('simulated interruption')
            with redirect_stdout(io.StringIO()), self.assertRaises(InterruptedError):
                recovery.recover(plan, case, record, proof, on_checkpoint=stop)
            self.assertTrue((proof / 'segment-0000000002.json').exists())
            with redirect_stdout(io.StringIO()), self.assertRaises(ReplayMismatch):
                recovery.recover(plan, case, record, proof)
            self.assertFalse((proof / 'final.json').exists())
            self.assertFalse((record / 'recovered-summary.json').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
