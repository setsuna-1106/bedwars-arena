"""Compare bounded JSON checks against full encoding on one L2 plan fixture."""
import argparse
import gc
import json
from pathlib import Path
import statistics
import time
import tracemalloc

from bedwars_arena.core.l2_capacity import (_bytes, _json_exceeds_limit, enforce_transaction_limits,
                                            transaction_payload, transaction_usage)
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world_state import runtime_info


def timed(action,iterations):
    samples=[]
    for _ in range(iterations):
        start=time.perf_counter();action();samples.append(time.perf_counter()-start)
    return {'mean_seconds':statistics.mean(samples),'samples':samples}


def peak(action):
    gc.collect();tracemalloc.start()
    try:
        result=action();_,maximum=tracemalloc.get_traced_memory()
    finally:tracemalloc.stop()
    return {'exceeded':result,'peak_traced_bytes':maximum}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--iterations',type=int,default=30)
    args=parser.parse_args()
    if args.iterations<1:parser.error('iterations must be positive')
    state=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']['world']['state']
    validate_l2_state(state,load_l2_definitions(),boundary=True)
    plan=ChangeSet.from_state(state);plan.execution_updates['request_records']=state['execution']['request_records']
    usage=transaction_usage(plan);generous={key:100000000 for key in usage}
    small={**generous,'plan_utf8_bytes':4096}
    def legacy(limits):
        value=transaction_payload(plan)
        return _bytes(value['facts'])>limits['facts_utf8_bytes'] or _bytes(value)>limits['plan_utf8_bytes']
    def bounded(limits):
        try:enforce_transaction_limits(plan,limits)
        except ValueError:return True
        return False
    timings={}
    for label,limits in (('accepted',generous),('rejected',small)):
        if legacy(limits)!=bounded(limits):raise ValueError('Checks disagree')
        timings[label]={'full':timed(lambda:legacy(limits),args.iterations),
                        'bounded':timed(lambda:bounded(limits),args.iterations)}
    oversized={'text':'猫'*5000000}
    memory={'full':peak(lambda:_bytes(oversized)>4096),
            'bounded':peak(lambda:_json_exceeds_limit(oversized,4096))}
    if not all(value['exceeded'] for value in memory.values()):raise ValueError('Oversized input was accepted')
    allowed={'full':peak(lambda:_bytes(oversized)>20000000),
             'bounded':peak(lambda:_json_exceeds_limit(oversized,20000000))}
    if any(value['exceeded'] for value in allowed.values()):raise ValueError('Allowed input was rejected')
    result={'runtime':runtime_info(),'fixture_tick':state['tick'],'transaction_usage':usage,
            'iterations':args.iterations,'timings':timings,'oversized_value_memory':memory,
            'allowed_value_memory':allowed,
            'note':'Historical state is only a validated fixture; peak values are traced Python allocations, not RSS.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
