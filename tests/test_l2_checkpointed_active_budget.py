"""Validate active-prefix case dispatch against a real temporary matrix ledger."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('active_budget', ROOT / 'examples/l2-checkpointed-active-budget.py')
module = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(module)


class ActiveBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='l2-active-budget-'); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.plan = self.root / 'plan'
        module.active.helper.audit.matrix.prepare(self.plan, (53, 71))
        self.ledger = self.root / 'budget.json'; module.budget.create_ledger(self.ledger, self.plan, 3600)
        self.source = self.root / 'source.json'; self.source.write_bytes(b'checkpoint')
        self.source_sha = sha256(self.source.read_bytes()).hexdigest()
        self.selection = self.root / 'selection.json'
        self.selection.write_text(json.dumps({'user_selection': '300 小时，串行分 5 批（推荐）', 'concurrency': 1,
                                              'batches': [['s53-red-r2']], 'script_sha256': {},
                                              'plan_sha256': module.active.helper.digest(self.plan / 'matrix-plan.json')}))
        self.proof = self.root / 'proof'; self.output = self.root / 'output'

    def prepare(self):
        return module.prepare(self.ledger, 's53-red-r2', self.source, self.source_sha,
                              self.selection, self.proof, self.output)

    def test_dispatch_uses_existing_supervisor_and_binds_source_and_proof(self):
        command, operation = self.prepare()
        self.assertEqual(operation, {'kind': 'case_active_checkpointed', 'case': 's53-red-r2',
                                     'output': str(self.output), 'source': str(self.source),
                                     'source_sha256': self.source_sha, 'proof': str(self.proof)})
        self.assertEqual(Path(command[2]).name, 'l2-checkpointed-active-resume.py')
        with patch.object(module.budget, 'supervise', return_value=0) as supervise:
            result = module.main(['run', str(self.ledger), 's53-red-r2', str(self.source), self.source_sha,
                                  str(self.selection), str(self.proof), '--output', str(self.output)])
        self.assertEqual(result, 0); supervise.assert_called_once_with(self.ledger, command, operation)

    def test_inflight_changed_source_and_existing_output_are_refused(self):
        ledger = module.budget.read_ledger(self.ledger); ledger['in_flight'] = {'operation': {'kind': 'case'}}
        module.budget.write_json(self.ledger, ledger)
        with self.assertRaises(ValueError): self.prepare()
        ledger['in_flight'] = None; module.budget.write_json(self.ledger, ledger)
        self.source.write_bytes(b'changed')
        with self.assertRaises(ValueError): self.prepare()
        self.source.write_bytes(b'checkpoint'); self.output.mkdir()
        with self.assertRaises(FileExistsError): self.prepare()


if __name__ == '__main__': unittest.main(verbosity=2)
