"""Measure L2 boundary validation using a saved state only as a fixture."""
import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path
import time
import tracemalloc

from bedwars_arena.core import l2_state
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces import actions, l2_actions


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True,help='Historical Runner checkpoint used as a state fixture')
    parser.add_argument('--output',required=True,help='New JSON result')
    parser.add_argument('--limits',help='Use an explicit temporary limit configuration for this fixture')
    parser.add_argument('--measure-memory',action='store_true',help='Measure one cold validation with tracemalloc')
    parser.add_argument('--iterations',type=int,default=5)
    args=parser.parse_args()
    if args.iterations<1: parser.error('iterations must be positive')
    state=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']['world']['state']
    if args.limits is not None:
        state['execution_limits']=json.loads(Path(args.limits).read_text(encoding='utf-8'))
    definitions=load_l2_definitions();before=digest(state);samples=[]
    for _ in range(args.iterations):
        start=time.perf_counter();validate_l2_state(state,definitions,boundary=True)
        samples.append(time.perf_counter()-start)
    memory=None
    if args.measure_memory:
        l2_state._message_cache.clear();actions._fingerprint_cache.clear();l2_actions._accepted_shape_cache.clear()
        gc.collect();tracemalloc.start()
        try:
            validate_l2_state(state,definitions,boundary=True)
            current,peak=tracemalloc.get_traced_memory()
        finally:tracemalloc.stop()
        memory={'current_traced_bytes':current,'peak_traced_bytes':peak}
    if digest(state)!=before: raise ValueError('Validation mutated the state fixture')
    execution=state['execution']
    result={'runtime':runtime_info(),'fixture_tick':state['tick'],'state_sha256':before,
            'entities':len(state['entities']),'tasks':len(execution['pending_tasks']),
            'messages':len(execution['seen_messages']),
            'requests':sum(len(records) for records in execution['request_records'].values()),
            'iterations':args.iterations,'seconds':samples,
            'cold_validation_memory':memory,
            'note':'Historical state is a validated input fixture, not a migrated checkpoint.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
