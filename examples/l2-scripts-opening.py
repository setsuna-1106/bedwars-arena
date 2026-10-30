"""Run a bounded twelve-script opening from the standard L2 initial state."""
import argparse
from collections import Counter
import json
from pathlib import Path
import time

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner


LIMITS={'schema_version':1,'purpose':'temporary_test','active_scheduled_tasks':1024,
        'pending_intents':512,'ground_entities':512,'other_entities':128,
        'seen_messages_and_requests':50000,'work_items_per_tick':4096,
        'input_bytes_per_player_per_round':4096,'public_references_per_team':4096,
        'pending_feedback_per_player':1024}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,help='New directory for the internal trace')
    parser.add_argument('--ticks',type=int,default=60,help='Explicit short external limit')
    parser.add_argument('--seed',type=int,default=53)
    args=parser.parse_args(); definitions=load_l2_definitions()
    world=L2MatchEngine.create(definitions,seed=args.seed,limits=LIMITS,match_id='l2-scripts-opening')
    match=L2MatchBoundary(world,episode_limit_ticks=args.ticks,decision_interval=1)
    policies=make_l2_script_policies(definitions)
    runner=L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=20)
    start=time.perf_counter(); result=runner.run(); run_seconds=time.perf_counter()-start
    path=runner.write_trace(args.output); trace=read_trace(path)
    start=time.perf_counter(); replay=verify_trace(trace,definitions)
    replay_seconds=time.perf_counter()-start; state=match.state
    records=Counter(record['result']['status'] for records in state['execution']['request_records'].values()
                    for record in records.values())
    events=Counter(event['kind'] for frame in trace['frames'] for event in frame['events'])
    summary={'kind':'short-standard-opening','seed':args.seed,'limits':LIMITS,'result':result,
             'run_seconds':round(run_seconds,3),'replay_seconds':round(replay_seconds,3),
             'replay':replay,'faults':sum(len(item['faults']) for item in trace['rounds']),
             'request_statuses':dict(records),'events':dict(events),
             'players':{pid:{'role':policies[pid].name,'position':player['life']['spatial'],
                             'inventory':player['life']['inventory']}
                        for pid,player in state['players'].items()},
             'trace_directory':str(path)}
    text=json.dumps(summary,ensure_ascii=False,indent=2)
    (Path(path)/'summary.json').write_text(text+'\n',encoding='utf-8')
    print(text)


if __name__=='__main__': main()
