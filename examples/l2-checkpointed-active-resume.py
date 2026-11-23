"""Resume an L2 runner checkpoint with durable verification of its active prefix.

The frozen trial driver and engine are unchanged. During checkpoint restoration,
the driver's ordinary active-prefix verifier is invoked in indexed segments;
the resulting certificates bind the entire checkpoint and input trace. After
restoration the original verifier is reinstated, including for the driver's
complete final replay. These certificates are local execution evidence, not
authentication against a hostile filesystem owner.
"""
import argparse
import fcntl
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import runpy
import sys

from bedwars_arena.replay import l2_verify

HERE = Path(__file__).resolve()
HELPER_PATH = HERE.with_name('l2-checkpointed-recovery.py')
spec = importlib.util.spec_from_file_location('active_prefix_recovery_helper', HELPER_PATH)
helper = importlib.util.module_from_spec(spec); spec.loader.exec_module(helper)
METHOD = 'checkpointed-active-prefix-v1'


def bound_inputs(plan_dir, case_name, source, source_sha, selection):
    plan_dir, source, selection = Path(plan_dir).resolve(), Path(source).resolve(), Path(selection).resolve()
    plan = helper.audit.matrix.validated_plan(plan_dir)
    selected = json.loads(selection.read_text(encoding='utf-8'))
    names = [name for batch in selected['batches'] for name in batch]
    if (selected.get('user_selection') != '300 小时，串行分 5 批（推荐）' or
            selected.get('concurrency') != 1 or case_name not in names or len(names) != len(set(names)) or
            selected.get('plan_sha256') != helper.audit.matrix.digest((plan_dir / 'matrix-plan.json').read_bytes())):
        raise ValueError('Selection does not authorize the frozen matrix case')
    for path, expected in selected['script_sha256'].items():
        if helper.digest(path) != expected: raise ValueError('A selected matrix or audit script changed')
    cases = [item for item in plan['cases'] if item['name'] == case_name]
    if len(cases) != 1 or helper.digest(source) != source_sha:
        raise ValueError('Selected case or source checkpoint does not match')
    return plan, cases[0], {'method': METHOD, 'case': case_name, 'plan_sha256': selected['plan_sha256'],
                            'selection_sha256': helper.digest(selection), 'checkpoint_sha256': source_sha,
                            'driver_sha256': plan['driver_sha256'], 'verifier_sha256': helper.digest(HERE),
                            'helper_sha256': helper.digest(HELPER_PATH), 'runtime': plan['runtime']}


def validate_prefix(trace, plan, case, checkpoint):
    game = trace['summary']; runner = checkpoint['runner']; match = checkpoint['match']
    if (trace['runtime'] != plan['runtime'] or trace['definition_ref'] != plan['definition_ref'] or
            trace['policies'] != case['policies'] or trace['external_inputs'] or
            game.get('start_tick') != 0 or game.get('tick') != match['world']['state']['tick'] or
            game.get('terminated') is not False or game.get('truncated') is not False or game.get('failure') is not None or
            trace['initial_snapshot'] != runner['initial_snapshot'] or trace['final_snapshot'] != match or
            trace['rounds'] != runner['rounds'] or trace['frames'] != runner['frames'] or
            trace['snapshots'] != runner['snapshots'] or trace['policies'] != runner['identities']):
        raise ValueError('Active prefix does not match the selected checkpoint')
    if not trace['frames'] or trace['frames'][-1]['tick'] != game['tick']:
        raise ValueError('Active prefix does not end at the checkpoint boundary')


def verify_active_prefix(trace, definitions, source, expected_sha, proof_root, base_binding, verifier,
                         *, on_checkpoint=None):
    """Verify the entire active prefix, preserving completed indexed segments."""
    source, root = Path(source).resolve(), Path(proof_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if helper.digest(source) != expected_sha: raise ValueError('Source checkpoint changed')
        checkpoint = json.loads(source.read_text(encoding='utf-8'))
        if helper.digest(source) != expected_sha: raise ValueError('Source checkpoint changed while being read')
        plan, case = base_binding['plan'], base_binding['case']
        validate_prefix(trace, plan, case, checkpoint)
        prefix_sha = sha256(helper.canonical(trace)).hexdigest()
        binding = {**base_binding['binding'], 'prefix_sha256': prefix_sha}
        prefix_path = root / 'prefix.json'
        if prefix_path.exists():
            if helper.digest(prefix_path) != prefix_sha: raise ValueError('Saved active prefix changed')
        else:
            helper.publish_new_json(prefix_path, trace)
            if helper.digest(prefix_path) != prefix_sha: raise ValueError('Published active prefix changed')
        segments = root / 'segments'; segments.mkdir(exist_ok=True)
        state = helper.verify_chain(trace, binding, segments)
        if state['final'] is None:
            start = state['last_tick']; segment_start = start; previous = state['last_sha256']
            indexed = {entry['tick'] for entry in trace['snapshots'] if entry['tick'] > start}

            def progress(tick, checked):
                nonlocal segment_start, previous
                if tick != start + checked: raise ValueError('Active replay did not advance continuously')
                if tick not in indexed: return
                if helper.digest(source) != expected_sha or helper.digest(prefix_path) != prefix_sha:
                    raise ValueError('Source or active prefix changed during verification')
                item = {'kind': 'l2-verified-replay-segment', 'schema_version': 1, 'binding': binding,
                        'start_tick': segment_start, 'end_tick': tick, 'checked_ticks': tick - segment_start,
                        'previous_sha256': previous, 'boundary_sha256': helper.snapshot_boundary(trace, tick)}
                path = segments / f'segment-{tick:010d}.json'; helper.publish_new_json(path, item)
                previous, segment_start = helper.digest(path), tick
                print(json.dumps({'status': 'active_prefix_checkpoint_verified', 'replay_tick': tick,
                                  'verified_from_tick': 0}, ensure_ascii=False), flush=True)
                if on_checkpoint is not None: on_checkpoint(tick)

            suffix = verifier(trace, definitions, from_tick=start, allow_active=True, on_frame_verified=progress)
            game = trace['summary']
            if (suffix.get('verified_from_tick') != start or suffix.get('final_tick') != game['tick'] or
                    suffix.get('checked_ticks') != game['tick'] - start or helper.digest(source) != expected_sha or
                    helper.digest(prefix_path) != prefix_sha or sha256(helper.canonical(trace)).hexdigest() != prefix_sha):
                raise ValueError('Active prefix verification result or binding changed')
            final = {'kind': 'l2-verified-replay-final', 'schema_version': 1, 'binding': binding,
                     'start_tick': segment_start, 'end_tick': game['tick'],
                     'checked_ticks': game['tick'] - segment_start, 'previous_sha256': previous,
                     'final_frame_sha256': trace['frames'][-1]['match_sha256'], 'suffix_replay': suffix}
            helper.publish_new_json(segments / 'final.json', final)
            state = helper.verify_chain(trace, binding, segments)
        if state['final'] is None or state['last_tick'] != trace['summary']['tick']:
            raise ValueError('Active prefix proof is incomplete')
        return {'verified_from_tick': 0, 'final_tick': state['last_tick'], 'checked_ticks': state['last_tick'],
                'terminated': False, 'truncated': False, 'failure_reproduced': None}


def check_proof(plan_dir, case_name, source, source_sha, selection, proof_root):
    plan, case, binding = bound_inputs(plan_dir, case_name, source, source_sha, selection)
    root = Path(proof_root).resolve(); prefix_path = root / 'prefix.json'
    prefix_sha = helper.digest(prefix_path); trace = json.loads(prefix_path.read_text(encoding='utf-8'))
    if helper.digest(prefix_path) != prefix_sha: raise ValueError('Saved active prefix changed while being read')
    checkpoint = json.loads(Path(source).read_text(encoding='utf-8'))
    if helper.digest(source) != source_sha: raise ValueError('Source checkpoint changed while being read')
    validate_prefix(trace, plan, case, checkpoint)
    state = helper.verify_chain(trace, {**binding, 'prefix_sha256': prefix_sha}, root / 'segments')
    if state['final'] is None or state['last_tick'] != trace['summary']['tick']:
        raise ValueError('Active prefix proof is incomplete')
    return {'case': case_name, 'method': METHOD, 'checkpoint_sha256': source_sha, 'prefix_sha256': prefix_sha,
            'final_tick': state['last_tick'], 'segments': state['segments'], 'chain_sha256': state['last_sha256']}


def run_driver(command, source, source_sha, proof_root, binding, *, on_checkpoint=None):
    """Apply the segmented verifier once, then run the unchanged trial driver."""
    original = l2_verify._verify_trace; calls = 0
    def active_once(trace, definitions, **kwargs):
        nonlocal calls
        if calls or kwargs != {'allow_active': True}:
            raise ValueError('Unexpected use of the active-prefix verifier')
        calls += 1
        l2_verify._verify_trace = original
        return verify_active_prefix(trace, definitions, source, source_sha, proof_root, binding, original,
                                    on_checkpoint=on_checkpoint)
    l2_verify._verify_trace = active_once
    old_argv = sys.argv
    try:
        sys.argv = [command[2], *command[3:]]
        try:
            runpy.run_path(command[2], run_name='__main__')
        except SystemExit as error:
            if error.code not in (None, 0): raise
        if calls != 1: raise ValueError('The trial driver did not verify its active checkpoint')
    finally:
        l2_verify._verify_trace = original; sys.argv = old_argv


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('run', 'check-proof'))
    parser.add_argument('plan_dir', type=Path); parser.add_argument('case'); parser.add_argument('source', type=Path)
    parser.add_argument('source_sha256'); parser.add_argument('selection', type=Path); parser.add_argument('proof_root', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    if args.action == 'check-proof':
        print(json.dumps(check_proof(args.plan_dir, args.case, args.source, args.source_sha256,
                                     args.selection, args.proof_root), ensure_ascii=False)); return
    if args.output is None: parser.error('run requires --output')
    plan, case, binding = bound_inputs(args.plan_dir, args.case, args.source, args.source_sha256, args.selection)
    command = helper.audit.matrix.case_command(args.plan_dir, args.case, args.output, args.source)
    run_driver(command, args.source, args.source_sha256, args.proof_root,
               {'plan': plan, 'case': case, 'binding': binding})


if __name__ == '__main__': main()
