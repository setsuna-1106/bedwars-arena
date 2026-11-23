"""Charge a resumed case with an imported active prefix to the matrix budget."""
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


base = load('import_active_checkpoint_budget', HERE.with_name('l2-checkpointed-active-budget.py'))
budget, active = base.budget, base.active


def prepare(ledger_path, case, source, source_sha, selection, old_source, old_sha, old_root, proof_root, output):
    _, operation = base.prepare(ledger_path, case, source, source_sha, selection, proof_root, output)
    ledger = budget.read_ledger(ledger_path); plan_dir = budget.validated_budget_plan(ledger)
    old_source, old_root = Path(old_source).resolve(), Path(old_root).resolve()
    source, selection = Path(source).resolve(), Path(selection).resolve()
    proof_root, output = Path(proof_root).resolve(), Path(output).resolve()
    active.bound_inputs(plan_dir, case, old_source, old_sha, selection)
    if (source == old_source or proof_root == old_root or not (old_root / 'prefix.json').is_file() or
            not (old_root / 'segments/final.json').is_file()):
        raise ValueError('A distinct, complete prior active-prefix proof is required')
    command = [sys.executable, '-u', str(HERE.with_name('l2-import-active-checkpoint.py')), 'run',
               str(plan_dir), case, str(source), source_sha, str(selection), str(old_source), old_sha,
               str(old_root), str(proof_root), '--output', str(output)]
    operation = {**operation, 'kind': 'case_active_imported_checkpoint', 'old_source': str(old_source),
                 'old_sha256': old_sha, 'old_proof': str(old_root)}
    return command, operation


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('check', 'run'))
    parser.add_argument('ledger', type=Path); parser.add_argument('case'); parser.add_argument('source', type=Path)
    parser.add_argument('source_sha256'); parser.add_argument('selection', type=Path)
    parser.add_argument('old_source', type=Path); parser.add_argument('old_sha256'); parser.add_argument('old_root', type=Path)
    parser.add_argument('proof_root', type=Path); parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    command, operation = prepare(args.ledger, args.case, args.source, args.source_sha256, args.selection,
                                 args.old_source, args.old_sha256, args.old_root, args.proof_root, args.output)
    if args.action == 'check':
        print(json.dumps({'command': command, 'operation': operation, 'started_games': 0}, ensure_ascii=False)); return 0
    return budget.supervise(args.ledger, command, operation)


if __name__ == '__main__': raise SystemExit(main())
