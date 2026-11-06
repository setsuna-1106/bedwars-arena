"""Compare temporary history-only and live-state L2 limits on a state fixture."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import time

from bedwars_arena.core.l2_capacity import (_bytes, execution_active_usage, execution_history_usage,
                                            pending_feedback_utf8_sizes)
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.world_state import runtime_info


def digest(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')
    return sha256(raw).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--iterations',type=int,default=10)
    args=parser.parse_args()
    if args.iterations<1: parser.error('iterations must be positive')
    saved=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']
    state=saved['world']['state'];base=deepcopy(state['execution_limits'])
    if base['schema_version']!=1: raise ValueError('Expected legacy temporary limits')
    history=execution_history_usage(state['execution']);active=execution_active_usage(state)
    feedback=pending_feedback_utf8_sizes(state)
    refs={team:_bytes(value) for team,value in saved['public_references']['teams'].items()}
    legacy=deepcopy(state);legacy['execution_limits']={**base,'schema_version':2,
        'history_limits':{name:{metric:2*value+1 for metric,value in values.items()}
                          for name,values in history.items()}}
    extended=deepcopy(state);extended['execution_limits']={**legacy['execution_limits'],'schema_version':3,
        'active_limits':{name:{metric:2*value+1 for metric,value in values.items()}
                         for name,values in active.items() if name!='ground_units'},
        'ground_units':2*active['ground_units']+1,
        'public_reference_bytes_per_team':2*max(refs.values())+1,
        'pending_feedback_bytes_per_player':2*max(feedback.values())+1}
    same=deepcopy(extended);same['execution_limits']=legacy['execution_limits']
    if same!=legacy: raise ValueError('Benchmark changed fields outside execution limits')
    definitions=load_l2_definitions();cases={'history_only':legacy,'active_limited':extended}
    hashes={name:digest(value) for name,value in cases.items()};samples={name:[] for name in cases}
    for index in range(args.iterations):
        order=('history_only','active_limited') if index%2==0 else ('active_limited','history_only')
        for name in order:
            start=time.perf_counter();validate_l2_state(cases[name],definitions,boundary=True)
            samples[name].append(time.perf_counter()-start)
    if any(digest(value)!=hashes[name] for name,value in cases.items()):
        raise ValueError('Validation mutated its input fixture')
    result={'runtime':runtime_info(),'fixture_tick':state['tick'],'fixture_sha256':hashes,
            'history_usage':history,'active_usage':active,'feedback_bytes':feedback,'reference_bytes':refs,
            'test_limits':extended['execution_limits'],'seconds':samples,
            'note':'State fixture only; no checkpoint migration or gameplay continuation.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps({name:sum(values)/len(values) for name,values in samples.items()},indent=2))


if __name__=='__main__': main()
