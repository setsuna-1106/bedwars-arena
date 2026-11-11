"""Exercise multiple L2 mechanisms together in a short, non-standard preset."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner


def request(request_id, kind, payload):
    return {'request_id': request_id, 'kind': kind, 'payload': payload}


class JointPolicy:
    """A deterministic test script; act receives only the player's observation."""
    name = 'l2-joint-controlled'
    version = '1'

    def __init__(self, player_id):
        self.player_id = player_id
        self.observations = {}

    def act(self, observation):
        tick = observation['observed_tick']
        if self.player_id in ('red_3', 'blue_1') and tick in (0, 1):
            self.observations[tick] = {'own_team': observation['own_team'],
                                       'feedback': observation['feedback']}
        if tick:
            return []
        actions = {
            'red_1': [request('bed', 'break_bed', {'team_id': 'blue'})],
            'red_2': [request('chest', 'chest_transfer', {'team_id': 'red', 'direction': 'withdraw',
                                                          'item': 'iron', 'quantity': 4})],
            'red_3': [request('upgrade', 'buy_upgrade', {'upgrade': 'sharpened_swords', 'target_level': 1})],
            'green_1': [request('tool', 'buy', {'product': 'pickaxe_1'})],
            'yellow_1': [request('supply', 'buy', {'product': 'golden_apple'})],
        }
        return actions.get(self.player_id, [])


def run(output):
    root = Path(output)
    root.mkdir(parents=True, exist_ok=False)
    definitions = load_l2_definitions()
    bag = {'wooden_sword': 1, 'shears': 1}
    preset = {'source': 'joint-controlled', 'players': {
        'red_1': {'x': 38.5, 'z': -0.5, 'facing_x': 1, 'facing_z': 0, 'held_item': 'shears',
                  'inventory': dict(bag), 'absorption': 4, 'protection_ticks': 0,
                  'effects': [{'kind': 'absorption', 'duration_ticks': 100},
                              {'kind': 'mining_fatigue', 'duration_ticks': 200}]},
        'red_2': {'x': -5, 'z': 46},
        'red_3': {'x': 5, 'z': 46, 'inventory': {**bag, 'diamond': 4}},
        'blue_1': {'x': 3, 'z': 44, 'protection_ticks': 0},
        'green_1': {'x': -5, 'z': -46, 'inventory': {**bag, 'iron': 10}},
        'yellow_1': {'x': -46, 'z': 5, 'inventory': {**bag, 'gold': 3}}},
        'teams': {'red': {'upgrades': {'forge': 1, 'maniac_miner': 1},
                          'trap_queue': [{'trap_type': 'mining_fatigue', 'purchased_by': 'red_1'}]}},
        'generators': {'north_iron': {'next_spawn_at': 2}},
        'containers': {'red': {'iron': 4}},
        'entities': [{'kind': 'arrow', 'player_id': 'green_1', 'x': 0.5, 'z': 0.5,
                      'direction_x': 1, 'direction_z': 0},
                     {'kind': 'tnt', 'player_id': 'yellow_1', 'x': 6, 'z': 0}]}
    world = L2MatchEngine.create(definitions, seed=73, limits=load_formal_l2_limits(),
                                 match_id='l2-joint-controlled', preset=preset)
    policies = {row['player_id']: JointPolicy(row['player_id'])
                for row in definitions.scenario.data['players']}
    runner = L2MatchRunner(L2MatchBoundary(world, episode_limit_ticks=6), policies,
                           soft_timeout_ms=10000, snapshot_interval_ticks=2)
    summary = runner.run()
    trace_dir = runner.write_trace(root / 'trace')
    trace = read_trace(trace_dir)
    full = verify_trace(trace, definitions)
    suffix = verify_trace(trace, definitions, from_tick=2)
    state = runner.match.state
    facts = Counter(event['kind'] for frame in trace['frames'] for event in frame['events'])
    red1 = state['players']['red_1']['life']
    blue1 = state['players']['blue_1']['life']
    red_view = policies['red_3'].observations
    blue_view = policies['blue_1'].observations
    checks = {
        'twelve_seats': len(state['players']) == 12,
        'chest_transfer': state['players']['red_2']['life']['inventory'].get('iron') == 4
                          and not state['containers']['red']['inventory'],
        'team_upgrade': state['teams']['red']['upgrades'].get('sharpened_swords') == 1,
        'tool_purchase': state['players']['green_1']['life']['inventory'].get('pickaxe_1') == 1,
        'supply_purchase': state['players']['yellow_1']['life']['inventory'].get('golden_apple') == 1,
        'trap_and_effect': not state['teams']['red']['trap_queue'] and
                           any(e['effect_type'] == 'mining_fatigue' for e in blue1['effects']),
        'generator_forge': state['generators']['north_iron']['next_spawn_at'] == 18,
        'bed_in_progress': red1['interaction'] is not None and red1['interaction']['kind'] == 'break_bed'
                           and red1['interaction']['progress'] == 5
                           and state['teams']['blue']['bed_state']['status'] == 'present',
        'absorption_and_entities': red1['vitality']['absorption'] == 4 and
                                   {'arrow', 'tnt'} <= {e['kind'] for e in state['entities'].values()},
        'authorized_trap_alarm': red_view[1]['feedback']['trap_alarms'] == [
            {'team_id': 'red', 'trap_type': 'mining_fatigue', 'tick': 1}],
        'team_scoped_observation': blue_view[0]['own_team'] == {'upgrades': {}, 'traps': []}
                                   and red_view[0]['own_team']['traps'] == ['mining_fatigue'],
        'no_policy_faults': not any(row['faults'] for row in trace['rounds'])
                            and not trace['startup_errors'] and not trace['end_errors'],
        'full_replay': full['verified_from_tick'] == 0 and full['checked_ticks'] == 6,
        'suffix_replay': suffix['verified_from_tick'] == 2 and suffix['checked_ticks'] == 4,
        'short_truncation': summary['truncated'] and not summary['terminated'] and summary['result'] is None,
    }
    report = {'kind': 'l2-joint-controlled', 'driver_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
              'preset': preset, 'summary': summary,
              'checks': checks, 'facts': dict(facts), 'full_replay': full, 'suffix_replay': suffix,
              'trace': str(trace_dir.resolve())}
    with (root / 'summary.json').open('x', encoding='utf-8') as target:
        json.dump(report, target, ensure_ascii=False, indent=2, allow_nan=False)
        target.write('\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, help='new directory for the controlled trace')
    args = parser.parse_args()
    report = run(args.output)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if all(report['checks'].values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
