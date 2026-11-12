"""Reverify an already-exported L2 matrix trace after interrupted finalization.

This does not start or resume a match. It never overwrites the original trace
or driver summary; a separate summary is published only after full replay and
matrix-case validation have succeeded.
"""
import argparse
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import tempfile

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.replay.l2_verify import read_trace, verify_trace


_REPORT_PATH = Path(__file__).with_name('l2-standard-matrix-report.py')
_SPEC = importlib.util.spec_from_file_location('l2_standard_matrix_report', _REPORT_PATH)
audit = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(audit)


def publish_new_json(path, value):
    """Publish a complete file without overwriting an existing recovery result."""
    fd, temporary = tempfile.mkstemp(prefix=f'.{path.name}-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            json.dump(value, output, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        # A hard link publishes the staged complete file only if the name is new.
        os.link(temporary, path)
    finally:
        os.unlink(temporary)


def recover(plan, case, directory, *, progress_every=50):
    if type(progress_every) is not int or progress_every < 1:
        raise ValueError('Progress interval must be a positive integer')
    directory = Path(directory).resolve()
    target = directory / 'recovered-summary.json'
    if target.exists():
        raise FileExistsError(f'Recovery summary already exists: {target}')
    audit.validate_case_metadata(plan, case, directory)
    trace_dir = directory / 'trace'
    trace_path = trace_dir / 'trace.json'
    before = audit.file_sha256(trace_path)
    trace = read_trace(trace_dir)

    def progress(tick, checked):
        if checked % progress_every == 0 or tick == trace['summary']['tick']:
            print(json.dumps({'status': 'replaying', 'replay_tick': tick,
                              'replay_checked_ticks': checked}, ensure_ascii=False), flush=True)

    replay = verify_trace(trace, load_l2_definitions(), on_frame_verified=progress)
    if audit.file_sha256(trace_path) != before:
        raise ValueError('Trace changed during recovery replay')
    game = trace['summary']
    report = {'monitor_stopped': False, 'game': game, 'failure': game['failure'], 'replay': replay,
              'policy_faults': sum(len(row['faults']) for row in trace['rounds']),
              'events': dict(Counter(event['kind'] for frame in trace['frames'] for event in frame['events'])),
              'trace': str(trace_dir), 'trace_sha256': before,
              'verification_source': 'independent-recovery-replay'}
    # Avoid holding two parsed copies of a long trace while validating the
    # recovered report against the matrix's standard initial state and inputs.
    del trace
    result = audit.audit_case(plan, case, directory, report=report)
    if result['trace_sha256'] != before or audit.file_sha256(trace_path) != before:
        raise ValueError('Trace changed during recovery validation')
    publish_new_json(target, report)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    parser.add_argument('case_name')
    parser.add_argument('record', type=Path, help='attempt containing metadata.json and trace/trace.json')
    parser.add_argument('--progress-every', type=int, default=50)
    args = parser.parse_args(argv)
    try:
        plan = audit.matrix.validated_plan(args.plan)
        cases = [case for case in plan['cases'] if case['name'] == args.case_name]
        if len(cases) != 1:
            raise ValueError('Unknown matrix case')
        result = recover(plan, cases[0], args.record, progress_every=args.progress_every)
        print(json.dumps({'status': 'recovery_verified', 'case': result['case'],
                          'trace_sha256': result['trace_sha256'],
                          'summary': str((args.record / 'recovered-summary.json').resolve())},
                         ensure_ascii=False), flush=True)
        return 0
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Matrix recovery failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
