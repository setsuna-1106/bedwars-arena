"""Small deterministic L2 runner/replay demonstration, not a standard match."""
import argparse
import json

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner


LIMITS={'schema_version':1,'purpose':'temporary_test','active_scheduled_tasks':1024,
        'pending_intents':512,'ground_entities':512,'other_entities':128,
        'seen_messages_and_requests':50000,'work_items_per_tick':4096,
        'input_bytes_per_player_per_round':4096,'public_references_per_team':4096,
        'pending_feedback_per_player':1024}


class DemonstrationPolicy:
    name='l2-runner-demonstration'; version='1'

    def __init__(self,player_id): self.player_id=player_id

    def act(self,observation):
        tick=observation['observed_tick']
        if self.player_id=='red_1' and tick==0:
            return [{'request_id':'demo-move','kind':'move','payload':{'x':1,'z':0}}]
        if self.player_id=='green_1' and tick==2:
            raise RuntimeError('deliberate demonstration fault')
        return []


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,help='New directory for the internal trace')
    args=parser.parse_args(); definitions=load_l2_definitions()
    world=L2MatchEngine.create(definitions,seed=41,limits=LIMITS,match_id='l2-runner-demo')
    match=L2MatchBoundary(world,episode_limit_ticks=6,decision_interval=1)
    policies={row['player_id']:DemonstrationPolicy(row['player_id']) for row in definitions.scenario.data['players']}
    runner=L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=3)
    result=runner.run(); path=runner.write_trace(args.output); trace=read_trace(path)
    checked=verify_trace(trace,definitions,from_tick=3)
    print(json.dumps({'summary':result,'replay':checked,
        'fallbacks':[{'tick':round_['observed_tick'],'players':sorted(round_['faults'])}
                     for round_ in trace['rounds'] if round_['faults']],
        'red_1_final_x':match.state['players']['red_1']['life']['spatial']['x'],
        'trace_directory':str(path)},ensure_ascii=False,indent=2))


if __name__=='__main__': main()
