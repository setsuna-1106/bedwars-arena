"""Summarize an already audited L2 matrix without treating repeated inputs as independent."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re

from bedwars_arena.core.l2_definitions import load_l2_definitions


_AUDIT_PATH = Path(__file__).with_name('l2-standard-matrix-report.py')
_SPEC = importlib.util.spec_from_file_location('l2_matrix_coverage_audit', _AUDIT_PATH)
audit_report = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(audit_report)
matrix = audit_report.matrix
_SHA256 = re.compile(r'^[0-9a-f]{64}$')


def _roles_hash(roles):
    encoded = json.dumps(roles, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return sha256(encoded).hexdigest()


def _axis(plan_cases, by_name, key, values):
    result = []
    for value in values:
        cases = [case['name'] for case in plan_cases if case[key] == value]
        completed = [name for name in cases if name in by_name]
        result.append({'value': value, 'expected_cases': len(cases), 'audited_cases': len(completed),
                       'outcomes': dict(Counter(by_name[name]['outcome'] for name in completed)),
                       'missing_cases': [name for name in cases if name not in by_name]})
    return result


def summarize_coverage(plan, audit, definitions):
    """Aggregate the supplied audit snapshot; do not run or re-audit games."""
    cases = plan['cases']
    if not isinstance(cases, list) or len(cases) != 24:
        raise ValueError('The L2 matrix must contain exactly 24 planned cases')
    expected_hashes = {name: plan['definition_ref'][name]['sha256'] for name in ('profile', 'map', 'scenario')}
    if definitions.hashes != expected_hashes:
        raise ValueError('Current definitions do not match the frozen plan')
    teams = [entry['team_id'] for entry in definitions.map.data['teams']]
    if len(teams) != 4 or len(set(teams)) != 4 or definitions.profile.data['game']['player_order'] != 'scenario_order':
        raise ValueError('Unexpected L2 teams or player-order rule')
    seeds = plan['seeds']
    if not isinstance(seeds, list) or len(seeds) != 2 or len(set(seeds)) != 2:
        raise ValueError('The L2 matrix must use two distinct seeds')
    planned = {(case['seed'], case['focus_team'], case['seat_rotation']) for case in cases}
    required = {(seed, team, rotation) for seed in seeds for team in teams for rotation in range(3)}
    names = [case['name'] for case in cases]
    if planned != required or len(set(names)) != 24:
        raise ValueError('The planned seed, base and seat coverage is inconsistent')
    if not isinstance(audit, dict) or not isinstance(audit.get('cases'), list):
        raise ValueError('Expected an L2 matrix audit snapshot')
    rows = audit['cases']
    if audit_report.summarize(plan, rows) != audit:
        raise ValueError('Audit totals or input-sequence groups do not match its cases')
    plan_by_name = {case['name']: case for case in cases}
    by_name = {row['case']: row for row in rows}
    for name, row in by_name.items():
        case = plan_by_name[name]
        if any(row[key] != case[key] for key in ('seed', 'focus_team', 'seat_rotation')):
            raise ValueError(f'Audited case configuration differs from the plan: {name}')
        if row['input_sequence_comparable'] and not _SHA256.fullmatch(row['input_sequence_sha256']):
            raise ValueError(f'Invalid input sequence hash: {name}')
        result = row['game'].get('result')
        if isinstance(result, dict):
            winner = result.get('winner_team_id')
            if ((result.get('kind') == 'win' and winner not in teams) or
                    (result.get('kind') == 'draw' and winner is not None) or
                    result.get('kind') not in ('win', 'draw')):
                raise ValueError(f'Invalid team result: {name}')

    assignments = {}
    for case in cases:
        key = _roles_hash(case['roles_by_team'])
        if key not in assignments:
            assignments[key] = {'roles_sha256': key, 'roles_by_team': case['roles_by_team'],
                                'planned_cases': [], 'audited_cases': []}
        elif assignments[key]['roles_by_team'] != case['roles_by_team']:
            raise ValueError('Different assignments share the same role hash')
        group = assignments[key]
        group['planned_cases'].append(case['name'])
        if case['name'] in by_name:
            group['audited_cases'].append(case['name'])

    order = {name: index for index, name in enumerate(names)}
    groups = defaultdict(list)
    for row in rows:
        if row['input_sequence_comparable']:
            groups[row['input_sequence_sha256']].append(row['case'])
    input_groups = []
    for key, member_names in groups.items():
        member_names.sort(key=order.__getitem__)
        input_groups.append({'input_sequence_sha256': key, 'cases': member_names,
                             'seeds': sorted({by_name[name]['seed'] for name in member_names}),
                             'outcomes': [{'case': name, 'outcome': by_name[name]['outcome'],
                                           'winner': (by_name[name]['game'].get('result') or {}).get('winner_team_id')}
                                          for name in member_names]})
    input_groups.sort(key=lambda group: order[group['cases'][0]])
    winners = []
    for team in teams:
        wins = [name for name in names if name in by_name and
                (by_name[name]['game'].get('result') or {}).get('winner_team_id') == team]
        wins_by_elimination = [name for name in wins if by_name[name]['outcome'] == 'elimination']
        winners.append({'team_id': team, 'wins': len(wins), 'win_cases': wins,
                        'elimination_wins': len(wins_by_elimination),
                        'win_input_groups': len({by_name[name]['input_sequence_sha256'] for name in wins
                                                 if by_name[name]['input_sequence_comparable']})})
    directions = {entry['team_id']: entry['direction'] for entry in definitions.map.data['teams']}
    roster = [{'player_id': row['player_id'], 'team_id': row['team_id'], 'seat': row['seat']}
              for row in definitions.scenario.data['players']]
    return {'kind': 'bedwars-l2-matrix-coverage-report', 'schema_version': 1,
            'expected_cases': len(cases), 'audited_cases': len(rows), 'complete': audit['complete'],
            'matrix_target_met': audit['matrix_target_met'],
            'attributed_bed_destructions': audit['attributed_bed_destructions'],
            'elimination_wins': audit['elimination_wins'],
            'by_seed': _axis(cases, by_name, 'seed', seeds),
            'by_focus_team': _axis(cases, by_name, 'focus_team', teams),
            'by_seat_rotation': _axis(cases, by_name, 'seat_rotation', [0, 1, 2]),
            'team_directions': directions, 'scenario_player_order': roster,
            'player_order_varied_in_plan': False,
            'role_assignment_groups': list(assignments.values()),
            'input_sequence_groups': input_groups,
            'uncomparable_input_cases': [name for name in names if name in by_name and
                                         not by_name[name]['input_sequence_comparable']],
            'winners_by_team': winners, 'outcomes': audit['outcomes'],
            'limitations': [
                'This summarizes a supplied audit snapshot; it does not replay or independently audit records.',
                'The matrix is incomplete unless complete is true; unaudited cases are not results.',
                'Equal input sequences or role assignments do not prove equal worlds or independent trials.',
                'Focus labels with rotation zero do not change role assignments.',
                'Scenario player order is fixed in the plan; order effects cannot be isolated from base and other effects.',
                'Win counts describe these cases only and do not establish fairness, causation or policy strength.'
            ]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path, help='directory containing the frozen matrix plan')
    parser.add_argument('audit', type=Path, help='completed-case audit JSON snapshot')
    parser.add_argument('--audit-sha256', required=True, help='expected SHA-256 of that audit snapshot')
    parser.add_argument('--output', type=Path, help='new report JSON file; default stdout')
    args = parser.parse_args(argv)
    try:
        if not _SHA256.fullmatch(args.audit_sha256):
            raise ValueError('Expected audit hash must be a lowercase SHA-256')
        root = args.plan.resolve()
        sources = [root / 'matrix-plan.json', root / 'trial-driver.py', root / 'limits.json', args.audit]
        before = [path.read_bytes() for path in sources]
        if sha256(before[-1]).hexdigest() != args.audit_sha256:
            raise ValueError('Audit hash does not match the expected snapshot')
        plan = matrix.validated_plan(root)
        if json.loads(before[0]) != plan:
            raise ValueError('Matrix plan changed while it was read')
        audit = json.loads(before[-1])
        result = summarize_coverage(plan, audit, load_l2_definitions())
        if any(path.read_bytes() != data for path, data in zip(sources, before)):
            raise ValueError('Plan, driver, limits or audit changed during analysis')
        result['source'] = {'plan_sha256': sha256(before[0]).hexdigest(),
                            'driver_sha256': sha256(before[1]).hexdigest(),
                            'limits_sha256': sha256(before[2]).hexdigest(),
                            'audit_sha256': args.audit_sha256}
        encoded = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        if args.output is None:
            print(encoded, end='')
        else:
            with args.output.open('x', encoding='utf-8') as output:
                output.write(encoded)
        return 0
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Matrix coverage report failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
