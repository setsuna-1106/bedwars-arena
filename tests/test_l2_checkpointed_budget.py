"""Ensure checkpointed recovery uses the existing budget supervisor."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('checkpointed_budget', ROOT / 'examples/l2-checkpointed-budget.py')
wrapper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wrapper)


class CheckpointedBudgetTests(unittest.TestCase):
    def test_routes_single_recovery_to_existing_supervisor(self):
        ledger, record, proof = Path('/tmp/example-ledger'), Path('/tmp/example-record'), Path('/tmp/example-proof')
        with patch.object(wrapper.budget, 'read_ledger', return_value={'plan_path': '/plan'}), \
             patch.object(wrapper.budget, 'validated_budget_plan', return_value=Path('/plan')), \
             patch.object(wrapper.budget.matrix, 'validated_plan', return_value={'cases': [{'name': 's53-green-r2'}]}), \
             patch.object(wrapper.budget, 'supervise', return_value=0) as supervise:
            self.assertEqual(wrapper.main([str(ledger), 's53-green-r2', str(record), '--proof-directory', str(proof)]), 0)
        path, command, operation = supervise.call_args.args
        self.assertEqual(path, ledger)
        self.assertIn('l2-checkpointed-recovery.py', command[2])
        self.assertEqual(command[3:6], ['recover', '/plan', 's53-green-r2'])
        self.assertEqual(operation, {'kind': 'recover_checkpointed', 'case': 's53-green-r2',
                                     'record': str(record), 'proof': str(proof)})

    def test_unknown_case_never_starts_supervisor(self):
        with patch.object(wrapper.budget, 'read_ledger', return_value={'plan_path': '/plan'}), \
             patch.object(wrapper.budget, 'validated_budget_plan', return_value=Path('/plan')), \
             patch.object(wrapper.budget.matrix, 'validated_plan', return_value={'cases': []}), \
             patch.object(wrapper.budget, 'supervise') as supervise, self.assertRaises(SystemExit) as error:
            wrapper.main(['/tmp/ledger', 'unknown', '/tmp/record', '--proof-directory', '/tmp/proof'])
        self.assertEqual(error.exception.code, 2)
        supervise.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
