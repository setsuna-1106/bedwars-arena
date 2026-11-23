"""Charge one checkpointed L2 record recovery to an existing matrix budget."""
import argparse
import importlib.util
from pathlib import Path
import sys


_HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location('l2_checkpointed_budget_base', _HERE / 'l2-matrix-budget.py')
budget = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(budget)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ledger', type=Path)
    parser.add_argument('case_name')
    parser.add_argument('record', type=Path)
    parser.add_argument('--proof-directory', type=Path, required=True)
    parser.add_argument('--plan', type=Path)
    args = parser.parse_args(argv)
    try:
        ledger = budget.read_ledger(args.ledger)
        plan = budget.validated_budget_plan(ledger, args.plan)
        if args.case_name not in {row['name'] for row in budget.matrix.validated_plan(plan)['cases']}:
            raise ValueError('Unknown matrix case')
        record = args.record.resolve()
        proof = args.proof_directory.resolve()
        command = [sys.executable, '-u', str(_HERE / 'l2-checkpointed-recovery.py'), 'recover',
                   str(plan), args.case_name, str(record), '--proof-directory', str(proof)]
        operation = {'kind': 'recover_checkpointed', 'case': args.case_name,
                     'record': str(record), 'proof': str(proof)}
        return budget.supervise(args.ledger, command, operation)
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Checkpointed matrix budget failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
