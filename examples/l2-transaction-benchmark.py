"""Measure detached and private transaction construction on one state fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.core.world_state import runtime_info


def digest(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return sha256(raw).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--iterations',type=int,default=25)
    args=parser.parse_args()
    if args.iterations<1: parser.error('iterations must be positive')
    state=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']['world']['state']
    validate_l2_state(state,load_l2_definitions(),boundary=True)
    before=digest(state); plan=ChangeSet.from_state(state); samples={}; fingerprints={}
    for name,shared in (('detached',False),('private_shared',True)):
        samples[name]=[]
        for _ in range(args.iterations):
            start=time.perf_counter()
            candidate,_=apply_plan(state,plan,budget=state['execution_limits'],validate=lambda _value:None,
                                   _share_unmodified=shared)
            samples[name].append(time.perf_counter()-start)
        fingerprints[name]=digest(candidate)
    if digest(state)!=before or fingerprints['detached']!=fingerprints['private_shared']:
        raise ValueError('Transaction staging changed its input or result')
    result={'runtime':runtime_info(),'fixture_tick':state['tick'],'state_sha256':before,
            'candidate_sha256':fingerprints['detached'],'iterations':args.iterations,'seconds':samples,
            'note':'A validated historical state is only a fixture; no old checkpoint is resumed. '
                   'Validation is excluded from transaction timings.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out: json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
