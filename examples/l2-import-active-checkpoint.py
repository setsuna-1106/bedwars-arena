"""Reuse a verified active prefix when a later checkpoint has identical history.

The original chain, every earlier input/frame and indexed snapshot must match.
The remaining active prefix and the final game replay still use the ordinary
verifier. Certificates are local evidence, not authentication against an owner
who can alter the filesystem and the code together.
"""
import argparse
import fcntl
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve()
ACTIVE_PATH = HERE.with_name('l2-checkpointed-active-resume.py')
spec = importlib.util.spec_from_file_location('import_active_checkpoint', ACTIVE_PATH)
active = importlib.util.module_from_spec(spec); spec.loader.exec_module(active)
helper = active.helper
METHOD = 'active-prefix-to-active-checkpoint-v1'


def bind(trace, plan_dir, case_name, source, source_sha, selection, old_source, old_sha,
         old_root, proof_root, *, create=False, on_segment=None):
    """Bind a complete old chain to exactly matching earlier history in trace."""
    source, old_source = Path(source).resolve(), Path(old_source).resolve()
    root, old_root = Path(proof_root).resolve(), Path(old_root).resolve()
    if source == old_source or root == old_root:
        raise ValueError('Old and new checkpoint evidence must be distinct')
    plan, case, binding = active.bound_inputs(plan_dir, case_name, source, source_sha, selection)
    original = active.check_proof(plan_dir, case_name, old_source, old_sha, selection, old_root)
    old_path = old_root / 'prefix.json'
    old = json.loads(old_path.read_text(encoding='utf-8'))
    if helper.digest(old_path) != original['prefix_sha256']:
        raise ValueError('Verified old prefix changed')
    checkpoint = json.loads(source.read_text(encoding='utf-8'))
    if helper.digest(source) != source_sha:
        raise ValueError('New checkpoint changed while being read')
    active.validate_prefix(trace, plan, case, checkpoint)
    tick = original['final_tick']
    fields = ('kind', 'schema_version', 'runtime', 'definition_ref', 'definitions', 'policies',
              'soft_timeout_ms', 'initial_snapshot', 'initial_events', 'startup_errors', 'end_errors',
              'snapshot_interval_ticks')
    if (type(tick) is not int or tick <= 0 or tick >= trace['summary']['tick'] or
            len(old['frames']) != tick or len(old['rounds']) != tick or
            any(old.get(key) != trace.get(key) for key in fields) or
            old['external_inputs'] != [] or trace['external_inputs'] != [] or
            trace['frames'][:tick] != old['frames'] or trace['rounds'][:tick] != old['rounds'] or
            [item for item in trace['snapshots'] if item['tick'] <= tick] != old['snapshots'] or
            not old['snapshots'] or old['snapshots'][-1]['tick'] != tick or
            old['snapshots'][-1]['snapshot'] != old['final_snapshot'] or
            helper.snapshot_boundary(trace, tick) != helper.snapshot_boundary(old, tick)):
        raise ValueError('New checkpoint does not exactly match the verified old prefix')
    prefix_sha = sha256(helper.canonical(trace)).hexdigest()
    new_binding = {**binding, 'prefix_sha256': prefix_sha}
    if create: root.mkdir(parents=True, exist_ok=True)
    if not root.is_dir(): raise ValueError('New proof directory does not exist')
    with (root / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        prefix_path = root / 'prefix.json'
        if prefix_path.exists():
            if helper.digest(prefix_path) != prefix_sha: raise ValueError('New active prefix changed')
        elif create:
            helper.publish_new_json(prefix_path, trace)
        else:
            raise ValueError('New active prefix is missing')
        if helper.digest(prefix_path) != prefix_sha: raise ValueError('New active prefix changed during publication')
        segments = root / 'segments'
        if create: segments.mkdir(exist_ok=True)
        if not segments.is_dir(): raise ValueError('New segment directory is missing')
        sources = sorted((old_root / 'segments').glob('segment-*.json'))
        if len(sources) != original['segments'] or not sources:
            raise ValueError('The old active-prefix segment chain is incomplete')
        previous, end, imported = None, 0, []
        for old_path in sources:
            row = json.loads(old_path.read_text(encoding='utf-8')); boundary = row['end_tick']
            if row['start_tick'] != end or boundary <= end:
                raise ValueError('The old active-prefix segment order changed')
            item = {'kind': 'l2-verified-replay-segment', 'schema_version': 1, 'binding': new_binding,
                    'start_tick': end, 'end_tick': boundary, 'checked_ticks': boundary - end,
                    'previous_sha256': previous, 'boundary_sha256': helper.snapshot_boundary(trace, boundary)}
            target = segments / old_path.name
            expected = sha256(helper.canonical(item)).hexdigest()
            if target.exists():
                if helper.digest(target) != expected: raise ValueError('Imported active segment changed')
            elif create:
                helper.publish_new_json(target, item)
            else:
                raise ValueError('Imported active segment is missing')
            if helper.digest(target) != expected: raise ValueError('Imported active segment changed during publication')
            imported.append({'name': old_path.name, 'old_sha256': helper.digest(old_path), 'new_sha256': expected})
            previous, end = expected, boundary
            if on_segment is not None: on_segment(boundary)
        if (end != tick or helper.digest(source) != source_sha or helper.digest(old_source) != old_sha or
                helper.digest(old_root / 'prefix.json') != original['prefix_sha256']):
            raise ValueError('Imported prefix or checkpoint changed while binding')
        state = helper.verify_chain(trace, new_binding, segments)
        if state['last_tick'] < end: raise ValueError('New proof does not include the imported prefix')
        manifest = {'kind': 'l2-imported-active-checkpoint-prefix', 'schema_version': 1, 'method': METHOD,
                    'case': case_name, 'old_checkpoint_sha256': old_sha, 'new_checkpoint_sha256': source_sha,
                    'old_prefix_sha256': original['prefix_sha256'], 'old_chain_sha256': original['chain_sha256'],
                    'new_prefix_sha256': prefix_sha, 'new_prefix_chain_sha256': previous,
                    'final_tick': end, 'segments': imported, 'importer_sha256': helper.digest(HERE),
                    'active_verifier_sha256': helper.digest(ACTIVE_PATH)}
        manifest_path = root / 'imported-prefix-attestation.json'
        if manifest_path.exists():
            if json.loads(manifest_path.read_text(encoding='utf-8')) != manifest:
                raise ValueError('Imported active-prefix attestation changed')
        elif create:
            helper.publish_new_json(manifest_path, manifest)
        else:
            raise ValueError('Imported active-prefix attestation is missing')
        return {'case': case_name, 'method': METHOD, 'final_tick': end, 'segments': len(imported),
                'old_chain_sha256': original['chain_sha256'], 'new_prefix_chain_sha256': previous,
                'attestation_sha256': helper.digest(manifest_path)}


def check(plan_dir, case_name, source, source_sha, selection, old_source, old_sha, old_root, proof_root):
    path = Path(proof_root).resolve() / 'prefix.json'
    before = helper.digest(path); trace = json.loads(path.read_text(encoding='utf-8'))
    if helper.digest(path) != before: raise ValueError('New active prefix changed while being read')
    return bind(trace, plan_dir, case_name, source, source_sha, selection, old_source, old_sha,
                old_root, proof_root)


def run_driver(command, source, source_sha, proof_root, binding, plan_dir, case_name, selection,
               old_source, old_sha, old_root, *, on_segment=None):
    original = active.verify_active_prefix
    def imported_once(trace, definitions, path, expected_sha, root, base_binding, verifier, **kwargs):
        bind(trace, plan_dir, case_name, path, expected_sha, selection, old_source, old_sha,
             old_root, root, create=True, on_segment=on_segment)
        return original(trace, definitions, path, expected_sha, root, base_binding, verifier, **kwargs)
    active.verify_active_prefix = imported_once
    try:
        active.run_driver(command, source, source_sha, proof_root, binding)
    finally:
        active.verify_active_prefix = original


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('run', 'check'))
    parser.add_argument('plan', type=Path); parser.add_argument('case'); parser.add_argument('source', type=Path)
    parser.add_argument('source_sha256'); parser.add_argument('selection', type=Path)
    parser.add_argument('old_source', type=Path); parser.add_argument('old_sha256'); parser.add_argument('old_root', type=Path)
    parser.add_argument('proof_root', type=Path); parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    if args.action == 'check':
        print(json.dumps(check(args.plan, args.case, args.source, args.source_sha256, args.selection,
                               args.old_source, args.old_sha256, args.old_root, args.proof_root), ensure_ascii=False)); return
    if args.output is None: parser.error('run requires --output')
    plan, case, binding = active.bound_inputs(args.plan, args.case, args.source, args.source_sha256, args.selection)
    command = helper.audit.matrix.case_command(args.plan, args.case, args.output, args.source)
    run_driver(command, args.source, args.source_sha256, args.proof_root,
               {'plan': plan, 'case': case, 'binding': binding}, args.plan, args.case, args.selection,
               args.old_source, args.old_sha256, args.old_root)


if __name__ == '__main__': main()
