"""Create and restore an L2 S1 boundary; this does not advance a game tick."""
import argparse
import json
from pathlib import Path

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import L2Boundary
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary


LIMITS = {'schema_version':1, 'purpose':'temporary_test', 'active_scheduled_tasks':512,
          'pending_intents':512, 'ground_entities':128, 'other_entities':128,
          'seen_messages_and_requests':50000, 'work_items_per_tick':2048,
          'input_bytes_per_player_per_round':4096, 'public_references_per_team':4096,
          'pending_feedback_per_player':1024}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True,help='new private diagnostic snapshot JSON')
    args = parser.parse_args()
    definitions = load_l2_definitions()
    world = L2Boundary.create(definitions,seed=101,match_id='l2-s1-example',limits=LIMITS)
    match = L2MatchBoundary(world,episode_limit_ticks=200)
    match.open_round('round-0')
    observations = {pid:match.observe(pid) for pid in match.state['players']}
    packets = [{'protocol_version':1,'match_id':'l2-s1-example','player_id':pid,
                'decision_round_id':'round-0','observed_tick':0,'life_index':1,'requests':[]}
               for pid in match.state['players']]
    match.receive_actions_batch(packets); match.seal_round()
    snapshot = match.snapshot()
    restored = L2MatchBoundary.restore(snapshot,definitions)
    if any(restored.observe(pid) != value for pid,value in observations.items()):
        raise ValueError('Restored player observation mismatch')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8') as target:
        json.dump(snapshot,target,ensure_ascii=False,sort_keys=True,allow_nan=False)
        target.write('\n')
    print(json.dumps({'tick':match.state['tick'],'players':len(observations),
                      'teams':len(match.state['teams']),'generators':len(match.state['generators']),
                      'visible_cells':{pid:len(view['visible_cells']) for pid,view in observations.items()},
                      'sealed':True,'observations_restored':True,
                      'simulation_available':False,'snapshot':str(args.output.resolve())},indent=2))


if __name__ == '__main__': main()
