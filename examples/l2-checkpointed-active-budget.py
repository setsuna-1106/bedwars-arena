"""Charge an active-prefix checkpointed case to an existing matrix budget."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


budget = load('active_prefix_budget_base', HERE.with_name('l2-matrix-budget.py'))
active = load('active_prefix_driver', HERE.with_name('l2-checkpointed-active-resume.py'))


def prepare(ledger_path, case, source, source_sha, selection, proof_root, output):
    ledger_path, source = Path(ledger_path).resolve(), Path(source).resolve()
    selection, proof_root, output = Path(selection).resolve(), Path(proof_root).resolve(), Path(output).resolve()
    ledger = budget.read_ledger(ledger_path)
    plan_dir = budget.validated_budget_plan(ledger)
    plan, selected_case, binding = active.bound_inputs(plan_dir, case, source, source_sha, selection)
    if (ledger.get('in_flight') is not None or ledger['consumed_seconds'] >= ledger['budget_seconds'] or
            selected_case['name'] != case or binding['plan_sha256'] != ledger['plan_sha256']):
        raise ValueError('Budget or selected case is not ready for a new supervised attempt')
    active.helper.audit.matrix.case_command(plan_dir, case, output, source)
    command = [sys.executable, '-u', str(HERE.with_name('l2-checkpointed-active-resume.py')), 'run',
               str(plan_dir), case, str(source), source_sha, str(selection), str(proof_root), '--output', str(output)]
    operation = {'kind': 'case_active_checkpointed', 'case': case, 'output': str(output),
                 'source': str(source), 'source_sha256': source_sha, 'proof': str(proof_root)}
    return command, operation


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('check', 'run'))
    parser.add_argument('ledger', type=Path); parser.add_argument('case'); parser.add_argument('source', type=Path)
    parser.add_argument('source_sha256'); parser.add_argument('selection', type=Path); parser.add_argument('proof_root', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    command, operation = prepare(args.ledger, args.case, args.source, args.source_sha256,
                                 args.selection, args.proof_root, args.output)
    if args.action == 'check':
        print(json.dumps({'command': command, 'operation': operation, 'started_games': 0}, ensure_ascii=False)); return 0
    return budget.supervise(args.ledger, command, operation)


if __name__ == '__main__': raise SystemExit(main())
