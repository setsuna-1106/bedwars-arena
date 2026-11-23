"""Independently replay an exported L2 trace with durable verified prefixes.

Each prefix is published only after every frame through an indexed snapshot was
replayed and the trace hash was rechecked. A later process can start at that
snapshot; a complete result is published only after the final boundary and
summary have also been checked. Checkpoints are local execution evidence, not
cryptographic authentication against a hostile local filesystem owner.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import tempfile

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.replay.l2_verify import read_trace, verify_trace, _hash


_HERE = Path(__file__).resolve()
_REPORT = _HERE.with_name('l2-standard-matrix-report.py')
_SPEC = importlib.util.spec_from_file_location('l2_checkpointed_matrix_report', _REPORT)
audit = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(audit)
METHOD = 'checkpointed-independent-recovery-v1'


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def digest(path):
    value = sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def publish_new_json(path, value):
    fd, temporary = tempfile.mkstemp(prefix='.checkpoint-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as target:
            target.write(canonical(value))
            target.flush()
            os.fsync(target.fileno())
        os.link(temporary, path)
        dirfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    finally:
        os.unlink(temporary)


def binding(plan, case, trace_sha256):
    return {'case': case['name'], 'plan_sha256': sha256(canonical(plan)).hexdigest(),
            'trace_sha256': trace_sha256, 'verifier_sha256': digest(_HERE),
            'audit_sha256': digest(_REPORT), 'runtime': plan['runtime']}


def snapshot_boundary(trace, tick):
    matches = [row for row in trace['snapshots'] if row.get('tick') == tick]
    if len(matches) != 1:
        raise ValueError('Missing or ambiguous indexed checkpoint boundary')
    entry = matches[0]
    cursor = entry.get('frame_cursor')
    if type(cursor) is not int or not 0 < cursor <= len(trace['frames']):
        raise ValueError('Invalid checkpoint frame cursor')
    frame = trace['frames'][cursor - 1]
    if (frame.get('tick') != tick or frame.get('round_cursor') != entry.get('round_cursor') or
            frame.get('external_cursor') != entry.get('external_cursor') or
            frame.get('match_sha256') != _hash(entry['snapshot'])):
        raise ValueError('Indexed checkpoint does not match its frame')
    return frame['match_sha256']


def verify_chain(trace, expected_binding, directory):
    """Validate continuity, bindings and indexed boundaries of stored evidence."""
    directory = Path(directory)
    files = sorted(directory.glob('segment-*.json'))
    unexpected = [path for path in directory.glob('*.json')
                  if not path.name.startswith('segment-') and path.name != 'final.json']
    if unexpected:
        raise ValueError('Unexpected replay checkpoint artifact')
    previous, end, boundaries = None, 0, {0}
    for path in files:
        item = json.loads(path.read_text(encoding='utf-8'))
        fields = {'kind', 'schema_version', 'binding', 'start_tick', 'end_tick',
                  'checked_ticks', 'previous_sha256', 'boundary_sha256'}
        tick = item.get('end_tick') if isinstance(item, dict) else None
        if (not isinstance(item, dict) or set(item) != fields or item['kind'] != 'l2-verified-replay-segment' or
                type(item['schema_version']) is not int or item['schema_version'] != 1 or
                type(item['start_tick']) is not int or type(item['checked_ticks']) is not int or
                item['binding'] != expected_binding or
                item['previous_sha256'] != previous or item['start_tick'] != end or
                type(tick) is not int or tick <= end or item['checked_ticks'] != tick - end or
                path.name != f'segment-{tick:010d}.json' or
                item['boundary_sha256'] != snapshot_boundary(trace, tick)):
            raise ValueError('Invalid, discontinuous or mismatched replay checkpoint')
        previous, end = digest(path), tick
        boundaries.add(end)
    final_path = directory / 'final.json'
    final = None
    if final_path.exists():
        final = json.loads(final_path.read_text(encoding='utf-8'))
        fields = {'kind', 'schema_version', 'binding', 'start_tick', 'end_tick', 'checked_ticks',
                  'previous_sha256', 'final_frame_sha256', 'suffix_replay'}
        game = trace['summary']
        suffix = final.get('suffix_replay') if isinstance(final, dict) else None
        if (not isinstance(final, dict) or set(final) != fields or final['kind'] != 'l2-verified-replay-final' or
                type(final['schema_version']) is not int or final['schema_version'] != 1 or
                type(final['start_tick']) is not int or type(final['checked_ticks']) is not int or
                type(final['end_tick']) is not int or final['binding'] != expected_binding or
                final['previous_sha256'] != previous or final['start_tick'] != end or
                final['end_tick'] != game['tick'] or type(game['tick']) is not int or game['tick'] < end or
                final['checked_ticks'] != game['tick'] - end or not trace['frames'] or
                final['final_frame_sha256'] != trace['frames'][-1].get('match_sha256') or
                not isinstance(suffix, dict) or type(suffix.get('verified_from_tick')) is not int or
                suffix.get('verified_from_tick') not in boundaries or
                suffix.get('verified_from_tick') > end or suffix.get('final_tick') != game['tick'] or
                suffix.get('checked_ticks') != game['tick'] - suffix['verified_from_tick'] or
                suffix.get('terminated') != game['terminated'] or suffix.get('truncated') != game['truncated']):
            raise ValueError('Invalid or incomplete final replay checkpoint')
        previous, end = digest(final_path), game['tick']
    return {'last_tick': end, 'last_sha256': previous, 'segments': len(files), 'final': final}


def prepare(plan, case, directory):
    directory = Path(directory).resolve()
    audit.validate_case_metadata(plan, case, directory)
    trace_path = directory / 'trace' / 'trace.json'
    before = digest(trace_path)
    trace = read_trace(trace_path.parent)
    if digest(trace_path) != before:
        raise ValueError('Trace changed while being read')
    game = trace['summary']
    if (trace['runtime'] != plan['runtime'] or trace['definition_ref'] != plan['definition_ref'] or
            trace['policies'] != case['policies'] or trace['external_inputs'] or
            game['start_tick'] != 0 or trace['initial_snapshot']['world']['state']['tick'] != 0):
        raise ValueError('Trace does not match the selected standard case')
    return trace_path, trace, binding(plan, case, before)


def recover(plan, case, directory, proof_directory, *, on_checkpoint=None):
    directory, proof_directory = Path(directory).resolve(), Path(proof_directory).resolve()
    proof_directory.mkdir(parents=True, exist_ok=True)
    with (proof_directory / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        trace_path, trace, expected = prepare(plan, case, directory)
        state = verify_chain(trace, expected, proof_directory)
        if (directory / 'recovered-summary.json').exists():
            verify_published(plan, case, directory)
            report = json.loads((directory / 'recovered-summary.json').read_text(encoding='utf-8'))
            return audit.audit_case(plan, case, directory, report=report)
        if state['final'] is None:
            start = state['last_tick']
            previous = state['last_sha256']
            segment_start = start
            indexed = {entry['tick'] for entry in trace['snapshots'] if entry['tick'] > start}

            def progress(tick, checked):
                nonlocal previous, segment_start
                if tick != start + checked:
                    raise ValueError('Replay callback did not advance continuously')
                if tick in indexed:
                    if digest(trace_path) != expected['trace_sha256']:
                        raise ValueError('Trace changed during checkpointed replay')
                    item = {'kind': 'l2-verified-replay-segment', 'schema_version': 1, 'binding': expected,
                            'start_tick': segment_start, 'end_tick': tick, 'checked_ticks': tick - segment_start,
                            'previous_sha256': previous, 'boundary_sha256': snapshot_boundary(trace, tick)}
                    path = proof_directory / f'segment-{tick:010d}.json'
                    publish_new_json(path, item)
                    previous, segment_start = digest(path), tick
                    print(json.dumps({'status': 'checkpoint_verified', 'replay_tick': tick,
                                      'verified_from_tick': 0}, ensure_ascii=False), flush=True)
                    if on_checkpoint is not None:
                        on_checkpoint(tick)

            suffix = verify_trace(trace, load_l2_definitions(), from_tick=start, on_frame_verified=progress)
            game = trace['summary']
            if (suffix.get('verified_from_tick') != start or suffix.get('final_tick') != game['tick'] or
                    suffix.get('checked_ticks') != game['tick'] - start or digest(trace_path) != expected['trace_sha256']):
                raise ValueError('Final replay result or trace binding changed')
            final = {'kind': 'l2-verified-replay-final', 'schema_version': 1, 'binding': expected,
                     'start_tick': segment_start, 'end_tick': game['tick'],
                     'checked_ticks': game['tick'] - segment_start, 'previous_sha256': previous,
                     'final_frame_sha256': trace['frames'][-1]['match_sha256'], 'suffix_replay': suffix}
            publish_new_json(proof_directory / 'final.json', final)
            state = verify_chain(trace, expected, proof_directory)
        game = trace['summary']
        suffix = state['final']['suffix_replay']
        replay = {'verified_from_tick': 0, 'final_tick': game['tick'], 'checked_ticks': game['tick'],
                  'terminated': game['terminated'], 'truncated': game['truncated'],
                  'failure_reproduced': suffix.get('failure_reproduced')}
        report = {'monitor_stopped': False, 'game': game, 'failure': game['failure'], 'replay': replay,
                  'policy_faults': sum(len(row['faults']) for row in trace['rounds']),
                  'events': dict(Counter(event['kind'] for frame in trace['frames'] for event in frame['events'])),
                  'trace': str(trace_path.parent), 'trace_sha256': expected['trace_sha256'],
                  'verification_source': 'independent-recovery-replay', 'verification_method': METHOD,
                  'checkpoint_directory': str(proof_directory), 'checkpoint_chain_sha256': state['last_sha256'],
                  'checkpoint_segments': state['segments']}
        del trace
        result = audit.audit_case(plan, case, directory, report=report)
        if result['trace_sha256'] != expected['trace_sha256'] or digest(trace_path) != expected['trace_sha256']:
            raise ValueError('Trace changed during recovery validation')
        publish_new_json(directory / 'recovered-summary.json', report)
        return result


def verify_published(plan, case, directory):
    directory = Path(directory).resolve()
    report = json.loads((directory / 'recovered-summary.json').read_text(encoding='utf-8'))
    if report.get('verification_method') != METHOD:
        raise ValueError('Unknown checkpointed recovery method')
    trace_path, trace, expected = prepare(plan, case, directory)
    state = verify_chain(trace, expected, report['checkpoint_directory'])
    game = trace['summary']
    suffix = state['final']['suffix_replay'] if state['final'] is not None else {}
    replay = {'verified_from_tick': 0, 'final_tick': game['tick'], 'checked_ticks': game['tick'],
              'terminated': game['terminated'], 'truncated': game['truncated'],
              'failure_reproduced': suffix.get('failure_reproduced')}
    if (state['final'] is None or state['last_sha256'] != report.get('checkpoint_chain_sha256') or
            state['segments'] != report.get('checkpoint_segments') or
            report.get('trace_sha256') != expected['trace_sha256'] or
            report.get('game') != game or report.get('verification_source') != 'independent-recovery-replay' or
            report.get('monitor_stopped') is not False or report.get('failure') != game['failure'] or
            report.get('replay') != replay or
            digest(trace_path) != expected['trace_sha256']):
        raise ValueError('Published recovery summary does not match its checkpoint chain')
    return {'case': case['name'], 'trace_sha256': expected['trace_sha256'],
            'checkpoint_chain_sha256': state['last_sha256'], 'checkpoint_segments': state['segments'],
            'final_tick': state['last_tick']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('recover', 'check-proof'))
    parser.add_argument('plan', type=Path)
    parser.add_argument('case_name')
    parser.add_argument('record', type=Path)
    parser.add_argument('--proof-directory', type=Path)
    args = parser.parse_args(argv)
    try:
        plan = audit.matrix.validated_plan(args.plan)
        cases = [case for case in plan['cases'] if case['name'] == args.case_name]
        if len(cases) != 1:
            raise ValueError('Unknown matrix case')
        if args.action == 'recover':
            if args.proof_directory is None:
                raise ValueError('Recovery requires a proof directory')
            result = recover(plan, cases[0], args.record, args.proof_directory)
            print(json.dumps({'status': 'recovery_verified', 'case': result['case'],
                              'trace_sha256': result['trace_sha256']}, ensure_ascii=False), flush=True)
        else:
            print(json.dumps(verify_published(plan, cases[0], args.record), ensure_ascii=False), flush=True)
        return 0
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Checkpointed recovery failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
