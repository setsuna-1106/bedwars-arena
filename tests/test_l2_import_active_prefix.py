"""Verify that only an identical independently checked prefix can be reused."""
from contextlib import redirect_stdout
from copy import deepcopy
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import tests.test_l2_checkpointed_active_resume as fixture_module


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('import_active', ROOT / 'examples/l2-import-active-prefix.py')
module = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(module)


class ImportActivePrefixTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.ActiveCheckpointResumeTests('runTest'); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.record = self.fixture.root / 'record'
        result = self.fixture.wrapped(self.record)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.replay = self.fixture.root / 'terminal-proof' / 'segments'
        self.bound = (self.fixture.plan, self.fixture.case, {'test': 'fixed-binding'})

    def bind(self, *, create=False, on_segment=None, replay=None):
        f = self.fixture
        with patch.object(module.active, 'bound_inputs', return_value=self.bound):
            return module.bind('unused-plan', f.case['name'], self.record, f.source, f.source_sha,
                               'unused-selection', f.proof, replay or self.replay,
                               create=create, on_segment=on_segment)

    def test_imported_prefix_then_suffix_replays_full_case(self):
        result = self.bind(create=True)
        self.assertEqual((result['final_tick'], result['segments']), (6, 3))
        with patch.object(module.helper, 'verify_trace', wraps=module.helper.verify_trace) as replay, \
             redirect_stdout(io.StringIO()):
            audited = module.helper.recover(self.fixture.plan, self.fixture.case, self.record, self.replay)
        self.assertEqual(replay.call_args.kwargs['from_tick'], 6)
        self.assertEqual(audited['verification'], 'recovered-replay-and-hash')
        self.assertEqual(module.helper.verify_published(self.fixture.plan, self.fixture.case, self.record)['final_tick'], 8)
        self.assertEqual(self.bind()['active_chain_sha256'], result['active_chain_sha256'])

    def test_different_recorded_prefix_cannot_be_imported(self):
        path = self.record / 'trace/trace.json'; trace = json.loads(path.read_text())
        trace['rounds'][0]['observation_sha256']['red_1'] = '0' * 64
        path.write_text(json.dumps(trace), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'does not exactly match'):
            self.bind(create=True)
        self.assertFalse(list(self.replay.glob('segment-*.json')))

    def test_interrupted_import_resumes_and_changed_segment_is_rejected(self):
        def interrupt(tick):
            if tick == 2: raise InterruptedError('simulated process exit')
        with self.assertRaises(InterruptedError): self.bind(create=True, on_segment=interrupt)
        self.assertTrue((self.replay / 'segment-0000000002.json').exists())
        self.assertFalse((self.replay.parent / 'imported-prefix-attestation.json').exists())
        self.bind(create=True)
        segment = self.replay / 'segment-0000000002.json'; item = json.loads(segment.read_text())
        item['boundary_sha256'] = '0' * 64; segment.write_text(json.dumps(item))
        with self.assertRaisesRegex(ValueError, 'segment changed'): self.bind()


if __name__ == '__main__': unittest.main(verbosity=2)
