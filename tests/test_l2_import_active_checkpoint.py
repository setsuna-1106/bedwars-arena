"""Check safe reuse of a verified prefix in a later active checkpoint."""
from contextlib import redirect_stdout
from copy import deepcopy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import tests.test_l2_checkpointed_active_resume as fixture_module


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('import_active_checkpoint', ROOT / 'examples/l2-import-active-checkpoint.py')
module = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(module)


class ImportActiveCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.ActiveCheckpointResumeTests('runTest'); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        old = f.wrapped(f.root / 'old-record')
        self.assertEqual(old.returncode, 0, old.stderr)
        later = f.root / 'later'
        result = subprocess.run(f.command(later, f.source) + ['--stop-after', '7'], cwd=f.root,
                                env=fixture_module.ENV, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.source = later / 'checkpoint.json'; self.sha = module.helper.digest(self.source)
        self.proof = f.root / 'new-proof'; self.output = f.root / 'new-record'
        self.fixed = (f.plan, f.case, {'test': 'fixed-binding'})
        self.binding = {'plan': f.plan, 'case': f.case, 'binding': {'test': 'fixed-binding'}}

    def run_import(self, *, on_segment=None):
        f = self.fixture
        with patch.object(module.active, 'bound_inputs', return_value=self.fixed), redirect_stdout(io.StringIO()):
            return module.run_driver(f.command(self.output, self.source), self.source, self.sha, self.proof,
                                     self.binding, 'unused-plan', f.case['name'], 'unused-selection',
                                     f.source, f.source_sha, f.proof, on_segment=on_segment)

    def check(self):
        f = self.fixture
        with patch.object(module.active, 'bound_inputs', return_value=self.fixed):
            return module.check('unused-plan', f.case['name'], self.source, self.sha, 'unused-selection',
                                f.source, f.source_sha, f.proof, self.proof)

    def test_matching_prefix_resumes_at_boundary_and_final_replay_is_complete(self):
        f = self.fixture
        with patch.object(module.active.l2_verify, '_verify_trace', wraps=module.active.l2_verify._verify_trace) as replay:
            self.run_import()
        active_calls = [call for call in replay.call_args_list if call.kwargs.get('allow_active') is True]
        self.assertEqual([call.kwargs.get('from_tick') for call in active_calls], [6])
        self.assertEqual((self.check()['final_tick'], self.check()['segments']), (6, 3))
        with patch.object(module.active, 'bound_inputs', return_value=self.fixed):
            proof = module.active.check_proof('unused', f.case['name'], self.source, self.sha, 'unused', self.proof)
        self.assertEqual((proof['final_tick'], proof['segments']), (7, 3))
        direct = f.root / 'direct'
        result = subprocess.run(f.command(direct, self.source), cwd=f.root, env=fixture_module.ENV,
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.output / 'trace/trace.json').read_bytes(), (direct / 'trace/trace.json').read_bytes())
        replay_summary = json.loads((self.output / 'summary.json').read_text())['replay']
        self.assertEqual((replay_summary['verified_from_tick'], replay_summary['checked_ticks']), (0, 8))

    def test_interrupted_import_resumes_and_corrupt_segment_is_rejected(self):
        def interrupt(tick):
            if tick == 2: raise InterruptedError('simulated interruption')
        with self.assertRaises(InterruptedError): self.run_import(on_segment=interrupt)
        self.assertFalse(self.output.exists())
        self.assertFalse((self.proof / 'imported-prefix-attestation.json').exists())
        self.run_import(); self.check()
        path = self.proof / 'segments/segment-0000000002.json'
        item = json.loads(path.read_text()); item['boundary_sha256'] = '0' * 64
        path.write_text(json.dumps(item))
        with self.assertRaisesRegex(ValueError, 'Imported active segment changed'): self.check()

    def test_changed_old_history_is_not_rebound(self):
        self.run_import()
        f = self.fixture; trace = json.loads((self.proof / 'prefix.json').read_text())
        checkpoint = json.loads(self.source.read_text())
        trace['frames'][0]['match_sha256'] = '0' * 64
        checkpoint['runner']['frames'][0]['match_sha256'] = '0' * 64
        changed = f.root / 'changed-checkpoint.json'; changed.write_text(json.dumps(checkpoint))
        with patch.object(module.active, 'bound_inputs', return_value=self.fixed):
            with self.assertRaisesRegex(ValueError, 'does not exactly match'):
                module.bind(trace, 'unused', f.case['name'], changed, module.helper.digest(changed), 'unused',
                            f.source, f.source_sha, f.proof, f.root / 'bad-proof', create=True)
        self.assertFalse((f.root / 'bad-proof').exists())

    def test_changed_prior_proof_or_attestation_is_rejected(self):
        self.run_import()
        path = self.fixture.proof / 'segments/segment-0000000002.json'
        original = path.read_bytes(); item = json.loads(original); item['previous_sha256'] = 'wrong'
        path.write_text(json.dumps(item))
        with self.assertRaises(ValueError): self.check()
        path.write_bytes(original)
        manifest = self.proof / 'imported-prefix-attestation.json'
        item = json.loads(manifest.read_text()); item['old_chain_sha256'] = 'wrong'
        manifest.write_text(json.dumps(item))
        with self.assertRaisesRegex(ValueError, 'attestation changed'): self.check()


if __name__ == '__main__': unittest.main(verbosity=2)
