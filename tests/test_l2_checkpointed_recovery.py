"""Exercise durable L2 replay prefixes using real short recorded episodes."""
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
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('l2_checkpointed_recovery', ROOT / 'examples/l2-checkpointed-recovery.py')
recovery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(recovery)
FORMAL = ROOT / 'src/bedwars_arena/data/l2/execution-limits-standard-v1.json'


class CheckpointedRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = recovery.audit.matrix.make_plan((53, 71), recovery.audit.matrix.DRIVER.read_bytes())
        cls.case = next(row for row in cls.plan['cases'] if row['name'] == 's53-blue-r1')

    def record(self, root, ticks=5):
        plan = deepcopy(self.plan)
        plan.update(episode_limit_ticks=ticks, snapshot_every=2, checkpoint_every=1, progress_every=1)
        output = root / 'record'
        command = [sys.executable, str(recovery.audit.matrix.DRIVER), '--limits', str(FORMAL), '--output', str(output),
                   '--seed', '53', '--focus-team', 'blue', '--seat-rotation', '1', '--episode-limit', str(ticks),
                   '--snapshot-every', '2', '--checkpoint-every', '1', '--progress-every', '1']
        result = subprocess.run(command, cwd=root, env={**os.environ, 'OPENBLAS_NUM_THREADS': '1'},
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        return plan, output, root / 'proof'

    @staticmethod
    def interrupt_at(target):
        def interrupt(tick):
            if tick == target:
                raise InterruptedError('simulated shutdown after durable checkpoint')
        return interrupt

    def test_real_resume_checks_suffix_and_produces_full_evidence(self):
        with tempfile.TemporaryDirectory(prefix='l2-checkpoint-recovery-') as tmp:
            plan, record, proof = self.record(Path(tmp))
            original_summary = (record / 'summary.json').read_bytes()
            original = json.loads(original_summary)
            original_trace = recovery.digest(record / 'trace/trace.json')
            with redirect_stdout(io.StringIO()), self.assertRaises(InterruptedError):
                recovery.recover(plan, self.case, record, proof, on_checkpoint=self.interrupt_at(2))
            self.assertTrue((proof / 'segment-0000000002.json').exists())
            self.assertFalse((proof / 'final.json').exists())
            self.assertFalse((record / 'recovered-summary.json').exists())
            with patch.object(recovery, 'verify_trace', wraps=recovery.verify_trace) as replay, redirect_stdout(io.StringIO()):
                result = recovery.recover(plan, self.case, record, proof)
            self.assertEqual(replay.call_args.kwargs['from_tick'], 2)
            report = json.loads((record / 'recovered-summary.json').read_text())
            self.assertEqual(report['replay'], original['replay'])
            self.assertEqual(report['game'], original['game'])
            self.assertEqual(report['verification_method'], recovery.METHOD)
            self.assertEqual(result['verification'], 'recovered-replay-and-hash')
            self.assertEqual(recovery.verify_published(plan, self.case, record)['final_tick'], 5)
            self.assertEqual(recovery.digest(record / 'trace/trace.json'), original_trace)
            self.assertEqual((record / 'summary.json').read_bytes(), original_summary)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(recovery.recover(plan, self.case, record, proof)['case'], self.case['name'])
            with patch.object(recovery.audit.matrix, 'validated_plan', return_value=plan), redirect_stdout(io.StringIO()) as text:
                self.assertEqual(recovery.audit.main(['unused-plan', '--recovered-record',
                                                       f'{self.case["name"]}={record}']), 0)
            self.assertEqual(json.loads(text.getvalue())['cases'][0]['verification'], 'recovered-replay-and-hash')

    def test_changed_trace_or_discontinuous_chain_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='l2-checkpoint-guards-') as tmp:
            plan, record, proof = self.record(Path(tmp))
            with redirect_stdout(io.StringIO()), self.assertRaises(InterruptedError):
                recovery.recover(plan, self.case, record, proof, on_checkpoint=self.interrupt_at(4))
            trace = record / 'trace/trace.json'
            raw = trace.read_bytes()
            trace.write_bytes(raw + b' ')
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, 'checkpoint'):
                recovery.recover(plan, self.case, record, proof)
            trace.write_bytes(raw)
            first = proof / 'segment-0000000002.json'
            saved = first.read_bytes()
            first.unlink()
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, 'checkpoint'):
                recovery.recover(plan, self.case, record, proof)
            first.write_bytes(saved)
            item = json.loads(saved)
            item['previous_sha256'] = 'wrong'
            first.write_text(json.dumps(item), encoding='utf-8')
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, 'checkpoint'):
                recovery.recover(plan, self.case, record, proof)
            self.assertFalse((record / 'recovered-summary.json').exists())

    def test_process_exit_after_checkpoint_can_resume_in_new_process(self):
        with tempfile.TemporaryDirectory(prefix='l2-checkpoint-process-') as tmp:
            root = Path(tmp)
            plan, record, proof = self.record(root)
            inputs = root / 'inputs.json'
            inputs.write_text(json.dumps({'plan': plan, 'case': self.case, 'record': str(record),
                                          'proof': str(proof)}), encoding='utf-8')
            source = '''\
import importlib.util, json, os, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location('checkpointed', sys.argv[1])
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
data = json.loads(Path(sys.argv[2]).read_text())
def stop(tick):
    if tick == 2: os._exit(91)
module.recover(data['plan'], data['case'], data['record'], data['proof'],
               on_checkpoint=stop if sys.argv[3] == 'stop' else None)
'''
            command = [sys.executable, '-c', source, str(ROOT / 'examples/l2-checkpointed-recovery.py'), str(inputs)]
            env = {**os.environ, 'OPENBLAS_NUM_THREADS': '1'}
            first = subprocess.run([*command, 'stop'], cwd=root, env=env, capture_output=True, text=True, timeout=90)
            self.assertEqual(first.returncode, 91, first.stderr)
            self.assertTrue((proof / 'segment-0000000002.json').exists())
            self.assertFalse((record / 'recovered-summary.json').exists())
            second = subprocess.run([*command, 'resume'], cwd=root, env=env, capture_output=True, text=True, timeout=90)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(recovery.verify_published(plan, self.case, record)['final_tick'], 5)

    def test_bad_prefix_or_final_summary_never_publishes_success(self):
        with tempfile.TemporaryDirectory(prefix='l2-checkpoint-corrupt-') as tmp:
            plan, record, proof = self.record(Path(tmp))
            trace_path = record / 'trace/trace.json'
            original = json.loads(trace_path.read_text())
            changed = deepcopy(original)
            changed['frames'][0]['match_sha256'] = '0' * 64
            trace_path.write_text(json.dumps(changed), encoding='utf-8')
            with redirect_stdout(io.StringIO()), self.assertRaises(Exception):
                recovery.recover(plan, self.case, record, proof)
            self.assertFalse(list(proof.glob('segment-*.json')))
            changed = deepcopy(original)
            changed['summary']['rewards']['blue_1'] = 1
            trace_path.write_text(json.dumps(changed), encoding='utf-8')
            with redirect_stdout(io.StringIO()), self.assertRaises(Exception):
                recovery.recover(plan, self.case, record, proof)
            self.assertTrue((proof / 'segment-0000000004.json').exists())
            self.assertFalse((proof / 'final.json').exists())
            self.assertFalse((record / 'recovered-summary.json').exists())

    def test_interruption_at_final_index_still_requires_final_checks(self):
        with tempfile.TemporaryDirectory(prefix='l2-checkpoint-final-') as tmp:
            plan, record, proof = self.record(Path(tmp), ticks=4)
            with redirect_stdout(io.StringIO()), self.assertRaises(InterruptedError):
                recovery.recover(plan, self.case, record, proof, on_checkpoint=self.interrupt_at(4))
            self.assertFalse((proof / 'final.json').exists())
            with patch.object(recovery, 'verify_trace', wraps=recovery.verify_trace) as replay, redirect_stdout(io.StringIO()):
                recovery.recover(plan, self.case, record, proof)
            self.assertEqual(replay.call_args.kwargs['from_tick'], 4)
            final = json.loads((proof / 'final.json').read_text())
            self.assertEqual((final['start_tick'], final['end_tick'], final['checked_ticks']), (4, 4, 0))
            self.assertEqual(recovery.verify_published(plan, self.case, record)['final_tick'], 4)
            final['suffix_replay']['verified_from_tick'] = 1
            (proof / 'final.json').write_text(json.dumps(final), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'checkpoint'):
                recovery.verify_published(plan, self.case, record)


if __name__ == '__main__':
    unittest.main(verbosity=2)
