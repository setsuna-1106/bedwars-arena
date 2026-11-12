"""Audit completed L2 matrix cases without treating repeated inputs as independent."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace


_MATRIX_PATH = Path(__file__).with_name('l2-standard-matrix.py')
_SPEC = importlib.util.spec_from_file_location('l2_standard_matrix', _MATRIX_PATH)
matrix = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(matrix)


def file_sha256(path):
    hasher = sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            hasher.update(block)
    return hasher.hexdigest()


def attributed_beds(facts):
    """Use the committed fact time rather than an invented event field."""
    return [{'tick': event['happened_at'], **event['payload']} for event in facts
            if event['kind'] == 'bed_destroyed' and event['payload'].get('player_id') is not None]


def input_sequence_sha256(trace):
    """Hash submitted packets and fallbacks, excluding only the match ID.

    Player, round, life, request IDs, payloads, order and invalid envelopes are
    preserved. This groups exactly the same recorded input sequence, not merely
    similar strategy, and does not equate different random outcomes or worlds.
    """
    def packet(value):
        if value == {'invalid_envelope': True}:
            return value
        if not isinstance(value, dict) or set(value) != {'json'} or not isinstance(value['json'], str):
            raise ValueError('Unsupported recorded packet')
        decoded = json.loads(value['json'])
        if isinstance(decoded, dict):
            decoded.pop('match_id', None)
        return decoded

    hasher = sha256()
    for row in trace['rounds']:
        value = {'observed_tick': row['observed_tick'], 'round_id': row['round_id'],
                 'batch': [packet(item) for item in row['batch']],
                 'replacements': [{'player_id': item['player_id'], 'packet': packet(item['packet'])}
                                  for item in row['replacements']]}
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                             allow_nan=True).encode('utf-8')
        # Length delimiters prevent two different round sequences from sharing
        # the same concatenation, including empty or malformed JSON packets.
        hasher.update(len(encoded).to_bytes(8, 'big'))
        hasher.update(encoded)
    return hasher.hexdigest()


def validate_case_metadata(plan, case, directory):
    directory = Path(directory).resolve()
    meta = json.loads((directory / 'metadata.json').read_text(encoding='utf-8'))
    expected_hashes = {key: value['sha256'] for key, value in plan['definition_ref'].items()}
    expected_meta = {'kind': ('standard-trial' if plan['episode_limit_ticks'] == 20000 else 'short-diagnostic'),
                     'runtime': plan['runtime'], 'definitions': expected_hashes,
                     'seed': case['seed'], 'episode_limit_ticks': plan['episode_limit_ticks'],
                     'limits': plan['limits'], 'policies': case['policies'],
                     'focus_team': case['focus_team'], 'seat_rotation': case['seat_rotation'],
                     'roles_by_team': case['roles_by_team'], 'driver_sha256': plan['driver_sha256'],
                     'checkpoint_every': plan['checkpoint_every'], 'snapshot_every': plan['snapshot_every']}
    if any(meta.get(key) != value for key, value in expected_meta.items()):
        raise ValueError(f'Case metadata does not match the plan: {case["name"]}')
    return meta


def audit_case(plan, case, directory, *, full_replay=False, report=None):
    directory = Path(directory).resolve()
    validate_case_metadata(plan, case, directory)
    if report is None:
        report = json.loads((directory / 'summary.json').read_text(encoding='utf-8'))
    if not isinstance(report, dict):
        raise ValueError(f'Invalid case summary: {case["name"]}')
    source = report.get('verification_source')
    if source not in (None, 'independent-recovery-replay'):
        raise ValueError(f'Unknown replay verification source: {case["name"]}')
    if report.get('monitor_stopped') is not False or not isinstance(report.get('replay'), dict):
        raise ValueError(f'Case is not a completed, replayed attempt: {case["name"]}')
    trace_path = directory / 'trace' / 'trace.json'
    digest_before = file_sha256(trace_path)
    recorded_digest = report.get('trace_sha256')
    if recorded_digest is None and not full_replay:
        raise ValueError('A legacy record without a replay-bound hash requires --full-replay')
    if recorded_digest is not None and recorded_digest != digest_before:
        raise ValueError(f'Trace hash mismatch: {case["name"]}')
    trace = read_trace(trace_path.parent)
    if (trace['runtime'] != plan['runtime'] or trace['definition_ref'] != plan['definition_ref'] or
            trace['policies'] != case['policies'] or trace['summary'] != report['game'] or
            trace['external_inputs']):
        raise ValueError(f'Trace does not match the fixed case: {case["name"]}')
    definitions = load_l2_definitions()
    world = L2MatchEngine.create(definitions, seed=case['seed'], limits=plan['limits'],
                                 match_id=f'l2-standard-{case["seed"]}')
    expected_start = L2MatchBoundary(world, episode_limit_ticks=plan['episode_limit_ticks']).snapshot()
    if trace['initial_snapshot'] != expected_start:
        raise ValueError(f'Case did not start from the standard initial boundary: {case["name"]}')
    replay = report['replay']
    game = trace['summary']
    if (replay.get('verified_from_tick') != 0 or replay.get('final_tick') != game['tick'] or
            replay.get('checked_ticks') != game['tick'] or replay.get('terminated') != game['terminated'] or
            replay.get('truncated') != game['truncated']):
        raise ValueError(f'Case lacks a complete start-to-finish replay: {case["name"]}')
    if full_replay:
        if verify_trace(trace, definitions) != replay:
            raise ValueError(f'Independent replay differs from the saved result: {case["name"]}')
    if file_sha256(trace_path) != digest_before:
        raise ValueError(f'Trace changed during audit: {case["name"]}')
    decision_faults = sum(len(row['faults']) for row in trace['rounds'])
    if decision_faults != report.get('policy_faults'):
        raise ValueError(f'Policy fault count mismatch: {case["name"]}')
    replacement_packets = sum(len(row['replacements']) for row in trace['rounds'])
    startup_errors, end_errors = len(trace['startup_errors']), len(trace['end_errors'])
    faults = decision_faults + startup_errors + end_errors
    facts = [event for frame in trace['frames'] for event in frame['events']]
    if dict(Counter(event['kind'] for event in facts)) != report.get('events'):
        raise ValueError(f'Event count mismatch: {case["name"]}')
    beds = attributed_beds(facts)
    comparable = not any(item == {'invalid_envelope': True}
                         for row in trace['rounds']
                         for item in (row['batch'] + [part['packet'] for part in row['replacements']]))
    result = game['result']
    if game['failure'] is not None:
        outcome = 'fault'
    elif game['terminated'] and isinstance(result, dict):
        outcome = result['reason']
        if outcome not in ('elimination', 'mutual_elimination', 'game_end'):
            raise ValueError(f'Unknown L2 result: {case["name"]}')
    elif game['truncated'] and result is None:
        outcome = 'truncated'
    else:
        raise ValueError(f'Invalid completed game outcome: {case["name"]}')
    return {'case': case['name'], 'path': str(directory), 'seed': case['seed'],
            'focus_team': case['focus_team'], 'seat_rotation': case['seat_rotation'],
            'outcome': outcome, 'game': game, 'attributed_beds': beds, 'policy_faults': faults,
            'policy_decision_faults': decision_faults, 'policy_startup_errors': startup_errors,
            'policy_end_errors': end_errors, 'replacement_packets': replacement_packets,
            'schedule_fault': game['tick'] >= definitions.profile.data['schedule']['game_end_tick']
                              and not game['terminated'],
            'trace_sha256': digest_before, 'input_sequence_sha256': input_sequence_sha256(trace),
            'input_sequence_comparable': comparable,
            'verification': ('independent-full-replay' if full_replay else
                             'recovered-replay-and-hash' if source else 'driver-replay-and-hash'),
            'failure_reproduced': replay.get('failure_reproduced')}


def summarize(plan, rows):
    expected = [case['name'] for case in plan['cases']]
    names = [row['case'] for row in rows]
    if len(names) != len(set(names)) or any(name not in expected for name in names):
        raise ValueError('Duplicate or unknown matrix case')
    groups = defaultdict(list)
    for row in rows:
        if row['input_sequence_comparable']:
            groups[row['input_sequence_sha256']].append(row['case'])
    counts = Counter(row['outcome'] for row in rows)
    attributed = sum(len(row['attributed_beds']) for row in rows)
    elimination_wins = sum(row['outcome'] == 'elimination' and
                           row['game']['result']['kind'] == 'win' for row in rows)
    complete = len(rows) == len(expected)
    no_faults_or_truncation = all(row['game']['failure'] is None and not row['game']['truncated'] and
                                  not row['schedule_fault'] and row['policy_faults'] == 0 and
                                  row['replacement_packets'] == 0 for row in rows)
    return {'kind': 'bedwars-l2-standard-matrix-audit', 'schema_version': 2,
            'expected_cases': len(expected), 'audited_cases': len(rows), 'complete': complete,
            'missing_cases': [name for name in expected if name not in names],
            'outcomes': dict(counts), 'attributed_bed_destructions': attributed,
            'elimination_wins': elimination_wins,
            'behavior_targets_observed': attributed > 0 and elimination_wins > 0,
            'matrix_target_met': complete and no_faults_or_truncation and attributed > 0 and elimination_wins > 0,
            'policy_faults': sum(row['policy_faults'] for row in rows),
            'replacement_packets': sum(row['replacement_packets'] for row in rows),
            'replacement_cases': [row['case'] for row in rows if row['replacement_packets']],
            'schedule_fault_cases': [row['case'] for row in rows if row['schedule_fault']],
            'input_sequence_groups': [{'sha256': key, 'cases': value} for key, value in groups.items()],
            'uncomparable_input_cases': [row['case'] for row in rows if not row['input_sequence_comparable']],
            'cases': rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    parser.add_argument('--record', action='append', default=[], metavar='CASE=DIR',
                        help='completed case and output directory; repeat for each case')
    parser.add_argument('--recovered-record', action='append', default=[], metavar='CASE=DIR',
                        help='case using a separately verified recovered-summary.json')
    parser.add_argument('--full-replay', action='store_true', help='independently replay each complete trace')
    parser.add_argument('--output', type=Path, help='new audit JSON file; default is stdout')
    args = parser.parse_args(argv)
    try:
        plan = matrix.validated_plan(args.plan)
        cases = {case['name']: case for case in plan['cases']}
        rows = []
        for item, recovered in ([(item, False) for item in args.record] +
                                [(item, True) for item in args.recovered_record]):
            name, separator, directory = item.partition('=')
            if not separator or not directory or name not in cases:
                raise ValueError(f'Unknown or malformed case record: {item}')
            if any(row['case'] == name for row in rows):
                raise ValueError(f'Duplicate case record: {name}')
            report = None
            if recovered:
                report = json.loads((Path(directory) / 'recovered-summary.json').read_text(encoding='utf-8'))
                if not isinstance(report, dict) or report.get('verification_source') != 'independent-recovery-replay':
                    raise ValueError(f'Not an independently recovered case: {name}')
            rows.append(audit_case(plan, cases[name], directory, full_replay=args.full_replay, report=report))
        result = summarize(plan, rows)
        encoded = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        if args.output is None:
            print(encoded, end='')
        else:
            with args.output.open('x', encoding='utf-8') as output:
                output.write(encoded)
        return 0
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Matrix audit failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
