"""Measure round intake on a validated historical state used only as a fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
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
    definitions=load_l2_definitions();validate_l2_state(state,definitions,boundary=True)
    tick=state['tick'];round_id=f'benchmark-round-{tick}'
    if round_id in state['execution']['round_history']: raise ValueError('Fixture round ID already exists')
    packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':round_id,
              'observed_tick':tick,'life_index':player['life_index'],'requests':[]}
             for pid,player in state['players'].items() if player['life']['kind']=='alive']
    samples=[];hashes=[]
    for _ in range(args.iterations):
        world=L2MatchEngine(definitions,state)
        start=time.perf_counter();world.open_round(round_id)
        receipts=world.receive_actions_batch(packets);world.seal_round()
        samples.append(time.perf_counter()-start);hashes.append(digest({'state':world.state,'receipts':receipts}))
    if len(set(hashes))!=1: raise ValueError('Round fixture produced different outcomes')
    result={'runtime':runtime_info(),'fixture_tick':tick,'state_sha256':digest(state),'players':len(packets),
            'result_sha256':hashes[0],'iterations':args.iterations,'seconds':samples,
            'note':'Historical state is a validated round fixture, not a migrated checkpoint.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
