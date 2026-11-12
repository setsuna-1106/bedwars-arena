"""Supervise explicitly selected L2 matrix work under a shared wall-time budget.

Creating a budget never starts a game. Each invocation runs at most one case or
one recovery replay. Time between invocations is excluded; an interrupted
supervisor leaves an in-flight marker which must be investigated before reuse.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import importlib.util
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


_EXAMPLES = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location('l2_standard_matrix', _EXAMPLES / 'l2-standard-matrix.py')
matrix = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(matrix)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def plan_hash(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value, *, create=False):
    fd, temporary = tempfile.mkstemp(prefix=f'.{path.name}-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            json.dump(value, output, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        if create:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def positive_seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError('Budget must be finite and greater than zero')
    return float(value)


def create_ledger(path, plan, seconds):
    path, plan = Path(path).resolve(), Path(plan).resolve()
    budget = positive_seconds(seconds)
    matrix.validated_plan(plan)
    value = {'kind': 'bedwars-l2-matrix-wall-budget', 'schema_version': 1,
             'plan_path': str(plan), 'plan_sha256': plan_hash(plan / 'matrix-plan.json'),
             'budget_seconds': budget, 'consumed_seconds': 0.0,
             'created_at': utc_now(), 'in_flight': None, 'attempts': []}
    write_json(path, value, create=True)
    return value


def read_ledger(path):
    value = json.loads(Path(path).read_text(encoding='utf-8'))
    if (not isinstance(value, dict) or value.get('kind') != 'bedwars-l2-matrix-wall-budget' or
            value.get('schema_version') != 1 or not isinstance(value.get('plan_path'), str) or
            not isinstance(value.get('plan_sha256'), str) or not isinstance(value.get('attempts'), list)):
        raise ValueError('Invalid budget ledger')
    positive_seconds(value.get('budget_seconds'))
    consumed = value.get('consumed_seconds')
    if type(consumed) not in (int, float) or not math.isfinite(consumed) or consumed < 0:
        raise ValueError('Invalid consumed budget')
    if value.get('in_flight') is not None and not isinstance(value['in_flight'], dict):
        raise ValueError('Invalid in-flight record')
    return value


@contextmanager
def ledger_lock(path):
    lock_path = path.with_name(path.name + '.lock')
    with lock_path.open('a', encoding='utf-8') as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('Another supervisor is using this budget') from error
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def validated_budget_plan(ledger, override=None):
    plan = Path(override or ledger['plan_path']).resolve()
    if plan_hash(plan / 'matrix-plan.json') != ledger['plan_sha256']:
        raise ValueError('Plan does not match the budget ledger')
    matrix.validated_plan(plan)
    return plan


def stop_group(process):
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def elapsed_seconds(started_monotonic, started_wall):
    # On macOS the monotonic clock can stop while the machine sleeps. The wall
    # clock catches that interval; a backwards clock change cannot grant time.
    return max(0.0, time.monotonic() - started_monotonic, time.time() - started_wall)


def wait_with_budget(process, remaining, started_monotonic, started_wall):
    while True:
        returncode = process.poll()
        if returncode is not None:
            return returncode
        available = remaining - elapsed_seconds(started_monotonic, started_wall)
        if available <= 0:
            raise subprocess.TimeoutExpired(process.args, remaining)
        try:
            # Recheck the wall clock after sleep or clock adjustments too.
            return process.wait(timeout=min(1.0, available))
        except subprocess.TimeoutExpired:
            continue


def supervise(path, command, operation):
    """Charge one child to the ledger; callers construct the permitted command."""
    path = Path(path).resolve()
    with ledger_lock(path):
        ledger = read_ledger(path)
        if ledger['in_flight'] is not None:
            raise ValueError('Unresolved in-flight operation; inspect the process and ledger before continuing')
        remaining = ledger['budget_seconds'] - ledger['consumed_seconds']
        if remaining <= 0:
            raise ValueError('Wall-time budget is exhausted')
        started_at = utc_now()
        ledger['in_flight'] = {'operation': operation, 'started_at': started_at,
                               'command': command, 'child_pid': None}
        write_json(path, ledger)
        started_monotonic, started_wall = time.monotonic(), time.time()
        process = None
        reason = 'launch_failed'
        returncode = None

        def terminate_supervisor(signum, frame):
            raise KeyboardInterrupt

        old_term = signal.signal(signal.SIGTERM, terminate_supervisor)
        try:
            process = subprocess.Popen(command, start_new_session=True)
            reason = 'supervisor_error'
            ledger['in_flight']['child_pid'] = process.pid
            write_json(path, ledger)
            try:
                returncode = wait_with_budget(process, remaining, started_monotonic, started_wall)
                reason = 'completed' if returncode == 0 else 'failed'
            except subprocess.TimeoutExpired:
                reason = 'budget_exhausted'
                stop_group(process)
                returncode = 124
        except KeyboardInterrupt:
            reason = 'interrupted'
            stop_group(process)
            returncode = 130
        except BaseException:
            stop_group(process)
            raise
        finally:
            signal.signal(signal.SIGTERM, old_term)
            elapsed = elapsed_seconds(started_monotonic, started_wall)
            ledger['consumed_seconds'] += elapsed
            alive = process is not None and process.poll() is None
            ledger['attempts'].append({'operation': operation, 'started_at': started_at,
                                       'ended_at': utc_now(), 'elapsed_seconds': elapsed,
                                       'reason': 'termination_unconfirmed' if alive else reason,
                                       'returncode': returncode,
                                       'command': command,
                                       'child_pid': process.pid if process is not None else None})
            if alive:
                ledger['in_flight']['termination_unconfirmed'] = True
            else:
                ledger['in_flight'] = None
            write_json(path, ledger)
        print(json.dumps({'reason': reason, 'returncode': returncode, 'elapsed_seconds': elapsed,
                          'consumed_seconds': ledger['consumed_seconds'],
                          'remaining_seconds': max(0.0, ledger['budget_seconds'] - ledger['consumed_seconds'])},
                         ensure_ascii=False), flush=True)
        return returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    create = actions.add_parser('create', help='record an explicit budget without launching a game')
    create.add_argument('plan', type=Path)
    create.add_argument('--ledger', type=Path, required=True)
    create.add_argument('--seconds', type=float, required=True)
    status = actions.add_parser('status', help='show the last committed budget state')
    status.add_argument('ledger', type=Path)
    case = actions.add_parser('case', help='run one selected matrix case')
    case.add_argument('ledger', type=Path)
    case.add_argument('case_name')
    case.add_argument('--output', type=Path, required=True)
    case.add_argument('--resume', type=Path)
    replay = actions.add_parser('recover', help='rerun verification of one exported trace')
    replay.add_argument('ledger', type=Path)
    replay.add_argument('case_name')
    replay.add_argument('record', type=Path)
    replay.add_argument('--progress-every', type=int, default=50)
    for action in (case, replay):
        action.add_argument('--plan', type=Path, help='identical relocated plan, if needed')
    args = parser.parse_args(argv)
    try:
        if args.action == 'create':
            value = create_ledger(args.ledger, args.plan, args.seconds)
            print(json.dumps(value, ensure_ascii=False, indent=2))
            return 0
        ledger = read_ledger(args.ledger)
        if args.action == 'status':
            print(json.dumps(ledger, ensure_ascii=False, indent=2))
            return 0
        plan = validated_budget_plan(ledger, args.plan)
        if args.action == 'case':
            command = matrix.case_command(plan, args.case_name, args.output, args.resume)
            operation = {'kind': 'case', 'case': args.case_name, 'output': str(args.output.resolve())}
        else:
            if args.progress_every < 1:
                raise ValueError('Progress interval must be positive')
            if args.case_name not in {item['name'] for item in matrix.validated_plan(plan)['cases']}:
                raise ValueError('Unknown matrix case')
            command = [sys.executable, '-u', str(_EXAMPLES / 'l2-standard-matrix-recover.py'), str(plan),
                       args.case_name, str(args.record.resolve()), '--progress-every', str(args.progress_every)]
            operation = {'kind': 'recover', 'case': args.case_name, 'record': str(args.record.resolve())}
        return supervise(args.ledger, command, operation)
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Matrix budget failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
