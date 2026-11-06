"""Compare L2 visibility on a saved state fixture, without restoring its match."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_visibility import L2Visibility


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--iterations',type=int,default=3)
    args=parser.parse_args()
    if args.iterations<1: parser.error('iterations must be positive')
    state=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']['world']['state']
    definitions=load_l2_definitions();samples=[]
    for _ in range(args.iterations):
        start=time.perf_counter();visibility=L2Visibility(state,definitions);teams={}
        for team in definitions.map.data['teams']:
            team_id=team['team_id']
            teams[team_id]={'cells':visibility.cells(team_id),
                            'objects':[(point,entity['entity_id']) for point,entity in visibility.objects(team_id)],
                            'instances':visibility.dynamic_instances(team_id)}
        payload=json.dumps(teams,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
        samples.append({'seconds':time.perf_counter()-start,'output_sha256':sha256(payload).hexdigest()})
    state_bytes=json.dumps(state,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    result={'runtime':runtime_info(),'definitions':definitions.hashes,'fixture_sha256':sha256(state_bytes).hexdigest(),
            'fixture_tick':state['tick'],'entities':len(state['entities']),
            'samples':samples,'note':'State fixture only; no checkpoint migration or gameplay continuation.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,indent=2,allow_nan=False)
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
