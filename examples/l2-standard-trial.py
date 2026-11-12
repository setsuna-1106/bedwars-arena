"""Run one recorded L2 episode with periodic, recoverable checkpoints."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import time

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner


def atomic_json(path,value):
    fd,name=tempfile.mkstemp(prefix=f'.{path.name}-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as output:
            json.dump(value,output,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
            output.write('\n');output.flush();os.fsync(output.fileno())
        os.replace(name,path)
    except BaseException:
        if os.path.exists(name): os.unlink(name)
        raise


def file_sha256(path):
    hasher=sha256()
    with path.open('rb') as source:
        for block in iter(lambda:source.read(1024*1024),b''):
            hasher.update(block)
    return hasher.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,help='New directory for progress and results')
    parser.add_argument('--limits',required=True,help='Explicit execution limits JSON')
    parser.add_argument('--seed',type=int,default=53)
    parser.add_argument('--episode-limit',type=int,default=20000)
    parser.add_argument('--checkpoint-every',type=int,default=500)
    parser.add_argument('--snapshot-every',type=int,default=500)
    parser.add_argument('--progress-every',type=int,default=50)
    parser.add_argument('--focus-team',help='Team whose three roles are rotated; the other teams keep the baseline order')
    parser.add_argument('--seat-rotation',type=int,choices=(0,1,2),default=0,
                        help='Cyclic role rotation for the focus team (default: 0)')
    parser.add_argument('--stop-after',type=int,help='Stop monitoring at this tick and save an active checkpoint')
    parser.add_argument('--resume',help='Compatible active checkpoint; writes into a new output directory')
    args=parser.parse_args()
    if any(value<1 for value in (args.episode_limit,args.checkpoint_every,args.snapshot_every,args.progress_every)):
        parser.error('Episode, checkpoint, snapshot and progress intervals must be positive')
    if args.episode_limit>20000: parser.error('Episode limit cannot exceed the standard 20000 ticks')
    if args.focus_team is None and args.seat_rotation:
        parser.error('A nonzero seat rotation requires --focus-team')
    if args.stop_after is not None and not 0<args.stop_after<args.episode_limit:
        parser.error('stop-after must be positive and less than the episode limit')
    limits=json.loads(Path(args.limits).read_text(encoding='utf-8'))
    # A short diagnostic may use a temporary fixture. A full standard run must
    # wait until versioned formal execution limits have passed their own gates.
    if not isinstance(limits,dict): parser.error('Limits must be a JSON object')
    definitions=load_l2_definitions()
    if args.episode_limit>=definitions.profile.data['schedule']['game_end_tick'] and limits.get('purpose')!='formal':
        parser.error('A standard-length run requires formal L2 execution limits')
    teams=[team['team_id'] for team in definitions.map.data['teams']]
    if args.focus_team is not None and args.focus_team not in teams:
        parser.error('Unknown focus team')
    baseline=('builder','defender','raider')
    rotated=baseline[args.seat_rotation:]+baseline[:args.seat_rotation]
    roles={team:(rotated if team==args.focus_team else baseline) for team in teams}
    policies=make_l2_script_policies(definitions,roles_by_team=roles)
    if args.resume:
        checkpoint=json.loads(Path(args.resume).read_text(encoding='utf-8'))
        state=checkpoint['match']['world']['state'];episode=checkpoint['match']['episode']
        if (state['execution_limits']!=limits or episode['start_tick']!=0 or
                episode['limit_ticks']!=args.episode_limit or episode['decision_interval']!=1 or
                int(state['execution']['rng_seed_hex'],16)!=args.seed):
            raise ValueError('Checkpoint does not match requested trial configuration')
        expected={pid:{'name':policy.name,'version':policy.version} for pid,policy in policies.items()}
        if checkpoint['runner']['identities']!=expected or any(
                checkpoint['sessions'][pid]['state'].get('builder_id')!=policy.builder_id
                for pid,policy in policies.items()):
            raise ValueError('Checkpoint does not match requested role assignment')
        runner=L2MatchRunner.restore_checkpoint(checkpoint,definitions,policies)
        if runner.snapshot_interval!=args.snapshot_every:
            raise ValueError('Checkpoint snapshot interval does not match requested trial configuration')
    else:
        world=L2MatchEngine.create(definitions,seed=args.seed,limits=limits,match_id=f'l2-standard-{args.seed}')
        runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=args.episode_limit),policies,
                             soft_timeout_ms=10000,snapshot_interval_ticks=args.snapshot_every)
    if args.stop_after is not None and args.stop_after<=runner.summary()['tick']:
        parser.error('stop-after must be later than the starting boundary')
    root=Path(args.output);root.mkdir(parents=True,exist_ok=False)
    metadata={'kind':'standard-trial' if args.episode_limit==20000 else 'short-diagnostic',
              'runtime':runtime_info(),'definitions':definitions.hashes,'seed':args.seed,
              'episode_limit_ticks':args.episode_limit,'limits':limits,'policies':runner.identities,
              'focus_team':args.focus_team,'seat_rotation':args.seat_rotation,
              'roles_by_team':roles,'driver_sha256':sha256(Path(__file__).read_bytes()).hexdigest(),
              'checkpoint_every':args.checkpoint_every,'snapshot_every':runner.snapshot_interval,
              'resume_from':str(Path(args.resume).resolve()) if args.resume else None}
    atomic_json(root/'metadata.json',metadata);started=time.perf_counter()
    def progress(status,*,replay_tick=None,replay_checked_ticks=None):
        state=runner.match._published_state();execution=state['execution']
        row={'status':status,'elapsed_seconds':round(time.perf_counter()-started,3),'tick':state['tick'],
             'terminated':runner.terminated,'truncated':runner.truncated,'failure':runner.failure,
             'entities':len(state['entities']),'tasks':len(execution['pending_tasks']),
             'messages':len(execution['seen_messages']),
             'requests':sum(len(records) for records in execution['request_records'].values())}
        if replay_tick is not None:
            row['replay_tick']=replay_tick;row['replay_checked_ticks']=replay_checked_ticks
        text=json.dumps(row,ensure_ascii=False,allow_nan=False)
        with (root/'progress.jsonl').open('a',encoding='utf-8') as output: output.write(text+'\n')
        print(text,flush=True)
    def save_checkpoint():
        atomic_json(root/'checkpoint.json',runner.checkpoint())
    progress('started');failure=None
    try:
        while not (runner.terminated or runner.truncated or runner.failure is not None):
            try: runner.decision_step()
            except Exception as error:
                if runner.failure is None: raise
                failure={'type':type(error).__name__,'message':str(error)};break
            tick=runner.summary()['tick']
            if tick%args.progress_every==0: progress('running')
            if not (runner.terminated or runner.truncated):
                stopping=args.stop_after is not None and tick>=args.stop_after
                if tick%args.checkpoint_every==0 or stopping:
                    try:save_checkpoint()
                    except Exception as error:
                        if runner.failure is None:raise
                        failure={'type':type(error).__name__,'message':str(error)};break
                if stopping:
                    progress('monitor_stopped')
                    atomic_json(root/'summary.json',{'monitor_stopped':True,'game':runner.summary()})
                    return 0
    except KeyboardInterrupt:
        progress('interrupted');return 130
    progress('world_finished' if failure is None else 'world_failed')
    trace_dir=runner.write_trace(root/'trace');trace_path=trace_dir/'trace.json'
    try:
        trace_sha256=file_sha256(trace_path);trace=read_trace(trace_dir)
        def replay_progress(tick,checked):
            if checked%args.progress_every==0 or tick==trace['summary']['tick']:
                progress('replaying',replay_tick=tick,replay_checked_ticks=checked)
        replay=verify_trace(trace,definitions,on_frame_verified=replay_progress)
        if file_sha256(trace_path)!=trace_sha256:
            raise ValueError('Trace changed during verification')
    except Exception as error:
        atomic_json(root/'summary.json',{'monitor_stopped':False,'game':runner.summary(),
            'failure':failure,'replay_error':{'type':type(error).__name__,'message':str(error)},
            'trace':str(trace_dir.resolve())})
        progress('replay_failed')
        raise
    counts=Counter(event['kind'] for frame in trace['frames'] for event in frame['events'])
    report={'monitor_stopped':False,'game':runner.summary(),'failure':failure,'replay':replay,
            'policy_faults':sum(len(row['faults']) for row in trace['rounds']),
            'events':dict(counts),'trace':str(trace_dir.resolve()),'trace_sha256':trace_sha256}
    atomic_json(root/'summary.json',report)
    progress('record_verified')
    return 1 if failure is not None else 0


if __name__=='__main__': raise SystemExit(main())
