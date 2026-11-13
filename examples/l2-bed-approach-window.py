"""Verify a short, indexed segment of an audited L2 trace and inspect one raider.

The stored inputs are replayed, not recomputed by a policy. Only the selected
player's authorized observations are summarized; separately listed combat
facts are internal diagnostics. This does not run a new standard game.
"""
import argparse
import importlib.util
import json
import mmap
from pathlib import Path

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import _replay_round
from bedwars_arena.runner.l2_match import _hash


_SPEC = importlib.util.spec_from_file_location('l2_bed_approach_probe',
                                                Path(__file__).with_name('l2-bed-approach-probe.py'))
_probe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_probe)


def _requests(round_record, player_id):
    for encoded in round_record['batch']:
        if not isinstance(encoded, dict) or set(encoded) != {'json'}:
            raise ValueError('The recorded action packet is not comparable')
        packet = json.loads(encoded['json'])
        if packet.get('player_id') == player_id:
            return packet['requests']
    return []


def replay_window(snapshot, prior_frame, frames, rounds, definitions, player_id):
    start = snapshot['world']['state']['tick']
    if (type(start) is not int or start <= 0 or not 1 <= len(frames) <= 100 or
            len(frames) != len(rounds) or prior_frame.get('tick') != start or
            prior_frame.get('round_cursor') != start or prior_frame.get('external_cursor') != 0 or
            prior_frame.get('match_sha256') != _hash(snapshot)):
        raise ValueError('The start is not the matching indexed boundary')
    if snapshot['episode']['decision_interval'] != 1:
        raise ValueError('The window probe requires one decision per tick')
    roster = [row['player_id'] for row in definitions.scenario.data['players']]
    if player_id not in roster:
        raise ValueError('Unknown player')
    match = L2MatchBoundary.restore(snapshot, definitions, world_type=L2MatchEngine)
    samples, facts = [], []

    class Observer:
        requests = []
        def observations(self, tick, observations):
            samples.append(_probe.raider_sample(observations[player_id], self.requests, player_id, tick))

    observer = Observer()
    for index, (frame, record) in enumerate(zip(frames, rounds)):
        tick = start + index
        if (frame.get('tick') != tick + 1 or frame.get('round_cursor') != tick + 1 or
                frame.get('external_cursor') != 0 or record.get('observed_tick') != tick):
            raise ValueError('Window frame or input cursors do not match')
        observer.requests = _requests(record, player_id)
        _replay_round(match, record, roster, tick, observer)
        outcome = match.advance()
        if ({key: frame[key] for key in ('tick', 'terminated', 'truncated')} != outcome or
                frame['events'] != list(match._world.last_facts) or
                frame['match_sha256'] != _hash(match.snapshot())):
            raise ValueError(f'Replay mismatch at tick {tick + 1}')
        for event in frame['events']:
            payload = event['payload']
            if event['kind'] in ('player_died', 'melee_hit') and (
                    payload.get('player_id') == player_id or payload.get('target_player_id') == player_id):
                facts.append({'tick': frame['tick'], 'kind': event['kind'],
                              'player_id': payload.get('player_id'),
                              'target_player_id': payload.get('target_player_id'),
                              'killer_id': payload.get('killer_id')})
    active = [sample for sample in samples if sample['life'] == 'alive' and sample.get('target_distance') is not None]
    nearest = min(active, key=lambda item: item['target_distance']) if active else None
    return {'start_tick': start, 'end_tick': start + len(frames), 'verified_ticks': len(frames),
            'observations_verified': len(frames) * len(roster), 'player': player_id,
            'nearest_sampled_target': ({'tick': nearest['tick'], 'distance': nearest['target_distance']}
                                       if nearest else None),
            'visible_enemy_ticks': sum(bool(item.get('visible_enemies')) for item in active),
            'attackable_enemy_ticks': sum(any(enemy['in_combat_range'] for enemy in item.get('visible_enemies', []))
                                          for item in active),
            'samples': samples, 'internal_combat_facts': facts}


def probe(trace_path, audit, metadata, *, start, end, player_id):
    game = audit.get('game') if isinstance(audit, dict) else None
    replay = audit.get('replay') if isinstance(audit, dict) else None
    if (not isinstance(game, dict) or not isinstance(replay, dict) or not isinstance(metadata, dict) or
            audit.get('kind') != 'bedwars-l2-single-trial-audit' or audit.get('standard_trial_passed') is not True or
            audit.get('runtime') != runtime_info() or metadata.get('runtime') != runtime_info() or
            metadata.get('kind') != 'standard-trial' or metadata.get('episode_limit_ticks') != 20000 or
            replay.get('verified_from_tick') != 0 or replay.get('checked_ticks') != game.get('tick') or
            replay.get('final_tick') != game.get('tick') or replay.get('terminated') is not True or
            replay.get('truncated') is not False or game.get('terminated') is not True or
            game.get('truncated') is not False or game.get('failure') is not None):
        raise ValueError('A fully replayed trial and its exact runtime are required')
    if (type(start) is not int or type(end) is not int or start <= 0 or
            not start < end <= game['tick'] or end - start > 100):
        raise ValueError('Choose an indexed positive start and at most 100 ticks')
    before = _probe.file_sha256(trace_path)
    if before != audit.get('trace_sha256_at_audit'):
        raise ValueError('Trace does not match the trial audit')
    definitions = load_l2_definitions()
    if metadata.get('definitions') != definitions.hashes:
        raise ValueError('Metadata definitions do not match the runtime')
    identities = metadata['policies']
    if identities.get(player_id, {}).get('name') != 'l2-tool-raider':
        raise ValueError('The selected player was not a recorded raider')
    with trace_path.open('rb') as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
        snapshot_pos = data.find(b',"snapshots":[')
        rounds_pos = data.find(b',"rounds":[')
        frames_marker, policies_marker, summary_marker = b',"frames":', b',"policies":', b',"summary":'
        frame_pos = data.find(frames_marker)
        policies_pos = data.find(policies_marker, 0, rounds_pos)
        summary_pos = data.rfind(summary_marker, snapshot_pos)
        if min(snapshot_pos, rounds_pos, frame_pos, policies_pos, summary_pos) < 0 or rounds_pos >= snapshot_pos:
            raise ValueError('Unsupported trace ordering')
        if (_probe.json_at(data, policies_pos + len(policies_marker)) != identities or
                _probe.json_at(data, summary_pos + len(summary_marker)) != game):
            raise ValueError('Recorded policies or final summary differ from the audit')
        snapshot, _ = _probe.indexed_boundary(data, start, snapshot_pos, rounds_pos)
        state = snapshot['world']['state']
        if (state['match_id'] != game['match_id'] or int(state['execution']['rng_seed_hex'], 16) != metadata['seed'] or
                snapshot['episode'] != {'start_tick': 0, 'limit_ticks': 20000, 'decision_interval': 1}):
            raise ValueError('Indexed snapshot belongs to a different match')
        all_frames = _probe.json_at(data, frame_pos + len(frames_marker))
        if len(all_frames) != game['tick']:
            raise ValueError('Frame count differs from the audited game')
        records = []
        for tick in range(start, end):
            marker = f'"observed_tick":{tick},'.encode()
            position = data.find(marker, rounds_pos, snapshot_pos)
            beginning = data.rfind(b'{"batch":', rounds_pos, position)
            if position < 0 or beginning < 0:
                raise ValueError(f'Missing recorded decision round at tick {tick}')
            records.append(_probe.json_at(data, beginning))
        result = replay_window(snapshot, all_frames[start - 1], all_frames[start:end], records,
                               definitions, player_id)
    if _probe.file_sha256(trace_path) != before:
        raise ValueError('Trace changed during window replay')
    return {'kind': 'bedwars-l2-bed-approach-window', 'schema_version': 1,
            'trace_sha256': before, 'runtime': runtime_info(), **result}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', type=Path)
    parser.add_argument('--audit', required=True, type=Path)
    parser.add_argument('--metadata', required=True, type=Path)
    parser.add_argument('--start', required=True, type=int)
    parser.add_argument('--end', required=True, type=int)
    parser.add_argument('--player', required=True)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = probe(args.trace, json.loads(args.audit.read_text(encoding='utf-8')),
                       json.loads(args.metadata.read_text(encoding='utf-8')),
                       start=args.start, end=args.end, player_id=args.player)
        with args.output.open('x', encoding='utf-8') as output:
            json.dump(result, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.write('\n')
        print(json.dumps({key: result[key] for key in ('start_tick', 'end_tick', 'verified_ticks',
                                                        'observations_verified', 'player',
                                                        'nearest_sampled_target', 'visible_enemy_ticks',
                                                        'attackable_enemy_ticks', 'internal_combat_facts')},
                         ensure_ascii=False))
        return 0
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Bed-approach window failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
