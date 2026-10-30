"""Measure L2 boundary validation using a saved state only as a fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.world_state import runtime_info


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True,help='Historical Runner checkpoint used as a state fixture')
    parser.add_argument('--output',required=True,help='New JSON result')
    parser.add_argument('--iterations',type=int,default=5)
    args=parser.parse_args()
    if args.iterations<1: parser.error('iterations must be positive')
    state=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']['world']['state']
    definitions=load_l2_definitions();before=digest(state);samples=[]
    for _ in range(args.iterations):
        start=time.perf_counter();validate_l2_state(state,definitions,boundary=True)
        samples.append(time.perf_counter()-start)
    if digest(state)!=before: raise ValueError('Validation mutated the state fixture')
    execution=state['execution']
    result={'runtime':runtime_info(),'fixture_tick':state['tick'],'state_sha256':before,
            'entities':len(state['entities']),'tasks':len(execution['pending_tasks']),
            'messages':len(execution['seen_messages']),
            'requests':sum(len(records) for records in execution['request_records'].values()),
            'iterations':args.iterations,'seconds':samples,
            'note':'Historical state is a validated input fixture, not a migrated checkpoint.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
