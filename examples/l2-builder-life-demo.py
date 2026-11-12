"""Compare a builder's first action after a real death and respawn.

The bridge and prior progress are deliberately preset for this diagnostic;
this is not a standard opening and must not be counted in the 24-game matrix.
"""
import argparse
import json
from pathlib import Path

from bedwars_arena.agents.l2_scripts import EconomyBuilder
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner


class Idle:
    name='builder-demo-idle'; version='1'
    def act(self, observation): return []


class AttackOnce:
    name='builder-demo-attack-once'; version='1'
    def act(self, observation):
        if observation['observed_tick']==0:
            return [{'request_id':'attack-once','kind':'attack','payload':{}}]
        if observation['observed_tick']==1:
            return [{'request_id':'stop-attack','kind':'cancel','payload':{'channel':'interaction'}},
                    {'request_id':'leave','kind':'move','payload':{'x':1,'z':0}}]
        return []


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--limits',required=True,type=Path)
    parser.add_argument('--ticks',type=int,default=160)
    args=parser.parse_args()
    limits=json.loads(args.limits.read_text(encoding='utf-8'))
    if limits.get('purpose')!='temporary_test':
        parser.error('This preset diagnostic requires temporary_test limits')
    if args.ticks<=61: parser.error('This diagnostic must extend beyond the respawn boundary')
    args.output.mkdir(parents=True,exist_ok=False)
    definitions=load_l2_definitions()
    bag={'wooden_sword':1,'shears':1,'iron':8}
    preset={'ground_items':[{'item_key':'iron','quantity':8,'x':0,'z':51.2}],'players':{
        'red_1':{'x':5,'z':46,'health':4,'inventory':bag,'protection_ticks':0},
        'blue_1':{'x':5,'z':47,'facing_x':0,'facing_z':-1,'protection_ticks':0}}}
    world=L2MatchEngine.create(definitions,seed=53,limits=limits,match_id='builder-life-demo',preset=preset)
    plan=ChangeSet.from_state(world.state)
    for index in range(27):
        plan.terrain[f'3,-1,{35-index}']={'instance_id':plan.allocate(),'kind':'wool'}
    world.commit(plan)
    match=L2MatchBoundary(world,episode_limit_ticks=args.ticks)
    policies={player['player_id']:Idle() for player in definitions.scenario.data['players']}
    builder=EconomyBuilder(builder_id='red_1');builder.life_index=1;builder.bridge_index=27
    policies['red_1']=builder;policies['blue_1']=AttackOnce()
    runner=L2MatchRunner(match,policies,soft_timeout_ms=10000);game=runner.run();trace=runner.trace()
    replay=verify_trace(trace,definitions)
    events=[event for frame in trace['frames'] for event in frame['events']]
    death=next(event['happened_at'] for event in events
               if event['kind']=='player_died' and event['payload']['player_id']=='red_1')
    respawn=next(event['happened_at'] for event in events
                 if event['kind']=='player_respawned' and event['payload']['player_id']=='red_1')
    record=next(row for row in trace['rounds'] if row['observed_tick']==respawn)
    packet=next(json.loads(item['json']) for item in record['batch']
                if json.loads(item['json'])['player_id']=='red_1')
    purchases=[{'tick':event['happened_at'],'product':event['payload']['product']}
               for event in events if event['kind']=='item_purchased' and
               event['payload']['player_id']=='red_1' and event['happened_at']>respawn]
    runner.write_trace(args.output/'trace')
    report={'kind':'l2-builder-life-diagnostic','runtime':runtime_info(),'builder_version':builder.version,
            'death_tick':death,'respawn_tick':respawn,'first_requests_after_respawn':packet['requests'],
            'purchases_after_respawn':purchases,
            'final_bridge_index':builder.bridge_index,'game':game,'replay':replay,
            'policy_faults':sum(len(row['faults']) for row in trace['rounds']),
            'replacement_packets':sum(len(row['replacements']) for row in trace['rounds']),
            'note':'Preset bridge and initial session progress; not a standard matrix case.'}
    with (args.output/'summary.json').open('x',encoding='utf-8') as output:
        json.dump(report,output,ensure_ascii=False,indent=2,allow_nan=False);output.write('\n')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
