"""Verify durable viewer export against the existing complete replay exporter."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import _verify_trace
from bedwars_arena.replay.l2_viewer import export_l2_viewer
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS
from test_l2_runner import Policy


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'examples/l2-checkpointed-viewer.py'
SPEC = importlib.util.spec_from_file_location('l2_checkpointed_viewer', SCRIPT)
durable = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(durable)


class CheckpointedViewerTests(unittest.TestCase):
    def sample(self, root):
        definitions = load_l2_definitions()
        world = L2MatchEngine.create(definitions, seed=71, limits=LIMITS, match_id='checkpointed-viewer')
        match = L2MatchBoundary(world, episode_limit_ticks=5, decision_interval=2)
        policies = {row['player_id']: Policy() for row in definitions.scenario.data['players']}
        runner = L2MatchRunner(match, policies, soft_timeout_ms=5000, snapshot_interval_ticks=2)
        runner.run()
        trace = runner.trace()
        record = root / 'record'
        record.mkdir()
        (record / 'trace.json').write_text(json.dumps(trace, ensure_ascii=False), encoding='utf-8')
        expected = {'monitor_stopped': False, 'trace_sha256': durable.digest(record / 'trace.json'),
                    'game': trace['summary'], 'replay': _verify_trace(trace, definitions)}
        summary = root / 'summary.json'
        summary.write_text(json.dumps(expected, ensure_ascii=False), encoding='utf-8')
        reference = export_l2_viewer(record, root / 'reference.html')
        return record, summary, reference

    def test_resume_produces_byte_identical_html_and_is_idempotent(self):
        with tempfile.TemporaryDirectory(prefix='l2-durable-viewer-') as tmp:
            root = Path(tmp)
            record, summary, reference = self.sample(root)
            output = root / 'output'

            def interrupt(tick):
                if tick == 2:
                    raise InterruptedError('simulated shutdown')

            with redirect_stdout(io.StringIO()), self.assertRaises(InterruptedError):
                durable.run_export(record, summary, output, on_checkpoint=interrupt)
            self.assertTrue((output / 'segment-0000000002.json').exists())
            self.assertFalse((output / 'viewer.html').exists())
            with redirect_stdout(io.StringIO()):
                report = durable.run_export(record, summary, output)
            self.assertEqual((output / 'viewer.html').read_bytes(), reference.read_bytes())
            self.assertEqual(report['checkpoint_segments'], 2)
            self.assertEqual((report['verification']['verified_from_tick'], report['verification']['checked_ticks']), (0, 5))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(durable.run_export(record, summary, output), report)

    def test_real_process_exit_at_checkpoint_can_resume(self):
        with tempfile.TemporaryDirectory(prefix='l2-durable-viewer-process-') as tmp:
            root = Path(tmp)
            record, summary, reference = self.sample(root)
            output = root / 'output'
            code = '''\
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location('durable', sys.argv[1])
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
def stop(tick):
    if tick == 2: os._exit(91)
module.run_export(sys.argv[2], sys.argv[3], sys.argv[4], on_checkpoint=stop)
'''
            result = subprocess.run([sys.executable, '-c', code, str(SCRIPT), str(record), str(summary), str(output)],
                                    cwd=root, env={**os.environ, 'OPENBLAS_NUM_THREADS': '1'},
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 91, result.stderr)
            self.assertFalse((output / 'viewer.html').exists())
            with redirect_stdout(io.StringIO()):
                durable.run_export(record, summary, output)
            self.assertEqual((output / 'viewer.html').read_bytes(), reference.read_bytes())

    def test_corrupt_checkpoint_or_changed_trace_never_publishes_html(self):
        with tempfile.TemporaryDirectory(prefix='l2-durable-viewer-corrupt-') as tmp:
            root = Path(tmp)
            record, summary, _ = self.sample(root)
            output = root / 'output'

            def interrupt(tick):
                if tick == 2:
                    raise InterruptedError('simulated shutdown')

            with redirect_stdout(io.StringIO()), self.assertRaises(InterruptedError):
                durable.run_export(record, summary, output, on_checkpoint=interrupt)
            segment = output / 'segment-0000000002.json'
            original = segment.read_bytes()
            changed = json.loads(original)
            changed['payload']['frames'][0]['tick'] = 999
            segment.write_text(json.dumps(changed, ensure_ascii=False), encoding='utf-8')
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, 'Corrupt viewer checkpoint'):
                durable.run_export(record, summary, output)
            segment.write_bytes(original)
            trace = record / 'trace.json'
            original_trace = trace.read_bytes()
            trace.write_bytes(original_trace + b' ')
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, 'summary does not bind'):
                durable.run_export(record, summary, output)
            self.assertFalse((output / 'viewer.html').exists())

    def test_html_escaping_matches_existing_exporter(self):
        self.assertEqual(durable.html_safe('&<>\u2028\u2029'),
                         '\\u0026\\u003c\\u003e\\u2028\\u2029')

    def test_invalid_suffix_does_not_publish_final_or_html(self):
        with tempfile.TemporaryDirectory(prefix='l2-durable-viewer-suffix-') as tmp:
            root = Path(tmp)
            record, summary, _ = self.sample(root)
            trace_path = record / 'trace.json'
            trace = json.loads(trace_path.read_text(encoding='utf-8'))
            trace['frames'][2]['match_sha256'] = '0' * 64
            trace_path.write_text(json.dumps(trace, ensure_ascii=False), encoding='utf-8')
            expected = json.loads(summary.read_text(encoding='utf-8'))
            expected['trace_sha256'] = durable.digest(trace_path)
            summary.write_text(json.dumps(expected, ensure_ascii=False), encoding='utf-8')
            output = root / 'output'
            with redirect_stdout(io.StringIO()), self.assertRaises(ReplayMismatch):
                durable.run_export(record, summary, output)
            self.assertTrue((output / 'segment-0000000002.json').exists())
            self.assertFalse((output / 'final.json').exists())
            self.assertFalse((output / 'viewer.html').exists())

    def test_space_guard_stops_before_publishing_and_can_resume(self):
        with tempfile.TemporaryDirectory(prefix='l2-durable-viewer-space-') as tmp:
            root = Path(tmp)
            record, summary, reference = self.sample(root)
            output = root / 'output'

            def no_space():
                raise OSError('insufficient free space')

            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(OSError, 'insufficient free space'):
                durable.run_export(record, summary, output, space_guard=no_space)
            self.assertFalse((output / 'viewer.html').exists())
            self.assertFalse(list(output.glob('segment-*.json')))
            with redirect_stdout(io.StringIO()):
                durable.run_export(record, summary, output)
            self.assertEqual((output / 'viewer.html').read_bytes(), reference.read_bytes())


if __name__ == '__main__':
    unittest.main(verbosity=2)
