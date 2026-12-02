"""Export a self-contained L2 spectator prototype from a verified replay trace."""
import argparse
from hashlib import sha256
import json
from math import atan2
from pathlib import Path

from bedwars_arena.replay.l2_verify import read_trace
from bedwars_arena.replay.l2_viewer import build_l2_viewer_data


ROOT = Path(__file__).resolve().parent


def player_pose(player):
    life = player['life']
    pose = {'team_id': player['team_id'], 'kind': life['kind'], 'life_index': player['life_index'],
            'armor_tier': player['progression']['armor_tier']}
    if life['kind'] == 'alive':
        spatial = life['spatial']
        pose.update(x=spatial['x'], z=spatial['z'], facing=atan2(-spatial['facing_x'], spatial['facing_z']),
                    moving=bool(spatial['velocity_x'] or spatial['velocity_z']), held_item=life['held_item'],
                    health=life['vitality']['health'], absorption=life['vitality']['absorption'],
                    inventory=life['inventory'])
        interaction = life['interaction']
        if interaction and interaction['kind'] == 'break_bed':
            pose['breaking'] = True
    return pose


def entity_pose(entity):
    if 'spatial' not in entity:
        cell = entity['cell']
        return {'kind': entity['kind'], 'x': cell['x'] + 0.5, 'z': cell['z'] + 0.5}
    spatial = entity['spatial']
    return {'kind': entity['kind'], 'x': spatial['x'], 'z': spatial['z'],
            'facing': atan2(-spatial.get('velocity_x', 0), spatial.get('velocity_z', 0))}


def team_pose(team):
    return {'bed_state': team['bed_state'], 'armor_upgrade': team['upgrades'].get('reinforced_armor', 0)}


def project_layers(world):
    layers = {}
    for key, project in [('players', player_pose), ('entities', entity_pose), ('teams', team_pose)]:
        if key in world:
            layers[key] = {name: None if value is None else project(value)
                           for name, value in world[key].items()}
    if 'terrain' in world:
        layers['terrain'] = world['terrain']
    return layers


def build_payload(directory):
    trace = read_trace(directory)
    data = build_l2_viewer_data(trace)
    profile = data['definitions']['profile']
    items = profile['inventory']['items']
    combat = profile['combat']
    frames = []
    events = []
    for frame in data['frames']:
        frames.append({'tick': frame['tick'], 'delta': project_layers(frame['delta'])})
        for event in frame['events']:
            details = event['payload']
            if event['kind'] == 'bed_destroyed' and details.get('player_id'):
                events.append({'tick': frame['tick'], 'team': details['team_id'],
                               'player': details['player_id'], 'attacker_team': details['attacker_team_id']})
    initial = trace['initial_snapshot']['world']['state']
    source_hash = sha256((directory / 'trace.json').read_bytes()).hexdigest()
    return {'match': data['summary']['match_id'], 'controlled': initial['preset_source'] is not None,
            'source_sha256': source_hash, 'verification': data['verification'],
            'map': data['definitions']['map'], 'armor_reduction': combat['armor_reduction'],
            'max_health': combat['max_hp'], 'armor_cap': combat['armor_reduction_cap'],
            'armor_bonus': profile['upgrades']['armor_reduction_bonus'],
            'equipment_items': [key for key, rule in items.items() if rule['category'] not in {'resource', 'material'}],
            'stackable_items': [key for key, rule in items.items() if rule['stack_limit'] > 1],
            'initial': project_layers(data['initial_world']),
            'frames': frames, 'bed_events': events}


def render_broadcast(payload):
    data = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    data = data.replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
    template = (ROOT / 'index.html').read_text(encoding='utf-8')
    assets = {'STYLE': (ROOT / 'style.css').read_text(encoding='utf-8'),
              'CAMERA': (ROOT / 'camera.js').read_text(encoding='utf-8'),
              'SKINS': (ROOT / 'skins.js').read_text(encoding='utf-8'),
              'SCENE': (ROOT / 'scene.js').read_text(encoding='utf-8'),
              'HUD': (ROOT / 'hud.js').read_text(encoding='utf-8'),
              'REPLAY': (ROOT / 'replay.js').read_text(encoding='utf-8'), 'DATA': data}
    for slot, value in assets.items():
        marker = f'/*__BROADCAST_{slot}__*/'
        if template.count(marker) != 1:
            raise ValueError(f'Invalid broadcast template slot: {slot}')
        template = template.replace(marker, value)
    return template


def export_broadcast(directory, output):
    payload = build_payload(directory)
    document = render_broadcast(payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf-8') as target:
        target.write(document)
    return {'html': str(output.resolve()), 'source_sha256': payload['source_sha256'],
            'verification': payload['verification'], 'bed_events': payload['bed_events']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('record', type=Path, help='directory containing trace.json')
    parser.add_argument('output', type=Path, help='new HTML file')
    args = parser.parse_args()
    try:
        report = export_broadcast(args.record, args.output)
    except (ValueError, OSError) as error:
        parser.exit(2, f'L2 broadcast export failed: {error}\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
