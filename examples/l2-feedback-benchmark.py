"""Compare twelve-player feedback on a validated historical state fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces import l2_observations


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True,help='Historical Runner checkpoint used as a state fixture')
    parser.add_argument('--output',required=True,help='New JSON result')
    parser.add_argument('--iterations',type=int,default=10)
    args=parser.parse_args()
    if args.iterations<1: parser.error('iterations must be positive')
    state=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']['world']['state']
    validate_l2_state(state,load_l2_definitions(),boundary=True)
    round_id=f"benchmark-next-{state['tick']}"
    if round_id in state['execution']['round_history']: raise ValueError('Fixture round ID already exists')
    samples=[];output=None
    for _ in range(args.iterations):
        start=time.perf_counter()
        context_factory=getattr(l2_observations,'_feedback_context',None)
        context=None if context_factory is None else context_factory(state,round_id)
        output={pid:(l2_observations._feedback(state,pid,round_id) if context is None else
                     l2_observations._feedback(state,pid,round_id,context=context)) for pid in state['players']}
        samples.append(time.perf_counter()-start)
    encoded=json.dumps(output,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    result={'runtime':runtime_info(),'fixture_tick':state['tick'],'players':len(output),
            'seen_messages':len(state['execution']['seen_messages']),'iterations':args.iterations,
            'feedback_sha256':sha256(encoded).hexdigest(),'seconds':samples,
            'note':'Historical state is a validated feedback fixture, not a migrated checkpoint.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
