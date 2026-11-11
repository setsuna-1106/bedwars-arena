"""Measure an L2 feedback window using a saved state only as a fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time

from bedwars_arena.core.geometry_work import geometry_work
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.time import MAX_SAFE_INTEGER
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import _feedback_context


def _json_default(value):
    if isinstance(value,set):return sorted(value)
    raise TypeError(f'Unsupported benchmark value: {type(value).__name__}')


def digest(value):
    encoded=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),
                       allow_nan=False,default=_json_default).encode()
    return sha256(encoded).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True,help='Historical Runner checkpoint used as a state fixture')
    parser.add_argument('--output',required=True,help='New JSON result')
    parser.add_argument('--iterations',type=int,default=20)
    args=parser.parse_args()
    if args.iterations<1:parser.error('iterations must be positive')
    state=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']['world']['state']
    before=digest(state);validate_l2_state(state,load_l2_definitions(),boundary=True)
    round_id='benchmark-round'
    while round_id in state['execution']['round_history']:round_id+='-x'
    with geometry_work(MAX_SAFE_INTEGER,revision=3) as work:
        context=_feedback_context(state,round_id)
    samples=[]
    for _ in range(args.iterations):
        start=time.perf_counter();current=_feedback_context(state,round_id)
        samples.append(time.perf_counter()-start)
        if current!=context:raise ValueError('Feedback window changed between samples')
    if digest(state)!=before:raise ValueError('Feedback collection mutated the state fixture')
    result={'runtime':runtime_info(),'fixture_tick':state['tick'],'state_sha256':before,
            'context_sha256':digest(context),'work':work.report(),
            'iterations':args.iterations,'seconds':samples,
            'note':'Historical state is a validated input fixture, not a migrated checkpoint.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
