"""Export a short, intentionally preset L2 replay for local visual inspection."""
import argparse
import json

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_viewer import export_l2_viewer
from bedwars_arena.runner.l2_match import L2MatchRunner


LIMITS={'schema_version':1,'purpose':'temporary_test','active_scheduled_tasks':1024,
        'pending_intents':512,'ground_entities':512,'other_entities':128,
        'seen_messages_and_requests':50000,'work_items_per_tick':4096,
        'input_bytes_per_player_per_round':4096,'public_references_per_team':4096,
        'pending_feedback_per_player':1024}


class ShowcasePolicy:
    name='l2-viewer-showcase'; version='1'
    def __init__(self,pid): self.pid=pid
    def act(self,observation):
        tick=observation['observed_tick']
        if self.pid=='red_1' and tick==0:
            return [{'request_id':'showcase-turn','kind':'turn','payload':{'x':1,'z':0}}]
        if self.pid=='green_1' and tick==2: raise RuntimeError('deliberate showcase fallback')
        return []


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,help='New directory for the diagnostic trace')
    args=parser.parse_args(); definitions=load_l2_definitions()
    preset={'players':{'red_1':{'x':-5,'z':46},'red_2':{'x':0,'z':2},
                       'blue_1':{'x':4,'z':3,'effects':[{'kind':'invisibility','duration_ticks':100}]}},
            'entities':[{'kind':'arrow','player_id':'blue_1','x':0,'z':3,'direction_x':1,'direction_z':0},
                        {'kind':'tnt','player_id':'green_1','x':3,'z':3}],
            'ground_items':[{'item_key':'iron','quantity':3,'x':5,'z':3}],
            'containers':{'red':{'iron':7}}}
    world=L2MatchEngine.create(definitions,seed=72,limits=LIMITS,match_id='l2-viewer-showcase',preset=preset)
    plan=ChangeSet.from_state(world.state)
    for x,kind in ((1,'wool'),(2,'wood'),(3,'end_stone')):
        plan.terrain[f'{x},0,5']={'instance_id':plan.allocate(),'kind':kind}
    world.commit(plan)
    match=L2MatchBoundary(world,episode_limit_ticks=12)
    policies={row['player_id']:ShowcasePolicy(row['player_id']) for row in definitions.scenario.data['players']}
    runner=L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=3)
    result=runner.run(); directory=runner.write_trace(args.output)
    html=export_l2_viewer(directory,directory/'viewer.html')
    print(json.dumps({'kind':'preset-visual-showcase','summary':result,'html':str(html.resolve()),
                      'note':'Internal diagnostic data, not a standard match.'},ensure_ascii=False,indent=2))


if __name__=='__main__': main()
