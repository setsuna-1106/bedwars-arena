"""Audit a completed single L2 trial, including legacy driver records."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_capacity import measure_l2_capacity
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace


def file_sha256(path):
    digest=sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def attributed_beds(facts):
    """Use the committed fact time rather than an invented event field."""
    return [{'tick':event['happened_at'],**event['payload']} for event in facts
            if event['kind']=='bed_destroyed' and event['payload'].get('player_id') is not None]


def audit_trial(directory,*,full_replay=False):
    """Check one completed record; never promote a diagnostic to a matrix case."""
    directory=Path(directory).resolve()
    metadata=json.loads((directory/'metadata.json').read_text(encoding='utf-8'))
    summary=json.loads((directory/'summary.json').read_text(encoding='utf-8'))
    progress=[json.loads(line) for line in (directory/'progress.jsonl').read_text(encoding='utf-8').splitlines()]
    if (metadata['runtime']!=runtime_info() or summary.get('monitor_stopped') is not False or
            not progress or progress[0]['status']!='started' or progress[-1]['status']!='record_verified'):
        raise ValueError('Trial is incomplete or needs its original runtime')
    completed=[row for row in progress if row['status'] in ('world_finished','world_failed')]
    if len(completed)!=1 or any(row['elapsed_seconds']<0 for row in progress) or any(
            b['elapsed_seconds']<a['elapsed_seconds'] for a,b in zip(progress,progress[1:])):
        raise ValueError('Invalid trial progress')
    definitions=load_l2_definitions();game=summary['game'];replay=summary.get('replay')
    if metadata['definitions']!=definitions.hashes or metadata['limits']!=load_formal_l2_limits():
        raise ValueError('Definitions or formal capacity do not match the runtime')
    episode=metadata['episode_limit_ticks'];standard=(episode==20000 and metadata['kind']=='standard-trial')
    if not standard and (metadata['kind']!='short-diagnostic' or not 0<episode<20000):
        raise ValueError('Invalid trial configuration')
    policies=make_l2_script_policies(definitions)
    baseline={pid:{'name':policy.name,'version':policy.version} for pid,policy in policies.items()}
    if metadata['policies']!=baseline:
        raise ValueError('Trial policy identities are not the baseline scripts')
    trace_path=directory/'trace'/'trace.json';trace_hash=file_sha256(trace_path)
    saved_hash=summary.get('trace_sha256')
    if saved_hash is not None and saved_hash!=trace_hash:raise ValueError('Trace hash mismatch')
    trace=read_trace(trace_path.parent)
    expected_ref={key:value['sha256'] for key,value in trace['definition_ref'].items()}
    if (trace['runtime']!=metadata['runtime'] or expected_ref!=metadata['definitions'] or
            trace['policies']!=metadata['policies'] or trace['summary']!=game or trace['external_inputs']):
        raise ValueError('Trace does not match trial metadata')
    world=L2MatchEngine.create(definitions,seed=metadata['seed'],limits=metadata['limits'],
                               match_id=f"l2-standard-{metadata['seed']}")
    initial=L2MatchBoundary(world,episode_limit_ticks=episode).snapshot()
    if trace['initial_snapshot']!=initial:raise ValueError('Trial did not start at the standard boundary')
    if (not isinstance(replay,dict) or replay.get('verified_from_tick')!=0 or
            replay.get('final_tick')!=game['tick'] or replay.get('checked_ticks')!=game['tick'] or
            replay.get('terminated')!=game['terminated'] or replay.get('truncated')!=game['truncated'] or
            completed[0]['tick']!=game['tick'] or progress[-1]['tick']!=game['tick']):
        raise ValueError('Trial lacks a complete start-to-finish replay')
    if game['failure'] is not None and replay.get('failure_reproduced') is not True:
        raise ValueError('Trial failure was not reproduced')
    verification='driver-replay-and-saved-hash' if saved_hash else 'legacy-driver-replay-without-bound-hash'
    if full_replay:
        if verify_trace(trace,definitions)!=replay:raise ValueError('Independent replay differs from trial')
        verification='independent-full-replay-and-current-hash'
    counts=Counter(event['kind'] for frame in trace['frames'] for event in frame['events'])
    if dict(counts)!=summary['events']:raise ValueError('Trial event counts differ from trace')
    decisions=sum(len(row['faults']) for row in trace['rounds'])
    if decisions!=summary['policy_faults']:raise ValueError('Policy decision fault count mismatch')
    replacements=sum(len(row['replacements']) for row in trace['rounds'])
    startup=len(trace['startup_errors']);ending=len(trace['end_errors'])
    beds=attributed_beds(event for frame in trace['frames'] for event in frame['events'])
    schedule_tick=definitions.profile.data['schedule']['game_end_tick']
    schedule_fault=game['tick']>=schedule_tick and not game['terminated']
    if game['failure'] is not None:
        outcome='fault'
    elif game['terminated'] and isinstance(game['result'],dict):
        outcome=game['result']['reason']
        if outcome not in ('elimination','mutual_elimination','game_end'):
            raise ValueError('Unknown L2 result')
    elif game['truncated'] and game['result'] is None:
        outcome='truncated'
    else:
        raise ValueError('Invalid completed trial outcome')
    successful=(standard and game['failure'] is None and game['terminated'] and not game['truncated'] and
                not schedule_fault and not (decisions or startup or ending or replacements))
    records={name:trace[name] for name in ('rounds','frames','external_inputs','snapshots')}
    capacity=measure_l2_capacity(trace['final_snapshot'],records=records)
    trace_bytes=trace_path.stat().st_size
    if file_sha256(trace_path)!=trace_hash:raise ValueError('Trace changed during audit')
    return {'kind':'bedwars-l2-single-trial-audit','schema_version':1,'directory':str(directory),
            'standard_trial':standard,'standard_trial_passed':successful,
            'game':game,'outcome':outcome,'events':dict(counts),'attributed_beds':beds,
            'policy_decision_faults':decisions,'policy_startup_errors':startup,'policy_end_errors':ending,
            'replacement_packets':replacements,
            'schedule_fault':schedule_fault,'replay':replay,'verification':verification,
            'trace_sha256_at_audit':trace_hash,'trace_file_bytes':trace_bytes,
            'capacity_at_final_boundary':capacity,'world_seconds':completed[0]['elapsed_seconds'],
            'export_and_replay_seconds':round(progress[-1]['elapsed_seconds']-completed[0]['elapsed_seconds'],3),
            'resume_from':metadata.get('resume_from'),'runtime':metadata['runtime']}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--output',type=Path,required=True,help='New JSON output file')
    parser.add_argument('--full-replay',action='store_true',help='Independently replay and bind the current trace hash')
    args=parser.parse_args(argv)
    try:
        result=audit_trial(args.directory,full_replay=args.full_replay)
        with args.output.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
        return 0
    except (KeyError,TypeError,ValueError,OSError) as error:
        parser.exit(2,f'Trial audit failed: {error}\n')


if __name__=='__main__':raise SystemExit(main())
