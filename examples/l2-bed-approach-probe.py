"""Inspect raiders' authorized observations at indexed standard-game boundaries.

The input must already have passed the single-trial audit. This does not replay
the game or submit actions, and sampled positions are not continuous minima.
Run with the exact runtime recorded in the audit.
"""
import argparse
from hashlib import sha256
import json
import math
import mmap
from pathlib import Path

from bedwars_arena.agents.l2_scripts import _sight, _visible_route
from bedwars_arena.core.geometry import AABB, Vec2, distance_to_aabb
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import _hash


DIRECTIONS = ('north', 'east', 'south', 'west')


def file_sha256(path):
    digest = sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def json_at(data, start, *, max_bytes=128000000):
    """Decode one value without loading the whole multi-hundred-MB trace."""
    if not 0 <= start < len(data):
        raise ValueError('Invalid trace offset')
    size = min(1024 * 1024, len(data) - start)
    decoder = json.JSONDecoder()
    while True:
        raw = data[start:start + size]
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError as error:
            if (error.reason != 'unexpected end of data' or error.end != len(raw) or
                    start + size >= len(data)):
                raise ValueError('Invalid trace encoding') from error
            text = raw[:error.start].decode('utf-8')
        try:
            return decoder.raw_decode(text)[0]
        except json.JSONDecodeError as error:
            if size >= max_bytes or start + size >= len(data):
                raise ValueError('Trace value is incomplete or exceeds the probe limit') from error
            size = min(size * 2, max_bytes, len(data) - start)


def indexed_boundary(data, tick, snapshots_start, rounds_start):
    marker = f'"frame_cursor":{tick},"round_cursor":{tick},"snapshot":'.encode()
    index = data.find(marker, snapshots_start)
    if index < 0:
        raise ValueError(f'No indexed decision boundary at tick {tick}')
    snapshot = json_at(data, index + len(marker))
    if snapshot['world']['state']['tick'] != tick:
        raise ValueError('Indexed snapshot tick does not match')
    marker = f'"observed_tick":{tick},'.encode()
    index = data.find(marker, rounds_start, snapshots_start)
    if index < 0:
        raise ValueError(f'No recorded decision round at tick {tick}')
    start = data.rfind(b'{"batch":', rounds_start, index)
    record = json_at(data, start)
    if record['observed_tick'] != tick:
        raise ValueError('Recorded decision round does not match')
    return snapshot, record


def raider_sample(observation, requests, player_id, tick):
    me = next(player for player in observation['teammates'] if player['player_id'] == player_id)
    row = {'tick': tick, 'player': player_id, 'team': observation['team_id'], 'life': me['life']}
    if not observation['action_required']:
        return row
    position = Vec2(me['position']['x'], me['position']['z'])
    teams = observation['static_map']['teams']
    own = next(team for team in teams if team['team_id'] == observation['team_id'])
    public = {team['team_id']: team for team in observation['teams']}
    direction = DIRECTIONS.index(own['direction'])
    target = next((team for offset in range(1, 4) for team in teams
                   if team['direction'] == DIRECTIONS[(direction + offset) % 4]
                   and public[team['team_id']]['bed_status'] == 'present'), None)
    bed = (target['bed']['x'] + 0.5, target['bed']['z'] + 0.5) if target else None
    physics = observation['rules']['physics']
    visible = []
    for enemy in observation['visible_enemies']:
        point = Vec2(enemy['position']['x'], enemy['position']['z'])
        box = AABB.centered(point, physics['player_width'], physics['player_depth'])
        distance = distance_to_aabb(position, box)
        attackable = distance <= observation['rules']['combat']['range_blocks'] and _sight(observation, position, point)
        visible.append({'player': enemy['player_id'], 'team': enemy['team_id'],
                        'distance': round(distance, 3), 'health': enemy['health'], 'in_combat_range': attackable})
    visible.sort(key=lambda enemy: (enemy['distance'], enemy['player']))
    route = _visible_route(observation, me['position'], bed) if bed else None
    row.update({'health': me['health'], 'target': target['team_id'] if target else None,
                'target_distance': round(math.hypot(position.x - bed[0], position.z - bed[1]), 3) if bed else None,
                'visible_enemies': visible, 'visible_route_first_step': route,
                'current_cell': (math.floor(position.x), math.floor(position.z)),
                'request_kinds': [request.get('kind') for request in requests if isinstance(request, dict)]})
    return row


def probe(trace_path, audit, metadata, ticks):
    if not isinstance(audit, dict) or not isinstance(metadata, dict):
        raise ValueError('A passed trial audit and its exact runtime are required')
    game = audit.get('game')
    replay = audit.get('replay')
    if (not isinstance(game, dict) or not isinstance(replay, dict) or
            audit.get('kind') != 'bedwars-l2-single-trial-audit' or audit.get('standard_trial_passed') is not True or
            audit.get('runtime') != runtime_info() or metadata.get('runtime') != runtime_info() or
            metadata.get('kind') != 'standard-trial' or metadata.get('episode_limit_ticks') != 20000 or
            game.get('start_tick') != 0 or game.get('terminated') is not True or
            game.get('truncated') is not False or game.get('failure') is not None or
            replay.get('verified_from_tick') != 0 or replay.get('checked_ticks') != game.get('tick') or
            replay.get('final_tick') != game.get('tick') or replay.get('terminated') is not True or
            replay.get('truncated') is not False):
        raise ValueError('A passed trial audit and its exact runtime are required')
    if (not ticks or len(ticks) != len(set(ticks)) or
            any(type(tick) is not int or tick < 0 or tick >= audit['game']['tick'] for tick in ticks)):
        raise ValueError('Choose distinct, nonnegative ticks before the completed boundary')
    before = file_sha256(trace_path)
    if before != audit['trace_sha256_at_audit']:
        raise ValueError('Trace does not match the trial audit')
    definitions = load_l2_definitions()
    if metadata.get('definitions') != definitions.hashes:
        raise ValueError('Metadata definitions do not match the runtime')
    roster = [player['player_id'] for player in definitions.scenario.data['players']]
    identities = metadata['policies']
    raiders = [pid for pid in roster if identities[pid]['name'] == 'l2-tool-raider']
    player_teams = {player['player_id']: player['team_id'] for player in definitions.scenario.data['players']}
    teams = {team['team_id'] for team in definitions.map.data['teams']}
    if (len(raiders) != 4 or {player_teams[pid] for pid in raiders} != teams or
            any(identities[pid]['version'] not in ('1.0', '1.1') for pid in raiders)):
        raise ValueError('Expected the recorded 1.0 or 1.1 raider scripts')
    rows = []
    with trace_path.open('rb') as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
        snapshots_start = data.find(b',"snapshots":[')
        rounds_start = data.find(b',"rounds":[')
        if not 0 <= rounds_start < snapshots_start:
            raise ValueError('Unsupported trace ordering')
        policies_marker = b',"policies":'
        policies_start = data.find(policies_marker, 0, rounds_start)
        if policies_start < 0 or json_at(data, policies_start + len(policies_marker)) != identities:
            raise ValueError('Metadata policy identities do not match the trace')
        summary_marker = b',"summary":'
        summary_start = data.rfind(summary_marker, snapshots_start)
        if summary_start < 0 or json_at(data, summary_start + len(summary_marker)) != game:
            raise ValueError('Trial audit game does not match the trace')
        for tick in sorted(ticks):
            snapshot, record = indexed_boundary(data, tick, snapshots_start, rounds_start)
            state = snapshot['world']['state']
            if (state['match_id'] != game['match_id'] or
                    int(state['execution']['rng_seed_hex'], 16) != metadata['seed'] or
                    snapshot['episode'] != {'start_tick': 0, 'limit_ticks': 20000, 'decision_interval': 1}):
                raise ValueError('Snapshot belongs to a different match')
            match = L2MatchBoundary.restore(snapshot, definitions, world_type=L2MatchEngine)
            match.open_round(record['round_id'])
            observations = {pid: match.observe(pid) for pid in roster}
            if {pid: _hash(obs) for pid, obs in observations.items()} != record['observation_sha256']:
                raise ValueError(f'Observation hashes differ at tick {tick}')
            packets = {}
            for encoded in record['batch']:
                if set(encoded) != {'json'}:
                    raise ValueError('The recorded packet is not comparable')
                packet = json.loads(encoded['json'])
                packets[packet['player_id']] = packet['requests']
            rows.extend(raider_sample(observations[pid], packets.get(pid, []), pid, tick) for pid in raiders)
    if file_sha256(trace_path) != before:
        raise ValueError('Trace changed during the probe')
    summary = []
    for pid in raiders:
        active = [row for row in rows if row['player'] == pid and row['life'] == 'alive']
        with_target = [row for row in active if row['target_distance'] is not None]
        nearest = min(with_target, key=lambda row: row['target_distance']) if with_target else None
        summary.append({'player': pid, 'alive_samples': len(active),
                        'nearest_target_tick': nearest['tick'] if nearest else None,
                        'nearest_sampled_target_distance': nearest['target_distance'] if nearest else None,
                        'visible_enemy_samples': sum(bool(row['visible_enemies']) for row in active),
                        'combat_range_samples': sum(any(enemy['in_combat_range'] for enemy in row['visible_enemies'])
                                                    for row in active)})
    return {'kind': 'bedwars-l2-sampled-bed-approach-probe', 'schema_version': 1,
            'trace_sha256': before, 'runtime': runtime_info(), 'sample_ticks': sorted(ticks),
            'observation_hashes_verified': len(ticks) * len(roster), 'summary': summary, 'samples': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', type=Path)
    parser.add_argument('--audit', type=Path, required=True)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--ticks', nargs='+', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        audit = json.loads(args.audit.read_text(encoding='utf-8'))
        metadata = json.loads(args.metadata.read_text(encoding='utf-8'))
        result = probe(args.trace, audit, metadata, args.ticks)
        with args.output.open('x', encoding='utf-8') as output:
            json.dump(result, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.write('\n')
        print(json.dumps({'observation_hashes_verified': result['observation_hashes_verified'],
                          'summary': result['summary']}, ensure_ascii=False))
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Bed-approach probe failed: {error}\n')


if __name__ == '__main__':
    main()
