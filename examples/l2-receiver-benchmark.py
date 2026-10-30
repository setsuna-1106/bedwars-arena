"""Compare L2 intake copy strategies on a saved, explicitly validated state fixture."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import time

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.interfaces import l2_actions
from bedwars_arena.interfaces.receiver import receive


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True,help='Runner checkpoint containing a historical state fixture')
    parser.add_argument('--output',required=True,help='New JSON result')
    parser.add_argument('--iterations',type=int,default=20)
    args=parser.parse_args()
    if args.iterations<1: parser.error('iterations must be positive')
    data=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))
    state=deepcopy(data['match']['world']['state']);tick=state['tick'];execution=state['execution']
    if execution['pending_requests']: raise ValueError('Fixture has pending requests')
    round_id=f'benchmark-{tick}'
    if round_id in execution['round_history']: raise ValueError('Fixture round ID already exists')
    execution['round']={'id':round_id,'observed_tick':tick,'sealed':False,'submitted':[]}
    execution['round_history'][round_id]=tick;definitions=load_l2_definitions()
    validate_l2_state(state,definitions,boundary=True)
    packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':round_id,
              'observed_tick':tick,'life_index':player['life_index'],'requests':[]}
             for pid,player in state['players'].items() if player['life']['kind']=='alive']
    original=deepcopy(state);outcomes=[];times=[]
    for share in (False,True):
        start=time.perf_counter();last=None
        for _ in range(args.iterations):
            candidate=state;replies=[]
            for packet in packets:
                candidate,reply=receive(candidate,definitions,packet,action_spec=l2_actions,
                    max_bytes=state['execution_limits']['input_bytes_per_player_per_round'],_share_unmodified=share)
                replies.append(reply)
            last=(candidate,replies)
        times.append(time.perf_counter()-start);outcomes.append(last)
    if state!=original or outcomes[0]!=outcomes[1]: raise ValueError('Intake copy strategies changed behavior')
    result={'fixture_tick':tick,'players':len(packets),'iterations':args.iterations,
            'request_records':sum(len(records) for records in execution['request_records'].values()),
            'seen_messages':len(execution['seen_messages']),
            'full_copy_seconds':round(times[0],4),'shared_copy_seconds':round(times[1],4),
            'identical':True,'note':'Historical state used only as a validated intake fixture; no checkpoint migration.'}
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
