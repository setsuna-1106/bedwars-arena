"""Run a reproducible S3 subset scenario, not a full L2 match."""
import argparse
import json
from pathlib import Path

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_s3_engine import L2S3Engine
from bedwars_arena.core.world_state import runtime_info


LIMITS={'schema_version':1,'purpose':'temporary_test','active_scheduled_tasks':1024,
        'pending_intents':512,'ground_entities':512,'other_entities':128,
        'seen_messages_and_requests':50000,'work_items_per_tick':4096,
        'input_bytes_per_player_per_round':4096,'public_references_per_team':4096,
        'pending_feedback_per_player':1024}


def submit(world,round_id,request):
    state=world.state; world.open_round(round_id)
    packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
              'decision_round_id':round_id,'observed_tick':state['tick'],'life_index':player['life_index'],
              'requests':[request] if pid=='red_1' and request else []}
             for pid,player in state['players'].items() if player['life']['kind']=='alive']
    world.receive_actions_batch(packets); world.seal_round()


def checkpoint(world):
    state=world.state; life=state['players']['blue_1']['life']
    return {'tick':state['tick'],'health':life['vitality']['health'],
            'next_regeneration_tick':life['regeneration']['next_trigger_at'],
            'events':[{'kind':fact['kind'],'phase':fact['phase']} for fact in world.last_facts
                      if fact['kind'] in ('natural_heal','melee_hit')]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True,help='new JSON output path')
    args=parser.parse_args()
    if args.output.exists(): raise SystemExit('Output already exists; select a new path')
    definitions=load_l2_definitions()
    preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':0},
                       'blue_1':{'x':1,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0,'health':14}}}
    world=L2S3Engine.create(definitions,seed=41,limits=LIMITS,match_id='s3-controlled',preset=preset)
    entries=[]
    for _ in range(99):
        world.step()
        if world.state['tick']==80: entries.append(checkpoint(world))
    submit(world,'r99',{'request_id':'attack1','kind':'attack','payload':{}}); world.step(); entries.append(checkpoint(world))
    submit(world,'r100',{'request_id':'cancel','kind':'cancel','payload':{'channel':'interaction'}})
    for _ in range(79): world.step()
    entries.append(checkpoint(world))
    submit(world,'r179',{'request_id':'attack2','kind':'attack','payload':{}}); world.step(); entries.append(checkpoint(world))
    restored=L2S3Engine.restore(world.snapshot(),definitions)
    original_next=world.step(); restored_next=restored.step()
    report={'scope':'restricted S3 engine; not a complete L2 match','seed':41,'runtime':runtime_info(),
            'definitions':definitions.hashes,'execution_limits':LIMITS,'initial_blue_health':14,
            'checkpoints':entries,'recovery_after_tick_180_identical':original_next==restored_next and world.last_facts==restored.last_facts}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
