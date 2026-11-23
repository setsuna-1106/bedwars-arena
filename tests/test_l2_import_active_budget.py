"""Validate supervised imported-prefix replay dispatch and its guards."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

import tests.test_l2_checkpointed_active_budget as fixture_module


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('import_active_budget', ROOT / 'examples/l2-import-active-budget.py')
module = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(module)


class ImportBudgetTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.ActiveBudgetTests('runTest'); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.record = self.fixture.root / 'record'; (self.record / 'trace').mkdir(parents=True)
        (self.record / 'trace/trace.json').write_text('{}')
        self.active_root = self.fixture.root / 'active-proof'; self.replay_root = self.fixture.root / 'replay-proof'

    def args(self):
        f = self.fixture
        return [str(f.ledger), 's53-red-r2', str(self.record), str(f.source), f.source_sha,
                str(f.selection), str(self.active_root), str(self.replay_root)]

    def test_dispatch_binds_both_proof_directories_under_existing_budget(self):
        command, operation = module.prepare(*self.args())
        self.assertEqual(operation['kind'], 'recover_imported_active_prefix')
        self.assertEqual(operation['record'], str(self.record))
        self.assertEqual(operation['active_proof'], str(self.active_root))
        self.assertEqual(operation['proof'], str(self.replay_root))
        self.assertEqual(Path(command[2]).name, 'l2-import-active-prefix.py')
        self.assertEqual(command[3], 'recover')
        with patch.object(module.budget, 'supervise', return_value=0) as supervise:
            self.assertEqual(module.main(['run', *self.args()]), 0)
        supervise.assert_called_once_with(self.fixture.ledger, command, operation)

    def test_missing_or_already_completed_record_is_not_restarted(self):
        (self.record / 'trace/trace.json').unlink()
        with self.assertRaises(ValueError): module.prepare(*self.args())
        (self.record / 'trace/trace.json').write_text('{}')
        (self.record / 'recovered-summary.json').write_text('{}')
        with self.assertRaises(ValueError): module.prepare(*self.args())


if __name__ == '__main__': unittest.main(verbosity=2)
