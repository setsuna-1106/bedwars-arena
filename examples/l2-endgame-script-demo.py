"""Run and replay a controlled endgame for the L2 observation-only scripts."""
import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from bedwars_arena.agents.l2_scripts import BedDefender
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner


class Idle:
    name='endgame-controlled-idle';version='1'
    def act(self,observation):return []


def file_sha256(path):
    digest=sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True,help='New output directory')
    args=parser.parse_args();definitions=load_l2_definitions()
    preset={'beds':dict.fromkeys(('red','blue','green','yellow'),False),'players':{
        'red_2':{'x':0.5,'z':0.5,'facing_x':1,'facing_z':0,'protection_ticks':0},
        'blue_1':{'x':6.5,'z':0.5,'health':4,'protection_ticks':0}}}
    world=L2MatchEngine.create(definitions,seed=53,limits=load_formal_l2_limits(),
                                match_id='endgame-script-demo',preset=preset)
    removed=['red_1','red_3','blue_2','blue_3']+[f'{team}_{i}' for team in ('green','yellow') for i in (1,2,3)]
    plan=ChangeSet.from_state(world.state)
    for pid in removed:
        player=deepcopy(world.state['players'][pid])
        player['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
        plan.players[pid]=player
    world.commit(plan)
    match=L2MatchBoundary(world,episode_limit_ticks=80)
    policies={row['player_id']:Idle() for row in definitions.scenario.data['players']}
    policies['red_2']=BedDefender()
    runner=L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=20)
    outcome=runner.run()
    if (not outcome['terminated'] or outcome['truncated'] or outcome['failure'] is not None or
            outcome['result']['reason']!='elimination' or outcome['result']['winner_team_id']!='red'):
        raise ValueError('Controlled endgame did not reach the expected elimination win')
    if any(row['faults'] or row['replacements'] for row in runner.rounds):
        raise ValueError('Controlled endgame encountered a policy fault or replacement')
    args.output.mkdir(parents=True,exist_ok=False)
    trace_dir=runner.write_trace(args.output/'trace');trace_path=trace_dir/'trace.json'
    trace_hash=file_sha256(trace_path);trace=read_trace(trace_dir);replay=verify_trace(trace,definitions)
    if file_sha256(trace_path)!=trace_hash or replay['checked_ticks']!=outcome['tick']:
        raise ValueError('Controlled trace changed or replay was incomplete')
    facts=[event for frame in trace['frames'] for event in frame['events']]
    final_deaths=[{'tick':event['happened_at'],**event['payload']} for event in facts
                  if event['kind']=='player_died' and event['payload']['final']]
    report={'kind':'l2-controlled-endgame-demo','schema_version':1,'runtime':runtime_info(),
            'definitions':definitions.hashes,'episode_limit_ticks':80,'outcome':outcome,
            'preconditions':{'all_beds_destroyed':True,'manually_eliminated_players':removed,
                             'red_2_start':[0.5,0.5],'blue_1_start':[6.5,0.5],
                             'blue_1_health':4,'opponent_policy':'idle'},
            'policy':{'name':policies['red_2'].name,'version':policies['red_2'].version},
            'events':dict(Counter(event['kind'] for event in facts)),'final_deaths':final_deaths,
            'replay':replay,'trace_sha256':trace_hash,
            'note':'Controlled internal setup, not a standard-start match or a strength evaluation.'}
    with (args.output/'summary.json').open('x',encoding='utf-8') as out:
        json.dump(report,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))


if __name__=='__main__':main()
