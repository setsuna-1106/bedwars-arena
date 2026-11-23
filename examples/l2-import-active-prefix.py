"""Bind an already-verified active prefix to a matching completed L2 trace.

The active checkpoint and every input, frame and indexed snapshot through its
boundary must match the exported trace exactly. Rebound segment certificates
are local execution evidence and must be checked together with their source
chain; they do not authenticate a hostile local filesystem owner.
"""
import argparse
import fcntl
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve()
ACTIVE_PATH = HERE.with_name('l2-checkpointed-active-resume.py')
spec = importlib.util.spec_from_file_location('import_active_prefix', ACTIVE_PATH)
active = importlib.util.module_from_spec(spec); spec.loader.exec_module(active)
helper = active.helper
METHOD = 'active-prefix-to-terminal-trace-v1'


def prepare(plan_dir, case_name, record, source, source_sha, selection, active_root):
    plan, case, _ = active.bound_inputs(plan_dir, case_name, source, source_sha, selection)
    original = active.check_proof(plan_dir, case_name, source, source_sha, selection, active_root)
    active_root, record = Path(active_root).resolve(), Path(record).resolve()
    prefix_path = active_root / 'prefix.json'
    prefix = json.loads(prefix_path.read_text(encoding='utf-8'))
    if helper.digest(prefix_path) != original['prefix_sha256']:
        raise ValueError('Verified active prefix changed')
    trace_path, trace, binding = helper.prepare(plan, case, record)
    tick = original['final_tick']; count = len(prefix['frames']); rounds = len(prefix['rounds'])
    fields = ('kind', 'schema_version', 'runtime', 'definition_ref', 'definitions', 'policies',
              'soft_timeout_ms', 'initial_snapshot', 'initial_events', 'startup_errors', 'snapshot_interval_ticks')
    if (type(tick) is not int or tick <= 0 or count != tick or rounds != tick or
            any(prefix.get(key) != trace.get(key) for key in fields) or
            prefix['external_inputs'] != [] or trace['external_inputs'] != [] or
            trace['frames'][:count] != prefix['frames'] or trace['rounds'][:rounds] != prefix['rounds'] or
            [item for item in trace['snapshots'] if item['tick'] <= tick] != prefix['snapshots'] or
            prefix['snapshots'][-1]['tick'] != tick or
            prefix['snapshots'][-1]['snapshot'] != prefix['final_snapshot'] or
            helper.snapshot_boundary(trace, tick) != helper.snapshot_boundary(prefix, tick)):
        raise ValueError('Completed trace does not exactly match the verified active prefix')
    if helper.digest(trace_path) != binding['trace_sha256'] or helper.digest(prefix_path) != original['prefix_sha256']:
        raise ValueError('Input changed while binding the verified prefix')
    return trace_path, trace, binding, original, active_root


def bind(plan_dir, case_name, record, source, source_sha, selection, active_root, replay_root,
         *, create=False, on_segment=None):
    replay_root = Path(replay_root).resolve()
    if create: replay_root.mkdir(parents=True, exist_ok=True)
    if not replay_root.is_dir(): raise ValueError('Replay proof directory does not exist')
    with (replay_root / '.import.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        trace_path, trace, binding, original, active_root = prepare(
            plan_dir, case_name, record, source, source_sha, selection, active_root)
        sources = sorted((active_root / 'segments').glob('segment-*.json'))
        if len(sources) != original['segments'] or not sources:
            raise ValueError('The active-prefix segment chain is incomplete')
        previous = None; end = 0; imported = []
        for source_path in sources:
            source_item = json.loads(source_path.read_text(encoding='utf-8'))
            tick = source_item['end_tick']
            if source_item['start_tick'] != end or tick <= end:
                raise ValueError('The active-prefix segment order changed')
            item = {'kind': 'l2-verified-replay-segment', 'schema_version': 1, 'binding': binding,
                    'start_tick': end, 'end_tick': tick, 'checked_ticks': tick - end,
                    'previous_sha256': previous, 'boundary_sha256': helper.snapshot_boundary(trace, tick)}
            destination = replay_root / source_path.name
            expected_sha = sha256(helper.canonical(item)).hexdigest()
            if destination.exists():
                if helper.digest(destination) != expected_sha: raise ValueError('Imported replay segment changed')
            elif create:
                helper.publish_new_json(destination, item)
            else:
                raise ValueError('Imported replay segment is missing')
            if helper.digest(destination) != expected_sha: raise ValueError('Imported replay segment changed during publication')
            imported.append({'name': source_path.name, 'active_sha256': helper.digest(source_path),
                             'replay_sha256': expected_sha})
            previous, end = expected_sha, tick
            if on_segment is not None: on_segment(tick)
        if end != original['final_tick'] or helper.digest(trace_path) != binding['trace_sha256']:
            raise ValueError('Imported prefix does not reach its bound boundary')
        state = helper.verify_chain(trace, binding, replay_root)
        if state['last_tick'] < end: raise ValueError('Replay chain does not include the imported prefix')
        manifest = {'kind': 'l2-imported-active-prefix', 'schema_version': 1, 'method': METHOD,
                    'case': case_name, 'checkpoint_sha256': source_sha,
                    'active_prefix_sha256': original['prefix_sha256'], 'active_chain_sha256': original['chain_sha256'],
                    'trace_sha256': binding['trace_sha256'], 'replay_prefix_chain_sha256': previous,
                    'final_tick': end, 'segments': imported, 'importer_sha256': helper.digest(HERE),
                    'active_verifier_sha256': helper.digest(ACTIVE_PATH)}
        manifest_path = replay_root.parent / 'imported-prefix-attestation.json'
        if manifest_path.exists():
            if json.loads(manifest_path.read_text(encoding='utf-8')) != manifest:
                raise ValueError('Imported-prefix attestation changed')
        elif create:
            helper.publish_new_json(manifest_path, manifest)
        else:
            raise ValueError('Imported-prefix attestation is missing')
        return {'case': case_name, 'method': METHOD, 'final_tick': end, 'segments': len(imported),
                'trace_sha256': binding['trace_sha256'], 'active_chain_sha256': original['chain_sha256'],
                'replay_prefix_chain_sha256': previous, 'attestation_sha256': helper.digest(manifest_path)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('import', 'check', 'recover'))
    parser.add_argument('plan', type=Path); parser.add_argument('case'); parser.add_argument('record', type=Path)
    parser.add_argument('source', type=Path); parser.add_argument('source_sha256'); parser.add_argument('selection', type=Path)
    parser.add_argument('active_root', type=Path); parser.add_argument('replay_root', type=Path)
    args = parser.parse_args(argv)
    result = bind(args.plan, args.case, args.record, args.source, args.source_sha256, args.selection,
                  args.active_root, args.replay_root, create=args.action in ('import', 'recover'))
    print(json.dumps(result, ensure_ascii=False))
    if args.action == 'recover':
        plan, case, _ = active.bound_inputs(args.plan, args.case, args.source, args.source_sha256, args.selection)
        audited = helper.recover(plan, case, args.record, args.replay_root)
        print(json.dumps({'status': 'recovery_verified', 'case': audited['case'],
                          'trace_sha256': audited['trace_sha256']}, ensure_ascii=False), flush=True)


if __name__ == '__main__': main()
