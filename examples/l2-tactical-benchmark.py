"""Compare the L2 tactical raider with the tool raider in short simulations."""

import argparse
from collections import Counter
from copy import deepcopy
from hashlib import file_digest
import json
from pathlib import Path

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.agents.l2_tactical import TacticalRaider
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner


FOCUS = 'red_3'
OPPONENT = 'blue_2'
# Focus x, first opponent x, focus HP and external tick limit. Both are at z=0.5.
CONTROLLED_CASES = {
    'edge': (8.55, 6.55, 20, 60),
    'retreat': (0.5, -2.15, 4, 24),
    'open': (1.75, -0.75, 20, 60),
    'target-choice': (0.5, 2.5, 20, 12),
}


def setup_match(definitions, seed, case):
    limits = load_formal_l2_limits()
    preset = None
    limit = 8
    if case in CONTROLLED_CASES:
        focus_x, opponent_x, focus_hp, limit = CONTROLLED_CASES[case]
        facing = 1 if focus_x < opponent_x else -1
        preset = {
            'source': f'tactical-benchmark-{case}',
            'beds': {team['team_id']: False for team in definitions.map.data['teams']},
            'players': {
                FOCUS: {'x': focus_x, 'z': 0.5, 'facing_x': facing, 'facing_z': 0,
                        'health': focus_hp, 'protection_ticks': 0},
                OPPONENT: {'x': opponent_x, 'z': 0.5, 'facing_x': -facing, 'facing_z': 0,
                           'protection_ticks': 0},
            },
        }
        if case == 'target-choice':
            preset['players']['green_2'] = {'x': 0.5, 'z': -1.8, 'facing_x': 0, 'facing_z': 1,
                                            'health': 4, 'protection_ticks': 0}
    world = L2MatchEngine.create(definitions, seed=seed, limits=limits,
                                 match_id=f'tactical-benchmark-{case}', preset=preset)
    removed = []
    if preset is not None:
        state = world.state
        plan = ChangeSet.from_state(state)
        for player_id, player in state['players'].items():
            if player_id in preset['players']:
                continue
            removed.append(player_id)
            player = deepcopy(player)
            player['life'] = {'kind': 'eliminated', 'eliminated_at': 0, 'reason': 'final_death'}
            plan.players[player_id] = player
        world.commit(plan)
    boundary = L2MatchBoundary(world, episode_limit_ticks=limit)
    return boundary, {'preset': preset, 'eliminated_before_start': removed, 'tick_limit': limit}


def run_case(definitions, boundary, output, *, tactical):
    policies = make_l2_script_policies(definitions)
    if tactical:
        policies[FOCUS] = TacticalRaider(builder_id=policies[FOCUS].builder_id)
    runner = L2MatchRunner(boundary, policies, soft_timeout_ms=10000)
    outcome = runner.run()
    path = runner.write_trace(output)
    trace = read_trace(path)
    replay = verify_trace(trace, definitions)
    faults = sum(len(row['faults']) for row in trace['rounds'])
    replacements = sum(len(row['replacements']) for row in trace['rounds'])
    if (outcome['failure'] is not None or faults or replacements or
            trace['startup_errors'] or trace['end_errors'] or
            replay['verified_from_tick'] != 0 or replay['checked_ticks'] != outcome['tick']):
        raise ValueError(f'Simulation or replay failed for {output}')

    facts = [event for frame in trace['frames'] for event in frame['events']]
    hits = [event['payload'] for event in facts if event['kind'] == 'melee_hit']
    initial = trace['initial_snapshot']['world']['state']['players']
    final = trace['final_snapshot']['world']['state']['players']
    players = {}
    for player_id, player in initial.items():
        if player['life']['kind'] != 'alive':
            continue
        life = final[player_id]['life']
        players[player_id] = {
            'life': life['kind'],
            'health': life['vitality']['health'] if life['kind'] == 'alive' else None,
            'melee_hits': sum(hit['player_id'] == player_id for hit in hits),
            'damage_dealt': sum(hit['health_damage'] + hit['absorption_damage'] for hit in hits
                                if hit['player_id'] == player_id),
            'damage_received': sum(hit['health_damage'] + hit['absorption_damage'] for hit in hits
                                    if hit['target_player_id'] == player_id),
        }
    trace_file = path / 'trace.json'
    with trace_file.open('rb') as source:
        trace_hash = file_digest(source, 'sha256').hexdigest()
    report = {
        'outcome': outcome, 'policies': runner.identities, 'players': players,
        'events': dict(Counter(event['kind'] for event in facts)),
        'deaths': [{'tick': event['happened_at'], **event['payload']} for event in facts
                   if event['kind'] == 'player_died'],
        'faults': faults, 'replacements': replacements, 'replay': replay,
        'trace': str(trace_file), 'trace_sha256': trace_hash,
    }
    return report, trace['initial_snapshot']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='New directory for traces and report')
    parser.add_argument('--seed', type=int, default=53)
    parser.add_argument('--case', choices=('all', *CONTROLLED_CASES, 'opening'), default='all')
    args = parser.parse_args()
    definitions = load_l2_definitions()
    args.output.mkdir(parents=True, exist_ok=False)
    cases = (*CONTROLLED_CASES, 'opening') if args.case == 'all' else (args.case,)
    results = {}
    for case in cases:
        variants = ('baseline', 'tactical') if case in CONTROLLED_CASES else ('tactical',)
        initial = None
        comparisons = {}
        for variant in variants:
            print(f'{case} / {variant}', flush=True)
            boundary, setup = setup_match(definitions, args.seed, case)
            report, snapshot = run_case(definitions, boundary, args.output / case / variant,
                                        tactical=variant == 'tactical')
            if initial is not None and snapshot != initial:
                raise ValueError(f'Paired initial boundaries differ for {case}')
            initial = snapshot
            comparisons[variant] = report
        results[case] = {'setup': setup, 'runs': comparisons}
    report_path = args.output / 'report.json'
    report_path.write_text(json.dumps({
        'kind': 'l2-tactical-benchmark', 'seed': args.seed, 'runtime': runtime_info(),
        'definitions': definitions.hashes, 'focus_player_id': FOCUS, 'cases': results,
    }, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
    print(report_path)


if __name__ == '__main__':
    main()
