"""Versioned L2 experimental definitions; validation does not start a match."""

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
import math
from pathlib import Path

from .definitions import (Definition, _canonical, _center_box, _inside, _overlap,
                          _read_json, _rect, _supported, _unique, _validate_schema)
from .profiles import L1DefinitionError
from .time import identifier


class L2DefinitionError(ValueError):
    """An L2 definition is invalid or incomplete."""


_DATA = 'data/l2'
_BUILTIN = {'profile': 'profile-v0.1.json', 'map': 'nine-islands-v1.json',
            'scenario': 'standard-3v3v3v3-v1.json'}
_TEAM_ORDER = ('red', 'blue', 'green', 'yellow')
_DIRECTIONS = ('north', 'east', 'south', 'west')
_RESOURCES = {'iron', 'gold', 'diamond', 'emerald'}
_MATERIALS = {'wool', 'wood', 'end_stone'}
_CAPABILITIES = {'four_teams', 'four_resources', 'building', 'melee', 'regeneration',
                 'team_upgrades', 'team_chest', 'traps', 'consumables', 'arrow', 'tnt',
                 'local_observation'}


def _require(condition, message):
    if not condition:
        raise L2DefinitionError(message)


@dataclass(frozen=True, slots=True)
class L2Definitions:
    profile: Definition
    map: Definition
    scenario: Definition

    @property
    def hashes(self):
        return {kind: getattr(self, kind).sha256 for kind in _BUILTIN}


def _point_rotated(point):
    return {'x': point['z'], 'z': -point['x']}


def _cell_rotated(cell):
    return {'x': cell['z'], 'z': -cell['x'] - 1}


def _validate_profile(profile):
    game, physics = profile['game'], profile['physics']
    _require((game['teams'], game['players_per_team'], game['ticks_per_second']) == (4, 3, 20),
             'L2 needs four teams of three at 20 ticks per second')
    _require(game['coordinate_unit'] == 'block' and game['horizontal_axes'] == 'x_z' and
             game['feet_y'] == 0 and game['player_order'] == 'scenario_order', 'unsupported L2 geometry')
    _require(not game['base_resource_sharing'] and game['natural_regeneration'], 'unsupported L2 switches')
    _require(game['decision_interval_ticks'] > 0, 'decision interval must be positive')
    _require(physics['boundary_rule'] == 'body_blocked_touch_allowed' and
             physics['void_rule'] == 'first_loss_of_positive_area_support', 'unsupported boundary or void rule')
    for key in ('player_width', 'player_depth', 'player_height', 'speed_blocks_per_second',
                'speed_blocks_per_tick', 'knockback_speed_cap', 'knockback_stop_below',
                'contact_distance_tolerance', 'contact_time_tolerance', 'velocity_zero_tolerance',
                'collision_iterations_per_tick'):
        _require(physics[key] > 0, f'physics.{key} must be positive')
    _require(math.isclose(physics['speed_blocks_per_second'] / game['ticks_per_second'],
                          physics['speed_blocks_per_tick'], rel_tol=1e-12), 'speed units disagree')
    for key in ('control_alpha', 'control_beta', 'knockback_decay'):
        _require(0 <= physics[key] <= 1, f'physics.{key} out of range')
    building = profile['building']
    _require((building['bridge_y'], building['wall_y']) == (-1, 0), 'unsupported terrain layers')
    _require(not building['original_islands_breakable'], 'original islands must be protected')
    _require(building['range_blocks'] > 0 and 0 < building['facing_half_angle_degrees'] <= 180 and
             building['placement_duration_ticks'] > 0 and building['bed_break_duration_ticks'] > 0 and
             building['work_units_per_tick'] > 0 and building['recovery_quantity'] == 1,
             'invalid building geometry or duration')
    for name in ('mining_upgrade_work_rates', 'fatigue_work_rates'):
        _require(len(building[name]) == 3 and all(x > 0 for x in building[name]), f'invalid {name}')
    for material, rates in building['break_base_ticks'].items():
        _require(material in _MATERIALS and all(ticks > 0 for ticks in rates.values()), 'invalid break rates')
    generators = profile['generators']
    for kind, resource in (('base_iron', 'iron'), ('base_gold', 'gold'), ('diamond', 'diamond'),
                           ('emerald', 'emerald')):
        stream = generators[kind]
        _require(stream['resource'] == resource and all(stream[key] > 0 for key in
                 ('first_spawn_ticks', 'period_ticks', 'quantity', 'capacity')), 'invalid generator stream')
    _require(generators['accumulation_half_width'] > 0 and
             generators['accumulation_min_y'] < generators['accumulation_max_y'] and
             generators['full_behavior'] == 'continue_schedule_without_backlog', 'invalid accumulation policy')
    ground = profile['ground_items']
    _require(all(ground[key] > 0 for key in ('width', 'depth', 'height', 'lifetime_ticks', 'entity_limit')) and
             ground['center_y'] == ground['height'] / 2, 'invalid ground item dimensions')
    for key in ('generator_pickup_delay_ticks', 'drop_pickup_delay_ticks', 'death_pickup_delay_ticks',
                'recovery_pickup_delay_ticks'):
        _require(0 <= ground[key] < ground['lifetime_ticks'], 'invalid pickup delay')
    _require(ground['pickup_horizontal_expansion'] >= 0 and ground['pickup_vertical_expansion'] >= 0,
             'invalid pickup expansion')
    inv = profile['inventory']
    items = inv['items']
    _require(inv['stack_capacity'] > 0 and inv['initial_armor_tier'] == 0 and
             inv['initial_held_item'] in inv['initial_items'],
             'invalid initial inventory')
    _require(all(value['stack_limit'] > 0 for value in items.values()), 'invalid stack limit')
    _require(all(key in items and type(value) is int and value > 0 for key, value in inv['initial_items'].items()),
             'invalid initial item')
    slots = sum((count + items[key]['stack_limit'] - 1) // items[key]['stack_limit']
                for key, count in inv['initial_items'].items())
    _require(slots <= inv['stack_capacity'], 'initial inventory exceeds capacity')
    _require({key for key, value in items.items() if value['drop_resource']} == _RESOURCES and
             {key for key, value in items.items() if value['store_in_team_chest']} == _RESOURCES | _MATERIALS,
             'item transfer permissions disagree')
    shop = profile['shop']
    _require(set(shop['currency_options']) == _RESOURCES and shop['range_blocks'] > 0 and
             not shop['requires_line_of_sight'] and not shop['requires_facing'], 'invalid shop')
    for name, product in shop['products'].items():
        _require(product['currency'] in _RESOURCES and product['price'] > 0 and product['quantity'] > 0,
                 f'invalid product {name}')
        _require(product['result'] in items or (product['kind'] == 'armor' and
                 product['result'] in ('armor_1', 'armor_2')), f'unknown product result {name}')
        _require(product['result'] == name, f'product {name} does not match its catalog item')
        if name in items:
            category = items[name]['category']
            expected_kind = category if category in ('sword',) else (
                'axe' if name.startswith('axe_') else 'pickaxe' if name.startswith('pickaxe_') else 'item')
            _require(product['kind'] == expected_kind, f'product {name} has wrong kind')
    combat, life = profile['combat'], profile['life']
    _require(combat['max_hp'] > 0 and combat['range_blocks'] > 0 and
             0 < combat['facing_half_angle_degrees'] <= 180 and len(combat['armor_reduction']) == 3 and
             all(0 <= x <= combat['armor_reduction_cap'] <= 1 for x in combat['armor_reduction']) and
             combat['attack_interval_ticks'] > 0 and combat['hurt_interval_ticks'] > 0 and
             combat['attribution_window_ticks'] > 0 and not combat['friendly_fire'] and
             not combat['friendly_knockback'] and combat['attack_mode'] == 'direction_nearest', 'invalid combat')
    _require(all(life[key] > 0 for key in ('respawn_delay_ticks', 'protection_duration_ticks',
             'regeneration_interval_ticks', 'regeneration_amount')), 'invalid life timings')
    upgrades, traps, chest = profile['upgrades'], profile['traps'], profile['container']
    _require(upgrades['currency'] == traps['currency'] == 'diamond' and traps['capacity'] == len(traps['prices']) and
             traps['capacity'] > 0 and all(x > 0 for x in traps['prices']) and traps['cooldown_ticks'] > 0 and
             traps['fatigue_duration_ticks'] > 0 and 0 < traps['fatigue_multiplier'] <= 1 and
             set(traps['kinds']) == {'mining_fatigue', 'reveal'}, 'invalid traps')
    _require(chest['team_chest_capacity'] > 0 and chest['range_blocks'] > 0 and
             chest['requires_line_of_sight'] and not chest['requires_facing'] and not chest['personal_chest'] and
             set(chest['allowed_items']) == _RESOURCES | _MATERIALS, 'invalid chest')
    for key in ('attack_cost', 'armor_cost', 'mining_cost', 'forge_cost', 'forge_iron_periods', 'forge_gold_periods'):
        _require(all(value > 0 for value in upgrades[key]), f'invalid upgrade {key}')
    _require(len(upgrades['attack_cost']) == 1 and len(upgrades['armor_cost']) == 2 and
             len(upgrades['mining_cost']) == len(upgrades['forge_cost']) == 2 and
             len(upgrades['forge_iron_periods']) == len(upgrades['forge_gold_periods']) == 3 and
             upgrades['forge_iron_periods'][0] == generators['base_iron']['period_ticks'] and
             upgrades['forge_gold_periods'][0] == generators['base_gold']['period_ticks'], 'invalid upgrade tiers')
    consumables, arrow, tnt, visibility, schedule = (profile[key] for key in
            ('consumables', 'arrow', 'tnt', 'visibility', 'schedule'))
    _require(all(value > 0 for value in consumables.values()), 'invalid consumable parameters')
    _require(arrow['charge_ticks'] > 0 and arrow['movement_ticks'] > 0 and
             arrow['expires_after_ticks'] == arrow['movement_ticks'] + 1 and arrow['speed_per_tick'] > 0 and
             not arrow['friendly_fire'] and not arrow['damages_bed'], 'invalid arrow')
    _require(tnt['placement_ticks'] > 0 and tnt['fuse_ticks'] > 0 and tnt['damage_radius'] > 0 and
             tnt['wool_radius'] > 0 and tnt['wood_radius'] > 0 and tnt['max_damage'] > 0 and
             tnt['max_knockback'] > 0 and tnt['self_damage'] and not tnt['friendly_fire'] and
             not tnt['chain_reaction'] and not tnt['damages_bed'], 'invalid TNT')
    _require(visibility['radius_blocks'] > 0 and all(visibility[key] for key in
             ('share_living_teammates', 'walls_and_beds_occlude', 'occluder_self_visible',
              'invisible_enemy_hidden', 'public_refs_team_scoped')), 'invalid visibility')
    _require(0 < schedule['global_bed_destruction_tick'] < schedule['game_end_tick'] <
             schedule['standard_episode_limit_ticks'] and not schedule['diamonds_upgrade'] and
             not schedule['emeralds_upgrade'] and not schedule['dragons'], 'invalid schedule')
    _require(len(profile['capabilities']) == len(_CAPABILITIES) and
             set(profile['capabilities']) == _CAPABILITIES, 'invalid enabled capability list')


def _validate_map(profile, value):
    bounds = _rect(value['bounds'], 'map bounds')
    _require(bounds == (-60, 60, -60, 60), 'L2 map must use [-60,60) bounds')
    terrain = value['terrain']
    _require((terrain['original_island_y'], terrain['bridge_y'], terrain['wall_y']) == (-1, -1, 0),
             'invalid L2 layers')
    islands, teams = terrain['islands'], value['teams']
    generators, regions = value['generators'], value['protected_regions']
    _require(len(islands) == 9 and len(teams) == 4 and len(generators) == 13 and len(regions) == 21,
             'L2 requires 9 islands, 4 teams, 13 streams and 21 protected regions')
    for rows, key in ((islands, 'id'), (teams, 'team_id'), (generators, 'generator_id'), (regions, 'id')):
        _unique([row[key] for row in rows], key)
    _require(tuple(t['team_id'] for t in teams) == _TEAM_ORDER and
             tuple(t['direction'] for t in teams) == _DIRECTIONS, 'invalid fixed team order')
    _require(teams[0]['spawn'] == {'x':0, 'z':49} and teams[0]['facing'] == {'x':0, 'z':-1} and
             teams[0]['shop'] == {'x':5, 'z':46} and teams[0]['chest'] == {'x':-5, 'z':46} and
             teams[0]['bed'] == {'x':0, 'z':40}, 'fixed north base geometry mismatch')
    island_boxes = [_rect(item['bounds'], item['id']) for item in islands]
    for index, box in enumerate(island_boxes):
        _require(_inside(box, bounds) and not any(_overlap(box, other) for other in island_boxes[:index]),
                 'islands must be disjoint and inside bounds')
    _require(sum(i['kind'] == 'base' for i in islands) == 4 and
             sum(i['kind'] == 'diamond' for i in islands) == 4 and
             sum(i['kind'] == 'center' for i in islands) == 1, 'invalid island kinds')
    expected_bounds = {(-9, 9, 36, 54), (36, 54, -9, 9), (-9, 9, -54, -36),
                       (-54, -36, -9, 9), (19, 29, 19, 29), (19, 29, -29, -19),
                       (-29, -19, -29, -19), (-29, -19, 19, 29), (-9, 9, -9, 9)}
    _require(set(island_boxes) == expected_bounds, 'fixed island geometry mismatch')
    base_islands = {i['team_id']: _rect(i['bounds'], i['id']) for i in islands if i['kind'] == 'base'}
    _require(set(base_islands) == set(_TEAM_ORDER) and
             all(i['team_id'] is None for i in islands if i['kind'] != 'base'), 'invalid island ownership')
    region_boxes = [_rect(r['bounds'], r['id']) for r in regions]
    for index, box in enumerate(region_boxes):
        _require(_inside(box, bounds) and _supported(box, island_boxes) and
                 not any(_overlap(box, other) for other in region_boxes[:index]), 'invalid protected region')
    region_targets = {}
    for region in regions:
        _require(region['kind'] in ('spawn', 'shop', 'chest', 'generator') and region['targets'],
                 'invalid protected region target')
        for target in region['targets']:
            key = (region['kind'], target)
            _require(key not in region_targets, 'duplicate protected target')
            region_targets[key] = _rect(region['bounds'], region['id'])
    expected_targets = {(kind, team) for kind in ('spawn', 'shop', 'chest') for team in _TEAM_ORDER}
    expected_targets.update(('generator', gen['generator_id']) for gen in generators)
    _require(set(region_targets) == expected_targets, 'protected region targets mismatch')
    beds = [(team['bed']['x'], team['bed']['x']+1, team['bed']['z'], team['bed']['z']+1) for team in teams]
    for index, team in enumerate(teams):
        team_id = team['team_id']
        _require(_inside(beds[index], base_islands[team_id]), 'bed must be in its base')
        spawn = _center_box(team['spawn'], profile['physics']['player_width'], profile['physics']['player_depth'])
        _require(_inside(spawn, base_islands[team_id]) and _inside(spawn, region_targets['spawn', team_id]) and
                 not any(_overlap(spawn, bed) for bed in beds), 'invalid spawn body')
        for kind in ('spawn', 'shop', 'chest'):
            center = team[kind]
            expected = _center_box(center, 2, 2)
            _require(region_targets[kind, team_id] == expected and _inside(expected, base_islands[team_id]),
                     f'invalid {kind} region')
        facing = team['facing']
        _require(math.isclose(math.hypot(facing['x'], facing['z']), 1, abs_tol=1e-12), 'invalid facing')
        _require(not any(_overlap(beds[index], box) for box in region_boxes), 'bed overlaps protected region')
        for dx, dz in ((1,0), (-1,0), (0,1), (0,-1)):
            cell = (team['bed']['x']+dx, team['bed']['x']+dx+1,
                    team['bed']['z']+dz, team['bed']['z']+dz+1)
            _require(not any(_overlap(cell, box) for box in region_boxes), 'bed neighbor protected')
        previous = teams[index-1] if index else teams[-1]
        for kind in ('spawn', 'facing', 'shop', 'chest'):
            _require(team[kind] == _point_rotated(previous[kind]), f'{kind} rotation mismatch')
        _require(team['bed'] == _cell_rotated(previous['bed']), 'bed cell rotation mismatch')
    stream_kinds = {'base_iron': [], 'base_gold': [], 'diamond': [], 'emerald': []}
    for gen in generators:
        _require(gen['kind'] in stream_kinds, 'unknown generator type')
        stream_kinds[gen['kind']].append(gen)
        point = gen['position']
        _require(point['y'] == profile['ground_items']['center_y'] and
                 _center_box(point, 2, 2) == region_targets['generator', gen['generator_id']] and
                 _supported(_center_box(point, 2, 2), island_boxes), 'invalid generator geometry')
        if gen['kind'].startswith('base_'):
            _require(gen['team_id'] in _TEAM_ORDER and _inside(_center_box(point, 2, 2),
                     base_islands[gen['team_id']]), 'invalid base generator')
        else:
            _require(gen['team_id'] is None, 'neutral generator must have no team')
    _require([len(stream_kinds[k]) for k in ('base_iron', 'base_gold', 'diamond', 'emerald')] == [4,4,4,1],
             'invalid generator stream counts')
    for team in _TEAM_ORDER:
        iron = [g for g in stream_kinds['base_iron'] if g['team_id'] == team]
        gold = [g for g in stream_kinds['base_gold'] if g['team_id'] == team]
        _require(len(iron) == len(gold) == 1 and iron[0]['position'] == gold[0]['position'],
                 'each team requires colocated separate iron and gold streams')
    _require(next(g for g in stream_kinds['base_iron'] if g['team_id'] == 'red')['position'] ==
             {'x':0, 'y':profile['ground_items']['center_y'], 'z':51}, 'fixed north generator mismatch')
    base_by_team = {g['team_id']: g['position'] for g in stream_kinds['base_iron']}
    for index, team in enumerate(_TEAM_ORDER):
        previous = base_by_team[_TEAM_ORDER[index-1]]
        _require({'x':base_by_team[team]['x'], 'z':base_by_team[team]['z']} == _point_rotated(previous),
                 'base generator rotation mismatch')
    diamonds = {(g['position']['x'], g['position']['z']) for g in stream_kinds['diamond']}
    _require(diamonds == {(24,24), (24,-24), (-24,-24), (-24,24)} and
             (stream_kinds['emerald'][0]['position']['x'], stream_kinds['emerald'][0]['position']['z']) == (0,0),
             'invalid neutral generator locations')


def _validate_scenario(profile, map_data, scenario):
    for kind, data in (('profile', profile), ('map', map_data)):
        _require(scenario[kind] == {'id': data[f'{kind}_id'], 'version': data[f'{kind}_version']},
                 f'{kind} reference mismatch')
    players = scenario['players']
    for player in players:
        try:
            identifier(player['player_id'], 'player id')
            identifier(player['team_id'], 'team id')
        except ValueError as error:
            raise L2DefinitionError(str(error)) from error
    _unique([p['player_id'] for p in players], 'player id')
    expected = [(team['team_id'], seat) for team in map_data['teams'] for seat in (1, 2, 3)]
    _require([(p['team_id'], p['seat']) for p in players] == expected, 'invalid fixed player/seat order')


def validate_l2_definitions(profile, map_data, scenario, *, expected_hashes: Mapping[str, str] | None = None):
    """Validate closed schemas, fixed geometry and cross references; do not run the game."""
    values = {'profile': profile, 'map': map_data, 'scenario': scenario}
    try:
        for kind, value in values.items():
            schema = _read_json(files('bedwars_arena').joinpath(_DATA, 'schemas', f'{kind}-v1.schema.json'))
            _validate_schema(value, schema)
            try:
                identifier(value[f'{kind}_id'], f'{kind} id')
                identifier(value[f'{kind}_version'], f'{kind} version')
            except ValueError as error:
                raise L2DefinitionError(str(error)) from error
        _validate_profile(profile)
        _validate_map(profile, map_data)
        _validate_scenario(profile, map_data, scenario)
    except L1DefinitionError as error:
        raise L2DefinitionError(str(error)) from error
    definitions = {}
    for kind, value in values.items():
        try:
            encoded = _canonical(value)
        except L1DefinitionError as error:
            raise L2DefinitionError(str(error)) from error
        definitions[kind] = Definition(kind, value[f'{kind}_id'], value[f'{kind}_version'],
                                       sha256(encoded).hexdigest(), encoded)
    result = L2Definitions(**definitions)
    if expected_hashes is not None:
        _require(isinstance(expected_hashes, Mapping) and set(expected_hashes) == set(values),
                 'expected hashes must cover all three definitions')
        for kind, digest in result.hashes.items():
            _require(expected_hashes[kind] == digest, f'{kind} content hash mismatch')
    return result


def load_l2_definitions(*, profile_path: str | Path | None = None, map_path: str | Path | None = None,
                        scenario_path: str | Path | None = None, expected_hashes=None):
    paths = {'profile': profile_path, 'map': map_path, 'scenario': scenario_path}
    try:
        values = {kind: _read_json(Path(path) if path is not None else
                  files('bedwars_arena').joinpath(_DATA, _BUILTIN[kind])) for kind, path in paths.items()}
    except L1DefinitionError as error:
        raise L2DefinitionError(str(error)) from error
    return validate_l2_definitions(values['profile'], values['map'], values['scenario'],
                                   expected_hashes=expected_hashes)


def require_l2_handlers(definitions):
    """Require the registered definitions supported by the formal L2 entry.

    Other valid bundles can still be used with explicit temporary limits, but
    have not been registered for the standard match configuration.
    """
    if not isinstance(definitions, L2Definitions):
        raise L2DefinitionError('Expected L2 definitions')
    # Import lazily: l2_state also imports this module to validate definitions.
    from .l2_state import l2_definition_ref, load_formal_l2_limits, validate_limits

    limits = validate_limits(load_formal_l2_limits())
    if l2_definition_ref(definitions) != limits['formal_definition_ref']:
        raise L2DefinitionError('Definitions are not registered for formal L2 matches')
