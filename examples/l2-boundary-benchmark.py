"""Compare L2 boundary overhead while recording per-tick semantic fingerprints."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import L2MatchRunner


LIMITS={'schema_version':1,'purpose':'temporary_test','active_scheduled_tasks':1024,
        'pending_intents':512,'ground_entities':512,'other_entities':128,
        'seen_messages_and_requests':50000,'work_items_per_tick':4096,
        'input_bytes_per_player_per_round':4096,'public_references_per_team':4096,
        'pending_feedback_per_player':1024}


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,help='New JSON output file')
    parser.add_argument('--ticks',type=int,default=100)
    parser.add_argument('--limits',help='Explicit L2 execution limits JSON; defaults to the schema 1 baseline')
    parser.add_argument('--normalize-limits',action='store_true',
                        help='Exclude execution limits from state hashes when comparing different configurations')
    args=parser.parse_args();definitions=load_l2_definitions()
    limits=LIMITS if args.limits is None else json.loads(Path(args.limits).read_text(encoding='utf-8'))
    world=L2MatchEngine.create(definitions,seed=53,limits=limits,match_id='boundary-benchmark')
    match=L2MatchBoundary(world,episode_limit_ticks=args.ticks)
    runner=L2MatchRunner(match,make_l2_script_policies(definitions),soft_timeout_ms=10000)
    frames=[];step_seconds=0.0;start=time.perf_counter()
    while not (runner.terminated or runner.truncated):
        t=time.perf_counter();outcome=runner.decision_step();step_seconds+=time.perf_counter()-t
        round_=runner.rounds[-1];snapshot=match.snapshot();state=match.state
        if args.normalize_limits:state['execution_limits']=None
        frames.append({'tick':outcome['tick'],'state':digest(state),
            'references':digest(snapshot['public_references']),'observations':round_['observation_sha256'],
            'inputs':digest({'batch':round_['batch'],'receipts':round_['receipts'],
                             'replacements':round_['replacements'],'faults':round_['faults']}),
            'events':digest(world.last_facts),'terminated':outcome['terminated'],'truncated':outcome['truncated']})
    result={'runtime':runtime_info(),'limits':limits,'normalized_limits':args.normalize_limits,
            'ticks':args.ticks,'step_seconds':round(step_seconds,4),
            'elapsed_seconds':round(time.perf_counter()-start,4),'frames':frames}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps({key:value for key,value in result.items() if key!='frames'},ensure_ascii=False,indent=2))


if __name__=='__main__': main()
