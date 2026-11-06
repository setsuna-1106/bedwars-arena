"""Compare legacy and temporary history-limited L2 validation on a state fixture."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import time

from bedwars_arena.core.l2_capacity import execution_history_usage
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.world_state import runtime_info


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),
                             allow_nan=False).encode('utf-8')).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--iterations',type=int,default=10)
    args=parser.parse_args()
    if args.iterations<1: parser.error('iterations must be positive')
    state=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']['world']['state']
    if state['execution_limits']['schema_version']!=1: raise ValueError('Expected legacy temporary limits')
    usage=execution_history_usage(state['execution']);extended=deepcopy(state)
    extended['execution_limits']={**extended['execution_limits'],'schema_version':2,
        'history_limits':{name:{metric:2*value+1 for metric,value in metrics.items()}
                          for name,metrics in usage.items()}}
    same=deepcopy(extended);same['execution_limits']=state['execution_limits']
    if same!=state: raise ValueError('Benchmark changed fields outside the execution limits')
    definitions=load_l2_definitions();samples={'legacy':[],'history_limited':[]}
    cases={'legacy':state,'history_limited':extended}
    hashes={name:digest(value) for name,value in cases.items()}
    for index in range(args.iterations):
        order=('legacy','history_limited') if index%2==0 else ('history_limited','legacy')
        for name in order:
            start=time.perf_counter();validate_l2_state(cases[name],definitions,boundary=True)
            samples[name].append(time.perf_counter()-start)
    if any(digest(value)!=hashes[name] for name,value in cases.items()):
        raise ValueError('Validation mutated its input fixture')
    result={'runtime':runtime_info(),'fixture_tick':state['tick'],'history_usage':usage,
            'fixture_sha256':hashes,'test_history_limits':extended['execution_limits']['history_limits'],
            'seconds':samples,'note':'State fixture only; no checkpoint migration or gameplay continuation.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps({name:sum(values)/len(values) for name,values in samples.items()},indent=2))


if __name__=='__main__': main()
