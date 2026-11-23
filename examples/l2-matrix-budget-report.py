"""Summarize a pinned L2 budget snapshot without settling or starting work."""
import argparse
from collections import defaultdict
from hashlib import sha256
import importlib.util
import json
import math
from pathlib import Path
import re

from bedwars_arena.core.l2_definitions import load_l2_definitions


_COVERAGE_PATH = Path(__file__).with_name('l2-matrix-coverage-report.py')
_SPEC = importlib.util.spec_from_file_location('l2_budget_coverage', _COVERAGE_PATH)
coverage = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(coverage)
_SHA256 = re.compile(r'^[0-9a-f]{64}$')


def _seconds(value, name, *, positive=False):
    if type(value) not in (int, float):
        raise ValueError(f'Invalid {name}')
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f'Invalid {name}') from None
    if not math.isfinite(number) or number < 0 or (positive and number == 0):
        raise ValueError(f'Invalid {name}')
    return number


def summarize_budget(plan, ledger, audit, definitions):
    """Describe a ledger and audit snapshot; never infer live process state."""
    checked = coverage.summarize_coverage(plan, audit, definitions)
    if (not isinstance(ledger, dict) or ledger.get('kind') != 'bedwars-l2-matrix-wall-budget' or
            type(ledger.get('schema_version')) is not int or ledger['schema_version'] != 1 or
            not isinstance(ledger.get('attempts'), list)):
        raise ValueError('Invalid root budget ledger')
    budget = _seconds(ledger.get('budget_seconds'), 'budget', positive=True)
    consumed = _seconds(ledger.get('consumed_seconds'), 'settled consumption')
    cases = [case['name'] for case in plan['cases']]
    audited = {row['case'] for row in audit['cases']}
    by_reason = defaultdict(lambda: {'attempts': 0, 'seconds': 0.0})
    by_kind = defaultdict(lambda: {'attempts': 0, 'seconds': 0.0})
    by_case = defaultdict(lambda: {'attempts': 0, 'seconds': 0.0, 'reasons': defaultdict(int)})
    durations = []
    for attempt in ledger['attempts']:
        if not isinstance(attempt, dict) or not isinstance(attempt.get('operation'), dict):
            raise ValueError('Invalid settled attempt')
        case, kind, reason = (attempt['operation'].get('case'), attempt['operation'].get('kind'),
                              attempt.get('reason'))
        if case not in cases or not isinstance(kind, str) or not kind or not isinstance(reason, str) or not reason:
            raise ValueError('Unknown case or invalid attempt classification')
        elapsed = _seconds(attempt.get('elapsed_seconds'), 'attempt duration')
        durations.append(elapsed)
        for group, key in ((by_reason, reason), (by_kind, kind)):
            group[key]['attempts'] += 1
            group[key]['seconds'] += elapsed
        by_case[case]['attempts'] += 1
        by_case[case]['seconds'] += elapsed
        by_case[case]['reasons'][reason] += 1
    total_attempts = math.fsum(durations)
    tolerance = max(1e-6, consumed * 1e-12)
    if total_attempts > consumed + tolerance:
        raise ValueError('Settled attempts exceed the ledger total')

    active = ledger.get('in_flight')
    reservations = None
    active_kind = None
    if active is None:
        reservations = []
    elif not isinstance(active, dict):
        raise ValueError('Invalid in-flight record')
    elif active.get('kind') == 'parallel_reservations_v1':
        active_kind = active['kind']
        if not isinstance(active.get('reservations'), list):
            raise ValueError('Invalid parallel reservations')
        reservations = []
        for entry in active['reservations']:
            if not isinstance(entry, dict) or entry.get('case') not in cases:
                raise ValueError('Invalid reserved case')
            reservations.append({'case': entry['case'],
                                 'reserved_seconds': _seconds(entry.get('reserved_seconds'),
                                                              'reservation', positive=True)})
        if len({entry['case'] for entry in reservations}) != len(reservations):
            raise ValueError('Duplicate case reservation')
    else:
        # Older single-worker ledgers do not publish a reservation amount.
        active_kind = 'single_or_other_in_flight'

    remaining = max(0.0, budget - consumed)
    reserved = None if reservations is None else math.fsum(row['reserved_seconds'] for row in reservations)
    unreserved = None if reserved is None else max(0.0, remaining - reserved)
    shortfall = None if reserved is None else max(0.0, reserved - remaining)
    reserved_names = set() if reservations is None else {row['case'] for row in reservations}
    case_rows = []
    for name in cases:
        row = by_case[name]
        case_rows.append({'case': name, 'audited_in_snapshot': name in audited,
                          'settled_attempts': row['attempts'], 'settled_seconds': row['seconds'],
                          'reasons': dict(sorted(row['reasons'].items())),
                          'has_parallel_reservation': name in reserved_names})
    return {'kind': 'bedwars-l2-matrix-budget-report', 'schema_version': 1,
            'budget_seconds': budget, 'settled_seconds': consumed,
            'settled_attempts': len(durations), 'settled_attempt_seconds': total_attempts,
            'settled_unattributed_seconds': max(0.0, consumed - total_attempts),
            'remaining_before_in_flight_seconds': remaining,
            'budget_overrun_seconds': max(0.0, consumed - budget),
            'in_flight_kind': active_kind, 'parallel_reservations': reservations,
            'reserved_seconds': reserved, 'unreserved_seconds': unreserved,
            'reservation_shortfall_seconds': shortfall,
            'audited_cases_in_snapshot': checked['audited_cases'],
            'expected_cases': checked['expected_cases'], 'audit_complete': checked['complete'],
            'by_reason': dict(sorted(by_reason.items())), 'by_operation': dict(sorted(by_kind.items())),
            'cases': case_rows,
            'limitations': [
                'This is a pinned ledger and audit snapshot, not evidence that any process is currently alive.',
                'Settled time excludes work still in flight, separate audits and idle time.',
                'The amount reserved is not the same as actual in-flight elapsed time.',
                'An interrupted attempt may contain useful work and conservative shutdown bounds; it is not all waste.',
                'The first timing case may be outside this ledger; a missing attempt is not a zero-cost game.',
                'The report does not estimate future cost, release reservations, settle charges or start cases.'
            ]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path, help='directory containing the frozen matrix plan')
    parser.add_argument('ledger', type=Path, help='root budget snapshot, not a lane ledger')
    parser.add_argument('audit', type=Path, help='cumulative audit snapshot')
    parser.add_argument('--ledger-sha256', required=True)
    parser.add_argument('--audit-sha256', required=True)
    parser.add_argument('--output', type=Path, help='new report JSON file; default stdout')
    args = parser.parse_args(argv)
    try:
        if not _SHA256.fullmatch(args.ledger_sha256) or not _SHA256.fullmatch(args.audit_sha256):
            raise ValueError('Expected hashes must be lowercase SHA-256 values')
        root = args.plan.resolve()
        sources = [root / 'matrix-plan.json', root / 'trial-driver.py', root / 'limits.json',
                   args.ledger, args.audit]
        before = [path.read_bytes() for path in sources]
        if (sha256(before[3]).hexdigest() != args.ledger_sha256 or
                sha256(before[4]).hexdigest() != args.audit_sha256):
            raise ValueError('Ledger or audit does not match the specified snapshot hash')
        plan = coverage.matrix.validated_plan(root)
        ledger, audit = json.loads(before[3]), json.loads(before[4])
        if (json.loads(before[0]) != plan or ledger.get('plan_sha256') != sha256(before[0]).hexdigest()):
            raise ValueError('Ledger or loaded plan does not match the frozen plan')
        result = summarize_budget(plan, ledger, audit, load_l2_definitions())
        if any(path.read_bytes() != data for path, data in zip(sources, before)):
            raise ValueError('Plan, ledger or audit changed during analysis')
        result['source'] = {'plan_sha256': sha256(before[0]).hexdigest(),
                            'ledger_sha256': args.ledger_sha256, 'audit_sha256': args.audit_sha256}
        encoded = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        if args.output is None:
            print(encoded, end='')
        else:
            with args.output.open('x', encoding='utf-8') as output:
                output.write(encoded)
        return 0
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Matrix budget report failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
