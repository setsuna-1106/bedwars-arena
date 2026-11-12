"""Summarize builder purchases in an already-audited L2 standard trace.

This reads recorded facts only. It does not restore a world, rerun policies, or
turn information from other players into an input for any player.
"""
import argparse
from collections import Counter
import importlib.util
import json
import mmap
from pathlib import Path

from bedwars_arena.core.l2_definitions import load_l2_definitions


_SPEC = importlib.util.spec_from_file_location('l2_bed_approach_probe',
                                                Path(__file__).with_name('l2-bed-approach-probe.py'))
_bed_probe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_bed_probe)


def summarize(frames, builders, *, before_tick):
    if type(before_tick) is not int or before_tick <= 0:
        raise ValueError('Cutoff must be a positive tick')
    rows = {pid: {'player': pid, 'placements': [], 'wool_purchases': [], 'death_ticks': []}
            for pid in builders}
    kinds = Counter()
    for expected_tick, frame in enumerate(frames, 1):
        if frame.get('tick') != expected_tick:
            raise ValueError('Trace frame ticks are not contiguous from tick 1')
        if frame['tick'] >= before_tick:
            continue
        for event in frame['events']:
            if event.get('happened_at') != frame['tick']:
                raise ValueError('Fact belongs to a different frame')
            kinds[event['kind']] += 1
            payload = event['payload']
            row = rows.get(payload.get('player_id'))
            if row is None:
                continue
            if event['kind'] == 'block_placed':
                row['placements'].append({'tick': frame['tick'], 'layer': payload['layer'], 'item': payload['item']})
            elif event['kind'] == 'player_died':
                row['death_ticks'].append(frame['tick'])
            elif event['kind'] == 'item_purchased' and payload.get('product') == 'wool':
                row['wool_purchases'].append({'tick': frame['tick'], 'currency': payload['currency'],
                                              'cost': payload['cost'], 'quantity': payload['quantity']})
    result = []
    for pid in builders:
        row = rows[pid]
        last = max((item['tick'] for item in row['placements']), default=None)
        later = [item for item in row['wool_purchases'] if last is not None and item['tick'] > last]
        types = Counter(f"{item['layer']}:{item['item']}" for item in row['placements'])
        result.append({'player': pid, 'placements': len(row['placements']), 'placement_types': dict(types),
                       'last_placement_tick': last,
                       'wool_purchases': len(row['wool_purchases']), 'purchases_after_last_placement': len(later),
                       'iron_spent_after_last_placement': sum(item['cost'] for item in later
                                                               if item['currency'] == 'iron'),
                       'wool_bought_after_last_placement': sum(item['quantity'] for item in later),
                       'deaths_after_last_placement': sum(tick > last for tick in row['death_ticks'])
                                                        if last is not None else None})
    return {'before_tick': before_tick, 'builders': result, 'fact_kinds': dict(kinds)}


def probe(trace_path, audit, metadata):
    game = audit.get('game') if isinstance(audit, dict) else None
    replay = audit.get('replay') if isinstance(audit, dict) else None
    if (not isinstance(game, dict) or not isinstance(replay, dict) or
            audit.get('kind') != 'bedwars-l2-single-trial-audit' or audit.get('standard_trial_passed') is not True or
            replay.get('verified_from_tick') != 0 or replay.get('checked_ticks') != game.get('tick') or
            replay.get('final_tick') != game.get('tick') or game.get('terminated') is not True):
        raise ValueError('A completed, fully replayed standard-trial audit is required')
    before = _bed_probe.file_sha256(trace_path)
    if before != audit.get('trace_sha256_at_audit'):
        raise ValueError('Trace does not match the trial audit')
    definitions = load_l2_definitions()
    if not isinstance(metadata, dict) or metadata.get('definitions') != definitions.hashes:
        raise ValueError('Metadata definitions do not match')
    roster = definitions.scenario.data['players']
    identities = metadata['policies']
    builders = [player['player_id'] for player in roster
                if identities[player['player_id']]['name'] == 'l2-economy-builder']
    if len(builders) != 4 or len({player['team_id'] for player in roster
                                  if player['player_id'] in builders}) != 4:
        raise ValueError('Expected exactly one recorded builder per team')
    with trace_path.open('rb') as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
        frame_marker = b',"frames":'
        policy_marker = b',"policies":'
        summary_marker = b',"summary":'
        frame_pos, policy_pos, summary_pos = (data.find(frame_marker), data.find(policy_marker),
                                               data.rfind(summary_marker))
        if min(frame_pos, policy_pos, summary_pos) < 0:
            raise ValueError('Unsupported trace ordering')
        if (_bed_probe.json_at(data, policy_pos + len(policy_marker)) != identities or
                _bed_probe.json_at(data, summary_pos + len(summary_marker)) != game):
            raise ValueError('Metadata or game summary differs from trace')
        frames = _bed_probe.json_at(data, frame_pos + len(frame_marker))
        if len(frames) != game['tick']:
            raise ValueError('Trace frame count does not match the completed game')
        result = summarize(frames, builders,
                           before_tick=definitions.profile.data['schedule']['global_bed_destruction_tick'])
    if _bed_probe.file_sha256(trace_path) != before:
        raise ValueError('Trace changed during the probe')
    return {'kind': 'bedwars-l2-builder-purchase-probe', 'schema_version': 1,
            'trace_sha256': before, 'match_id': game['match_id'], **result}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', type=Path)
    parser.add_argument('--audit', type=Path, required=True)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = probe(args.trace, json.loads(args.audit.read_text(encoding='utf-8')),
                       json.loads(args.metadata.read_text(encoding='utf-8')))
        with args.output.open('x', encoding='utf-8') as output:
            json.dump(result, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.write('\n')
        print(json.dumps({'builders': result['builders'], 'trace_sha256': result['trace_sha256']},
                         ensure_ascii=False))
        return 0
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Builder purchase probe failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
