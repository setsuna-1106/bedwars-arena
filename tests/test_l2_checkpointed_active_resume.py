"""Check durable active-prefix restoration against the unchanged trial driver."""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'examples/l2-checkpointed-active-resume.py'
SPEC = importlib.util.spec_from_file_location('active_prefix', SCRIPT)
module = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(module)
DRIVER = module.helper.audit.matrix.DRIVER
LIMITS = ROOT / 'src/bedwars_arena/data/l2/execution-limits-standard-v1.json'
ENV = {**os.environ, 'OPENBLAS_NUM_THREADS': '1'}


class ActiveCheckpointResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='l2-active-prefix-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.plan = module.helper.audit.matrix.make_plan((53, 71), DRIVER.read_bytes())
        self.plan.update(episode_limit_ticks=8, snapshot_every=2, checkpoint_every=1, progress_every=1)
        self.case = next(row for row in self.plan['cases'] if row['name'] == 's53-red-r2')
        self.source_dir = self.root / 'source'
        command = self.command(self.source_dir) + ['--stop-after', '6']
        result = subprocess.run(command, cwd=self.root, env=ENV, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.source = self.source_dir / 'checkpoint.json'; self.source_sha = module.helper.digest(self.source)
        self.proof = self.root / 'proof'

    def command(self, output, resume=None):
        command = [sys.executable, '-u', str(DRIVER), '--limits', str(LIMITS), '--output', str(output),
                   '--seed', '53', '--focus-team', 'red', '--seat-rotation', '2', '--episode-limit', '8',
                   '--snapshot-every', '2', '--checkpoint-every', '1', '--progress-every', '1']
        if resume is not None: command += ['--resume', str(resume)]
        return command

    def wrapped(self, output, *, stop_at=None, expected_sha=None):
        data = {'command': self.command(output, self.source), 'source': str(self.source),
                'sha': expected_sha or self.source_sha, 'proof': str(self.proof),
                'stop_at': stop_at,
                'binding': {'plan': self.plan, 'case': self.case, 'binding': {'test': 'fixed-binding'}}}
        inputs = self.root / 'wrapper-inputs.json'; inputs.write_text(json.dumps(data), encoding='utf-8')
        runner = '''\
import importlib.util,json,os,sys
from pathlib import Path
spec=importlib.util.spec_from_file_location('active_prefix',sys.argv[1])
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
data=json.loads(Path(sys.argv[2]).read_text())
def stop(tick):
    if tick == data['stop_at']: os._exit(91)
module.run_driver(data['command'],data['source'],data['sha'],data['proof'],data['binding'],
                  on_checkpoint=stop if data['stop_at'] is not None else None)
'''
        return subprocess.run([sys.executable, '-c', runner, str(SCRIPT), str(inputs)],
                              cwd=self.root, env=ENV, capture_output=True, text=True, timeout=90)

    def test_real_exit_resumes_indexed_prefix_and_matches_full_driver_replay(self):
        output = self.root / 'resumed'
        first = self.wrapped(output, stop_at=2)
        self.assertEqual(first.returncode, 91, first.stderr)
        self.assertTrue((self.proof / 'segments/segment-0000000002.json').exists())
        self.assertFalse((self.proof / 'segments/final.json').exists())
        self.assertFalse(output.exists())
        second = self.wrapped(output)
        self.assertEqual(second.returncode, 0, second.stderr)
        progress = [json.loads(line) for line in second.stdout.splitlines()]
        prefix_ticks = [row['replay_tick'] for row in progress if row['status'] == 'active_prefix_checkpoint_verified']
        self.assertEqual(prefix_ticks, [4, 6])
        self.assertTrue((self.proof / 'segments/final.json').exists())
        with patch.object(module, 'bound_inputs', return_value=(self.plan, self.case, {'test': 'fixed-binding'})):
            proof = module.check_proof('unused', self.case['name'], self.source, self.source_sha, 'unused', self.proof)
        self.assertEqual((proof['final_tick'], proof['segments']), (6, 3))
        direct_dir = self.root / 'direct'
        direct = subprocess.run(self.command(direct_dir, self.source), cwd=self.root, env=ENV,
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(direct.returncode, 0, direct.stderr)
        self.assertEqual((output / 'trace/trace.json').read_bytes(), (direct_dir / 'trace/trace.json').read_bytes())
        summary = json.loads((output / 'summary.json').read_text())
        self.assertEqual(summary['replay']['verified_from_tick'], 0)
        self.assertEqual(summary['replay']['checked_ticks'], 8)

    def test_corrupted_segment_or_changed_checkpoint_is_rejected(self):
        output = self.root / 'resumed'
        self.assertEqual(self.wrapped(output, stop_at=2).returncode, 91)
        segment = self.proof / 'segments/segment-0000000002.json'; original = segment.read_bytes()
        item = json.loads(original); item['previous_sha256'] = 'wrong'
        segment.write_text(json.dumps(item), encoding='utf-8')
        self.assertNotEqual(self.wrapped(output).returncode, 0)
        self.assertFalse(output.exists())
        segment.write_bytes(original)
        self.source.write_bytes(self.source.read_bytes() + b' ')
        self.assertNotEqual(self.wrapped(output).returncode, 0)
        self.assertFalse(output.exists())

    def test_corrupted_active_frame_cannot_publish_final_proof(self):
        checkpoint = json.loads(self.source.read_text())
        checkpoint['runner']['frames'][0]['match_sha256'] = '0' * 64
        self.source.write_text(json.dumps(checkpoint), encoding='utf-8')
        changed_sha = module.helper.digest(self.source)
        result = self.wrapped(self.root / 'bad', expected_sha=changed_sha)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.proof / 'segments/final.json').exists())
        self.assertFalse((self.root / 'bad').exists())

    def test_exit_at_last_boundary_still_requires_final_validation(self):
        output = self.root / 'resumed'
        self.assertEqual(self.wrapped(output, stop_at=6).returncode, 91)
        self.assertFalse((self.proof / 'segments/final.json').exists())
        result = self.wrapped(output)
        self.assertEqual(result.returncode, 0, result.stderr)
        final = json.loads((self.proof / 'segments/final.json').read_text())
        self.assertEqual((final['start_tick'], final['end_tick'], final['checked_ticks']), (6, 6, 0))
        self.assertEqual(final['suffix_replay']['verified_from_tick'], 6)


if __name__ == '__main__': unittest.main(verbosity=2)
