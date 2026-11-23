"""Check imported-prefix case dispatch and budget guards."""
from hashlib import sha256
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

import tests.test_l2_checkpointed_active_budget as fixture_module


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('import_checkpoint_budget', ROOT / 'examples/l2-import-active-checkpoint-budget.py')
module = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(module)


class ImportActiveCheckpointBudgetTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.ActiveBudgetTests('runTest'); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        self.old = f.root / 'old.json'; self.old.write_bytes(b'old-checkpoint')
        self.old_sha = sha256(self.old.read_bytes()).hexdigest()
        self.old_proof = f.root / 'old-proof'; (self.old_proof / 'segments').mkdir(parents=True)
        (self.old_proof / 'prefix.json').write_text('{}')
        (self.old_proof / 'segments/final.json').write_text('{}')

    def args(self):
        f = self.fixture
        return [str(f.ledger), 's53-red-r2', str(f.source), f.source_sha, str(f.selection),
                str(self.old), self.old_sha, str(self.old_proof), str(f.proof), '--output', str(f.output)]

    def test_dispatch_binds_both_checkpoints_and_existing_budget(self):
        f = self.fixture
        command, operation = module.prepare(f.ledger, 's53-red-r2', f.source, f.source_sha, f.selection,
                                            self.old, self.old_sha, self.old_proof, f.proof, f.output)
        self.assertEqual(operation['kind'], 'case_active_imported_checkpoint')
        self.assertEqual((operation['old_source'], operation['old_sha256'], operation['old_proof']),
                         (str(self.old), self.old_sha, str(self.old_proof)))
        self.assertEqual(Path(command[2]).name, 'l2-import-active-checkpoint.py')
        with patch.object(module.budget, 'supervise', return_value=0) as supervise:
            self.assertEqual(module.main(['run', *self.args()]), 0)
        supervise.assert_called_once_with(f.ledger, command, operation)

    def test_missing_old_proof_or_changed_old_source_is_rejected(self):
        f = self.fixture
        (self.old_proof / 'segments/final.json').unlink()
        with self.assertRaises(ValueError): module.main(['check', *self.args()])
        (self.old_proof / 'segments/final.json').write_text('{}')
        self.old.write_bytes(b'changed')
        with self.assertRaises(ValueError): module.main(['check', *self.args()])


if __name__ == '__main__': unittest.main(verbosity=2)
