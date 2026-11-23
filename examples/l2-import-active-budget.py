"""Charge imported-prefix terminal replay to an existing matrix budget."""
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


budget = load('import_prefix_budget_base', HERE.with_name('l2-matrix-budget.py'))
importer = load('import_prefix_runner', HERE.with_name('l2-import-active-prefix.py'))


def prepare(ledger_path, case, record, source, source_sha, selection, active_root, replay_root):
    ledger_path, record, source = Path(ledger_path).resolve(), Path(record).resolve(), Path(source).resolve()
    selection, active_root, replay_root = Path(selection).resolve(), Path(active_root).resolve(), Path(replay_root).resolve()
    ledger = budget.read_ledger(ledger_path); plan = budget.validated_budget_plan(ledger)
    _, selected_case, binding = importer.active.bound_inputs(plan, case, source, source_sha, selection)
    if (ledger.get('in_flight') is not None or ledger['consumed_seconds'] >= ledger['budget_seconds'] or
            selected_case['name'] != case or binding['plan_sha256'] != ledger['plan_sha256'] or
            not (record / 'trace/trace.json').is_file() or (record / 'summary.json').exists() or
            (record / 'recovered-summary.json').exists()):
        raise ValueError('Budget or exported case is not ready for supervised recovery')
    command = [sys.executable, '-u', str(HERE.with_name('l2-import-active-prefix.py')), 'recover',
               str(plan), case, str(record), str(source), source_sha, str(selection), str(active_root), str(replay_root)]
    operation = {'kind': 'recover_imported_active_prefix', 'case': case, 'record': str(record),
                 'source': str(source), 'source_sha256': source_sha,
                 'active_proof': str(active_root), 'proof': str(replay_root)}
    return command, operation


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('check', 'run'))
    parser.add_argument('ledger', type=Path); parser.add_argument('case'); parser.add_argument('record', type=Path)
    parser.add_argument('source', type=Path); parser.add_argument('source_sha256'); parser.add_argument('selection', type=Path)
    parser.add_argument('active_root', type=Path); parser.add_argument('replay_root', type=Path)
    args = parser.parse_args(argv)
    command, operation = prepare(args.ledger, args.case, args.record, args.source, args.source_sha256,
                                 args.selection, args.active_root, args.replay_root)
    if args.action == 'check':
        print(json.dumps({'command': command, 'operation': operation, 'started_games': 0}, ensure_ascii=False)); return 0
    return budget.supervise(args.ledger, command, operation)


if __name__ == '__main__': raise SystemExit(main())
