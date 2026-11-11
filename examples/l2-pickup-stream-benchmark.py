"""Compare real L2 world ticks with many independently tracked ground items."""
import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path
import time
import tracemalloc

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world_state import runtime_info


def digest(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    return sha256(raw.encode('utf-8')).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limits',required=True,help='Explicit temporary L2 limits JSON')
    parser.add_argument('--output',required=True,help='New JSON output file')
    parser.add_argument('--entities',type=int,default=200)
    parser.add_argument('--ticks',type=int,default=3)
    parser.add_argument('--phase-only',action='store_true',
                        help='Measure only a synthetic no-pickup phase, not complete ticks')
    args=parser.parse_args()
    if not 1<=args.entities<=400 or not 1<=args.ticks<=10:
        parser.error('Use 1–400 entities and 1–10 ticks')
    limits=json.loads(Path(args.limits).read_text(encoding='utf-8'))
    preset={'source':'pickup-stream-benchmark','ground_items':[
        {'item_key':'iron','quantity':1,'x':0,'z':0} for _ in range(args.entities)]}
    world=L2MatchEngine.create(load_l2_definitions(),seed=277,limits=limits,
                               match_id='pickup-stream-benchmark',preset=preset)
    if args.phase_only:world._enter_phase(1,32)
    rows=[]
    for _ in range(args.ticks):
        gc.collect();tracemalloc.start()
        try:
            start=time.perf_counter()
            if args.phase_only:
                work=world._process_gameplay_phase(1,32,0,limits['work_items_per_tick'])
                state=world._state
            else:
                work=None;state=world.step()
            elapsed=time.perf_counter()-start
            _,peak=tracemalloc.get_traced_memory()
        finally:tracemalloc.stop()
        rows.append({'tick':state['tick'],'state_sha256':digest(state),
                     'facts_sha256':digest(world.last_facts),
                     'work_items':work,'elapsed_seconds':elapsed,'peak_traced_bytes':peak})
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:
        json.dump({'runtime':runtime_info(),'limits':limits,'entities':args.entities,
                   'phase_only':args.phase_only,'rows':rows},
                  out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps({'entities':args.entities,'iterations':args.ticks,'phase_only':args.phase_only,
                      'elapsed_seconds':[round(row['elapsed_seconds'],3) for row in rows],
                      'peak_traced_bytes':[row['peak_traced_bytes'] for row in rows]}))


if __name__=='__main__':main()
