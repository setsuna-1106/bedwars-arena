"""L2 initial and recoverable boundaries, without a gameplay tick processor.

The existing ChangeSet/scheduler provide atomic plans and ordering. This module
only constructs and validates boundaries; it never exposes a runnable L2 world.
"""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import lru_cache
import json
import math
from pathlib import Path
import random
import re
from threading import Lock
from uuid import uuid4

from ._l2_data_native import owned_json_object_changes, plain_state_json, scan_terrain
from .definitions import _center_box, _inside, _overlap, _rect
from .geometry_work import (charge, charge_visits, counted, geometry_budget_allows, geometry_delta,
                            geometry_snapshot, replay_geometry, unmetered_geometry)
from .l2_capacity import (ACTIVE_FIELDS, HISTORY_FIELDS, TRANSACTION_FIELDS, _EMPTY_FEEDBACK_SIZE, _HistorySizes, _appended_message_items, add_pending_feedback_fact,
                          cached_active_sizes, enforce_active_limits, enforce_history_limits, pending_feedback_base,
                          pending_feedback_utf8_sizes, transaction_usage)
from .l2_definitions import L2Definitions, validate_l2_definitions
from .l2_feedback_index import _FeedbackIndex
from .messages import FactEvent, Intent, PHASES, ScheduledTask, fact_from_dict
from .player import _fields, _number
from .scheduler import _json
from .team import BedState, BedStatus, TeamState
from .time import MAX_SAFE_INTEGER, identifier, integer
from .transactions import ChangeSet, apply_plan, schedule
from .world_state import RNG_STREAMS, _id, _seed_states, _terrain_key, runtime_info

LIMIT_KEYS = {'schema_version', 'purpose', 'active_scheduled_tasks', 'pending_intents',
              'ground_entities', 'other_entities', 'seen_messages_and_requests',
              'work_items_per_tick', 'input_bytes_per_player_per_round',
              'public_references_per_team', 'pending_feedback_per_player'}
ID_PATTERN = re.compile(r'i[0-9a-f]{16}')
_TASK_FIELDS = {
    'generator_spawn': ('generator_id','schedule_id'),
    'respawn': ('player_id','life_index','respawn_at'),
    'natural_regeneration': ('player_id','life_index','schedule_id'),
    'expire_l2_effect': ('player_id','life_index','effect_id'),
    'expire_ground_item': ('entity_id',),
    'expire_arrow': ('entity_id',),
    'explode_tnt': ('entity_id',),
    'global_bed_destruction': (),
    'game_end': (),
}
_UNSET = object()
_MESSAGE_CACHE_MAX_ENTRIES=65536
_MESSAGE_CACHE_MAX_CHARS=512
_message_cache={}
_message_cache_lock=Lock()


@lru_cache(maxsize=1)
def _registered_formal_limits():
    path=Path(__file__).resolve().parent.parent/'data'/'l2'/'execution-limits-standard-v1.json'
    return json.loads(path.read_text(encoding='utf-8'))


def load_formal_l2_limits():
    """Return a detached copy of the registered, definition-bound profile."""
    return deepcopy(_registered_formal_limits())


def _decode_ledger_message(encoded):
    """Validate content independent of a world's current IDs and references."""
    raw=json.loads(encoded)
    if not isinstance(raw,dict) or _json(raw)!=encoded:
        raise ValueError('Invalid message ledger')
    category=raw['category']
    task=None
    if category=='task': task=ScheduledTask.from_dict(raw)
    elif category=='intent': Intent.from_dict(raw)
    elif category=='fact': fact_from_dict(raw)
    else: raise ValueError('Invalid message category')
    cause=raw.get('caused_by')
    return (raw['id'],category,raw['commit_id'] if category=='fact' else None,
            None if cause is None else cause['id'],raw.get('happened_at'),raw['kind'],
            raw.get('created_at'),raw.get('phase'),task)


def _inspect_ledger_message(encoded):
    """Memoize only bounded immutable metadata; keep a fixed process-wide ceiling."""
    if type(encoded) is not str or len(encoded)>_MESSAGE_CACHE_MAX_CHARS:
        return _decode_ledger_message(encoded)
    cached=_message_cache.get(encoded)
    if cached is not None: return cached
    result=_decode_ledger_message(encoded)
    # Retain the first entries rather than continually evicting them when a
    # long match scans a ledger larger than the cache on every validation.
    with _message_cache_lock:
        if len(_message_cache)<_MESSAGE_CACHE_MAX_ENTRIES:
            _message_cache.setdefault(encoded,result)
    return result


def validate_limits(limits):
    if not isinstance(limits, dict) or not LIMIT_KEYS.issubset(limits):
        raise ValueError('Explicit L2 execution limits are required')
    version=limits.get('schema_version')
    if type(version) is not int or version not in (1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20):
        raise ValueError('Unsupported L2 execution limits schema')
    if limits.get('purpose') != ('formal' if version==20 else 'temporary_test'):
        if version<20:raise ValueError('Only explicitly marked temporary_test limits are supported')
        raise ValueError('Schema 20 requires the registered formal L2 execution limits')
    expected=LIMIT_KEYS if version==1 else LIMIT_KEYS | {'history_limits'}
    if version>=3:
        expected=expected | {'active_limits','ground_units','public_reference_bytes_per_team',
                             'pending_feedback_bytes_per_player'}
    if version>=4:
        expected=expected | {'transaction_limits'}
    if version>=5:
        expected=expected | {'geometry_work_per_tick'}
    if version>=6:
        expected=expected | {'observation_geometry_work_per_round'}
    if version>=7:
        expected=expected | {'match_snapshot_utf8_bytes'}
    if version>=8:
        expected=expected | {'input_shape_limits'}
    if version>=9:
        expected=expected | {'snapshot_index_limits'}
    if version>=10:
        expected=expected | {'frame_record_limits'}
    if version>=11:
        expected=expected | {'input_record_counts'}
    if version>=12:
        expected=expected | {'external_input_binding'}
    if version>=13:
        expected=expected | {'input_capture_utf8_bytes'}
    if version>=14:
        expected=expected | {'round_record_utf8_bytes'}
    if version>=15:
        expected=expected | {'external_record_utf8_bytes'}
    if version>=16:
        expected=expected | {'external_round_binding'}
    if version>=17:
        expected=expected | {'input_aggregate_limits'}
    if version>=18:
        expected=expected | {'geometry_accounting_revision'}
    if version>=20:
        expected=expected | {'formal_profile_id','formal_definition_ref',
                             'policy_session_utf8_bytes_per_player','policy_diagnostic_utf8_bytes_per_player'}
    if set(limits) != expected:
        raise ValueError('Explicit L2 execution limits are required')
    for key in LIMIT_KEYS - {'schema_version', 'purpose'}:
        integer(limits[key], key, 1)
    if version>=2:
        history=limits['history_limits']
        if not isinstance(history,dict) or set(history)!=set(HISTORY_FIELDS):
            raise ValueError('Explicit L2 history limits are required')
        for name,values in history.items():
            if not isinstance(values,dict) or set(values)!={'count','utf8_bytes'}:
                raise ValueError('Explicit L2 history count and byte limits are required')
            for metric,value in values.items(): integer(value,f'{name} {metric}')
    if version>=3:
        active=limits['active_limits']
        if not isinstance(active,dict) or set(active)!=set(ACTIVE_FIELDS):
            raise ValueError('Explicit L2 active limits are required')
        for name,values in active.items():
            if not isinstance(values,dict) or set(values)!={'count','utf8_bytes'}:
                raise ValueError('Explicit L2 active count and byte limits are required')
            for metric,value in values.items(): integer(value,f'{name} {metric}')
        for key in ('ground_units','public_reference_bytes_per_team','pending_feedback_bytes_per_player'):
            integer(limits[key],key)
    if version>=4:
        transaction=limits['transaction_limits']
        if not isinstance(transaction,dict) or set(transaction)!=set(TRANSACTION_FIELDS):
            raise ValueError('Explicit L2 transaction limits are required')
        for name,value in transaction.items(): integer(value,f'transaction {name}')
    if version>=5:
        integer(limits['geometry_work_per_tick'],'geometry work per tick')
    if version>=6:
        integer(limits['observation_geometry_work_per_round'],'observation geometry work per round')
    if version>=7:
        integer(limits['match_snapshot_utf8_bytes'],'match snapshot utf8 bytes')
    if version>=8:
        shape=limits['input_shape_limits']
        names={'requests_per_packet','payload_depth','container_items','string_utf8_bytes','request_utf8_bytes'}
        if not isinstance(shape,dict) or set(shape)!=names:
            raise ValueError('Explicit L2 input shape limits are required')
        for name,value in shape.items():integer(value,f'input shape {name}')
    if version>=9:
        index=limits['snapshot_index_limits']
        if not isinstance(index,dict) or set(index)!={'count','utf8_bytes'}:
            raise ValueError('Explicit L2 snapshot index count and byte limits are required')
        for name,value in index.items():integer(value,f'snapshot index {name}')
    if version>=10:
        frames=limits['frame_record_limits']
        if not isinstance(frames,dict) or set(frames)!={'count','utf8_bytes'}:
            raise ValueError('Explicit L2 frame record count and byte limits are required')
        for name,value in frames.items():integer(value,f'frame record {name}')
    if version>=11:
        records=limits['input_record_counts']
        if not isinstance(records,dict) or set(records)!={'rounds','external_inputs'}:
            raise ValueError('Explicit L2 input record count limits are required')
        for name,value in records.items():integer(value,f'input record {name}')
    if version>=12 and limits['external_input_binding']!='trusted_seat_v1':
        raise ValueError('Explicit L2 trusted external input seat binding is required')
    if version>=13:
        integer(limits['input_capture_utf8_bytes'],'input capture utf8 bytes')
    if version>=14:
        integer(limits['round_record_utf8_bytes'],'round record utf8 bytes')
    if version>=15:
        integer(limits['external_record_utf8_bytes'],'external record utf8 bytes')
    if version>=16 and limits['external_round_binding']!='trusted_round_v1':
        raise ValueError('Explicit L2 trusted external decision binding is required')
    if version>=17:
        aggregate=limits['input_aggregate_limits']
        if not isinstance(aggregate,dict) or set(aggregate)!={'player_round_utf8_bytes','round_utf8_bytes'}:
            raise ValueError('Explicit L2 aggregate input byte limits are required')
        for name,value in aggregate.items():integer(value,f'aggregate input {name}')
        if (aggregate['player_round_utf8_bytes']<2*limits['input_capture_utf8_bytes'] or
                aggregate['round_utf8_bytes']<12*aggregate['player_round_utf8_bytes']):
            raise ValueError('L2 aggregate input limits do not reserve every seat and fallback')
    if version>=18:
        required_revision=2 if version==18 else 3
        if (type(limits['geometry_accounting_revision']) is not int or
                limits['geometry_accounting_revision']!=required_revision):
            raise ValueError(f'Explicit L2 geometry accounting revision {required_revision} is required')
    if version>=20:
        for key in ('policy_session_utf8_bytes_per_player','policy_diagnostic_utf8_bytes_per_player'):
            integer(limits[key],key,1)
        if limits!=_registered_formal_limits():
            raise ValueError('Unregistered or modified formal L2 execution limits')
    return deepcopy(limits)


@lru_cache(maxsize=32)
def _verified_reference(definitions):
    if not isinstance(definitions, L2Definitions):
        raise ValueError('Expected L2Definitions')
    checked = validate_l2_definitions(definitions.profile.data, definitions.map.data,
                                      definitions.scenario.data, expected_hashes=definitions.hashes)
    if checked != definitions:
        raise ValueError('Inconsistent L2 definitions')
    return _json({kind: {'id': getattr(definitions, kind).id, 'version': getattr(definitions, kind).version,
                         'sha256': getattr(definitions, kind).sha256}
                  for kind in ('profile', 'map', 'scenario')})


def l2_definition_ref(definitions):
    return json.loads(_verified_reference(definitions))


def _task(state, kind, due, phase, order, payload, limits):
    task = ScheduledTask.create(task_id=_id(state['execution']), kind=kind, created_at=0,
                                execute_at=due, phase=phase, source_order=order, payload=payload)
    schedule(state, task, limits)


def _effect(state, pid, life_index, kind, duration, order, limits, *, source):
    integer(duration, 'effect duration', 1)
    effect_id = _id(state['execution'])
    effect = {'effect_id':effect_id, 'effect_type':kind, 'source':source,
              'level':1 if kind in ('speed','mining_fatigue') else None,
              'expires_at':duration, 'next_trigger_at':None}
    _task(state, 'expire_l2_effect', duration, 0, order,
          {'player_id':pid, 'life_index':life_index, 'effect_id':effect_id}, limits)
    return effect


def create_l2_state(definitions, *, seed, limits, match_id=None, preset=None):
    """Create a validated tick-zero L2 boundary with explicit capacity limits."""
    reference = l2_definition_ref(definitions)
    limits = validate_limits(limits)
    if limits['purpose']=='formal' and limits['formal_definition_ref']!=reference:
        raise ValueError('Formal L2 execution limits do not match the definitions')
    profile, map_data, scenario = definitions.profile.data, definitions.map.data, definitions.scenario.data
    match_id = uuid4().hex if match_id is None else identifier(match_id, 'match_id')
    preset = {} if preset is None else deepcopy(preset)
    if not isinstance(preset, dict) or preset.keys() - {'source','players','beds','containers','ground_items','entities',
                                                        'teams','generators'}:
        raise ValueError('Unknown L2 preset field')
    for key in ('players', 'beds', 'containers', 'teams', 'generators'):
        if not isinstance(preset.get(key, {}), dict):
            raise ValueError(f'Invalid preset {key}')
    for key in ('ground_items', 'entities'):
        if not isinstance(preset.get(key, []), list):
            raise ValueError(f'Invalid preset {key}')
    if preset.get('source') is not None:
        identifier(preset['source'], 'preset source')
    entries = {row['player_id']:row['team_id'] for row in scenario['players']}
    team_defs = {team['team_id']:team for team in map_data['teams']}
    if (preset.get('players', {}).keys() - entries.keys() or preset.get('beds', {}).keys() - team_defs.keys() or
            preset.get('containers', {}).keys() - team_defs.keys() or preset.get('teams', {}).keys() - team_defs.keys()):
        raise ValueError('Unknown player or team in preset')
    generator_ids = {row['generator_id'] for row in map_data['generators']}
    if preset.get('generators', {}).keys() - generator_ids:
        raise ValueError('Unknown generator in preset')
    execution = {'version':3, 'next_id':1, 'revision':0, 'cursor':{'tick':0,'phase':90},
                 'pending_tasks':[], 'pending_intents':[], 'seen_messages':{}, 'cancelled':[],
                 'pending_requests':[], 'request_records':{}, 'round':None, 'round_history':{},
                 'action_outcomes':{}, 'packet_errors':{}, 'pending_deaths':[], 'diagnostics':[],
                 'rng_seed_hex':f'{seed:016x}' if type(seed) is int and 0 <= seed < 2**64 else '',
                 'rng_states':_seed_states(seed), 'log_cursor':0,
                 'attributed_beds':{team:0 for team in team_defs}}
    state = {'match_id':match_id, 'definition_ref':reference, 'tick':0, 'players':{}, 'teams':{},
             'terrain':{}, 'generators':{}, 'containers':{}, 'entities':{}, 'execution':execution,
             'execution_limits':limits, 'result':None, 'preset_source':preset.get('source')}
    for island in map_data['terrain']['islands']:
        bounds = island['bounds']
        for x in range(bounds['min_x'], bounds['max_x']):
            for z in range(bounds['min_z'], bounds['max_z']):
                state['terrain'][_terrain_key(x,-1,z)] = {'instance_id':_id(execution), 'kind':'original'}
    for team_id in team_defs:
        present = preset.get('beds', {}).get(team_id, True)
        if type(present) is not bool:
            raise ValueError('Preset bed must be boolean')
        team = TeamState.initial(team_id, t0=0)
        if not present:
            team = TeamState(team_id, BedState(BedStatus.DESTROYED, 0))
        state['teams'][team_id] = team.to_dict()
        state['containers'][team_id] = {'team_id':team_id, 'inventory':deepcopy(preset.get('containers', {}).get(team_id, {}))}
    initial_facts = []
    commit_id = _id(execution)
    for order, entry in enumerate(scenario['players']):
        pid, team_id = entry['player_id'], entry['team_id']
        override = preset.get('players', {}).get(pid, {})
        allowed = {'x','z','facing_x','facing_z','inventory','held_item','health','absorption',
                   'armor_tier','axe_tier','pickaxe_tier','protection_ticks','effects'}
        if not isinstance(override, dict) or override.keys() - allowed:
            raise ValueError('Invalid L2 player preset')
        team = team_defs[team_id]
        position = {'x':override.get('x',team['spawn']['x']), 'z':override.get('z',team['spawn']['z']),
                    'facing_x':override.get('facing_x',team['facing']['x']),
                    'facing_z':override.get('facing_z',team['facing']['z']),
                    'velocity_x':0.0, 'velocity_z':0.0, 'knockback_x':0.0, 'knockback_z':0.0}
        inventory = deepcopy(override.get('inventory',profile['inventory']['initial_items']))
        protection = override.get('protection_ticks',profile['life']['protection_duration_ticks'])
        integer(protection, 'protection_ticks')
        effects = []
        if protection:
            effects.append(_effect(state,pid,1,'spawn_protection',protection,order,limits,
                                   source={'kind':'system','source_id':'spawn'}))
        extra = override.get('effects', [])
        if not isinstance(extra, list):
            raise ValueError('Preset effects must be an array')
        for spec in extra:
            if not isinstance(spec,dict) or set(spec) != {'kind','duration_ticks'} or spec['kind'] not in ('speed','invisibility','absorption','mining_fatigue'):
                raise ValueError('Invalid preset effect')
            effects.append(_effect(state,pid,1,spec['kind'],spec['duration_ticks'],order,limits,
                                   source={'kind':'preset','source_id':'training'}))
        regen_id = _id(execution)
        regen_at = profile['life']['regeneration_interval_ticks']
        _task(state,'natural_regeneration',regen_at,55,order,
              {'player_id':pid,'life_index':1,'schedule_id':regen_id},limits)
        state['players'][pid] = {
            'player_id':pid, 'team_id':team_id, 'life_index':1,
            'stats':{'kills':0,'deaths':0,'final_kills':0,'final_deaths':0},
            'progression':{'armor_tier':override.get('armor_tier',0), 'shears_unlocked':True,
                           'axe_tier':override.get('axe_tier'), 'pickaxe_tier':override.get('pickaxe_tier')},
            'cooldowns':{},
            'life':{'kind':'alive', 'born_at':0, 'spatial':position,
                    'vitality':{'health':override.get('health',profile['combat']['max_hp']),
                                'absorption':override.get('absorption',0)},
                    'inventory':inventory, 'held_item':override.get('held_item',profile['inventory']['initial_held_item']),
                    'effects':effects, 'regeneration':{'next_trigger_at':regen_at,'schedule_id':regen_id},
                    'movement':None, 'interaction':None, 'last_attacker':None}}
        fact = FactEvent.create(fact_id=_id(execution),commit_id=commit_id,kind='player_spawned',
                                happened_at=0,phase=0,payload={'player_id':pid,'life_index':1}).to_dict()
        execution['seen_messages'][fact['id']] = _json(fact)
        initial_facts.append(fact)
    for team_id in team_defs:
        spec = preset.get('teams', {}).get(team_id, {})
        if not isinstance(spec,dict) or spec.keys() - {'upgrades','trap_queue'}:
            raise ValueError('Invalid preset team fields')
        if not spec:
            continue
        upgrades = spec.get('upgrades', {})
        from .l2_upgrades import PRICE_KEYS
        if not isinstance(upgrades,dict) or upgrades.keys() - PRICE_KEYS.keys():
            raise ValueError('Invalid preset team upgrades')
        for upgrade in sorted(upgrades):
            level = integer(upgrades[upgrade], 'preset upgrade level', 1)
            if level > len(profile['upgrades'][PRICE_KEYS[upgrade]]):
                raise ValueError('Preset upgrade level exceeds supported maximum')
            state['teams'][team_id]['upgrades'][upgrade] = level
            fact = FactEvent.create(fact_id=_id(execution),commit_id=commit_id,kind='team_upgrade_preset',
                happened_at=0,phase=0,payload={'team_id':team_id,'upgrade':upgrade,'level':level}).to_dict()
            execution['seen_messages'][fact['id']] = _json(fact)
            initial_facts.append(fact)
        traps = spec.get('trap_queue', [])
        if not isinstance(traps,list) or len(traps)>profile['traps']['capacity']:
            raise ValueError('Invalid preset trap queue')
        from .l2_traps import PUBLIC_TO_INTERNAL
        for trap in traps:
            if (not isinstance(trap,dict) or set(trap)!={'trap_type','purchased_by'} or
                    not isinstance(trap['trap_type'],str) or not isinstance(trap['purchased_by'],str) or
                    trap['trap_type'] not in PUBLIC_TO_INTERNAL or entries.get(trap['purchased_by'])!=team_id):
                raise ValueError('Invalid preset trap')
            trap_id = _id(execution)
            state['teams'][team_id]['trap_queue'].append({'trap_id':trap_id,
                'trap_type':PUBLIC_TO_INTERNAL[trap['trap_type']],'purchased_by':trap['purchased_by'],'purchased_at':0})
            fact = FactEvent.create(fact_id=_id(execution),commit_id=commit_id,kind='trap_preset',
                happened_at=0,phase=0,payload={'team_id':team_id,'trap_id':trap_id,
                                              'trap_type':trap['trap_type'],'purchased_by':trap['purchased_by']}).to_dict()
            execution['seen_messages'][fact['id']] = _json(fact)
            initial_facts.append(fact)
    for order, definition in enumerate(map_data['generators']):
        gid = definition['generator_id']
        due = profile['generators'][definition['kind']]['first_spawn_ticks']
        overrides = preset.get('generators', {})
        has_override = gid in overrides
        if has_override:
            override = overrides[gid]
            if not isinstance(override,dict) or set(override)!={'next_spawn_at'}:
                raise ValueError('Invalid preset generator schedule')
            due = integer(override['next_spawn_at'], 'preset next_spawn_at', 1)
        schedule_id = _id(execution)
        state['generators'][gid] = {'generator_id':gid,'next_spawn_at':due,'schedule_id':schedule_id}
        _task(state,'generator_spawn',due,25,order,{'generator_id':gid,'schedule_id':schedule_id},limits)
        if has_override:
            fact = FactEvent.create(fact_id=_id(execution),commit_id=commit_id,kind='generator_schedule_preset',
                happened_at=0,phase=0,payload={'generator_id':gid,'next_spawn_at':due}).to_dict()
            execution['seen_messages'][fact['id']] = _json(fact)
            initial_facts.append(fact)
    for kind, due, phase in (('global_bed_destruction',profile['schedule']['global_bed_destruction_tick'],50),
                             ('game_end',profile['schedule']['game_end_tick'],90)):
        _task(state,kind,due,phase,0,{},limits)
    for spec in preset.get('ground_items', []):
        if not isinstance(spec,dict) or set(spec) != {'item_key','quantity','x','z'}:
            raise ValueError('Invalid preset ground item')
        item, quantity = spec['item_key'], integer(spec['quantity'], 'quantity', 1)
        if item not in profile['container']['allowed_items']:
            raise ValueError('Invalid preset ground item type')
        batch_id=_id(execution)
        while quantity:
            count = min(quantity,profile['ground_items']['entity_limit']); quantity -= count
            entity_id = _id(execution)
            due = profile['ground_items']['lifetime_ticks']
            state['entities'][entity_id] = {'entity_id':entity_id,'kind':'ground_item','item_key':item,
                'quantity':count,'spatial':{'x':spec['x'],'z':spec['z'],'y':profile['ground_items']['center_y']},
                'created_at':0,'pickup_ready_at':0,'expires_at':due,
                'source':{'kind':'preset','source_id':'training','batch_id':batch_id}}
            _task(state,'expire_ground_item',due,0,0,{'entity_id':entity_id},limits)
            fact = FactEvent.create(fact_id=_id(execution),commit_id=commit_id,kind='ground_item_preset',
                happened_at=0,phase=0,payload={'entity_id':entity_id,'item':item,'quantity':count,'batch_id':batch_id}).to_dict()
            execution['seen_messages'][fact['id']] = _json(fact)
            initial_facts.append(fact)
    for spec in preset.get('entities', []):
        if not isinstance(spec,dict) or spec.get('kind') not in ('arrow','tnt') or spec.get('player_id') not in entries:
            raise ValueError('Invalid preset independent entity')
        kind = spec['kind']
        required = {'kind','player_id','x','z'} | ({'direction_x','direction_z'} if kind == 'arrow' else set())
        if set(spec) != required:
            raise ValueError('Invalid preset entity fields')
        entity_id = _id(execution)
        source = {'player_id':spec['player_id'],'life_index':1,'team_id':entries[spec['player_id']]}
        if kind == 'arrow':
            dx,dz = _number(spec['direction_x'],'direction_x'),_number(spec['direction_z'],'direction_z')
            length = math.hypot(dx,dz)
            if not math.isfinite(length) or length == 0:
                raise ValueError('Arrow direction must be nonzero')
            due = profile['arrow']['expires_after_ticks']
            speed = profile['arrow']['speed_per_tick']
            state['entities'][entity_id] = {'entity_id':entity_id,'kind':kind,'created_at':0,'expires_at':due,
                'spatial':{'x':spec['x'],'z':spec['z'],'velocity_x':dx/length*speed,'velocity_z':dz/length*speed},
                'source':source}
            _task(state,'expire_arrow',due,0,0,{'entity_id':entity_id},limits)
        else:
            if type(spec['x']) is not int or type(spec['z']) is not int:
                raise ValueError('TNT target must be an integer grid cell')
            if _terrain_key(spec['x'],-1,spec['z']) not in state['terrain']:
                raise ValueError('Invalid TNT position')
            due = profile['tnt']['fuse_ticks']
            state['entities'][entity_id] = {'entity_id':entity_id,'kind':kind,'created_at':0,
                'detonate_at':due,'cell':{'x':spec['x'],'z':spec['z']},'source':source}
            _task(state,'explode_tnt',due,45,0,{'entity_id':entity_id},limits)
        fact = FactEvent.create(fact_id=_id(execution),commit_id=commit_id,kind=f'{kind}_preset',
            happened_at=0,phase=0,payload={'entity_id':entity_id,'source':source}).to_dict()
        execution['seen_messages'][fact['id']] = _json(fact)
        initial_facts.append(fact)
    execution['log_cursor'] = len(initial_facts)
    validate_l2_state(state,definitions,boundary=True)
    return state, tuple(deepcopy(initial_facts))


def _inventory(inventory, profile, capacity, *, chest=False):
    if not isinstance(inventory,dict):
        raise ValueError('Invalid inventory')
    catalog = profile['inventory']['items']
    if inventory.keys() - catalog.keys():
        raise ValueError('Unknown inventory item')
    slots = 0
    for item,count in inventory.items():
        integer(count, 'item quantity', 1)
        if chest and not catalog[item]['store_in_team_chest']:
            raise ValueError('Item cannot be stored in team chest')
        limit = catalog[item]['stack_limit']
        slots += (count + limit - 1) // limit
    if slots > capacity:
        raise ValueError('Inventory exceeds capacity')
    return slots


def _unique_instance(value, instances, next_id, terrain_ids=()):
    # A canonical built-in instance ID is already a valid identifier. Retain
    # the full check and its diagnostics for every noncanonical input.
    if type(value) is not str or not ID_PATTERN.fullmatch(value):
        identifier(value, 'instance id')
        if not ID_PATTERN.fullmatch(value):
            raise ValueError('Duplicate or unallocated instance ID')
    if int(value[1:],16) >= next_id or value in instances or value in terrain_ids:
        raise ValueError('Duplicate or unallocated instance ID')
    instances.add(value)


def _past_due(due, phase, cursor):
    """At a phase boundary, peers due in that phase may still be processed.

    The engine must finish the phase before advancing its cursor. At a complete
    tick boundary, tasks due in that tick can no longer remain pending.
    """
    return (due, phase) < (cursor['tick'], cursor['phase'])


def _next_player_deadline(life):
    if life['kind']=='alive':
        return min((life['regeneration']['next_trigger_at'],55),
                   min(((effect['expires_at'],0) for effect in life['effects']),default=(MAX_SAFE_INTEGER,90)))
    if life['kind']=='respawning':return life['respawn_at'],10
    return MAX_SAFE_INTEGER,90


def _validate_spatial(spatial, profile):
    _fields(spatial,('x','z','facing_x','facing_z','velocity_x','velocity_z','knockback_x','knockback_z'),'spatial')
    for key,value in spatial.items(): _number(value,key)
    if not math.isclose(math.hypot(spatial['facing_x'],spatial['facing_z']),1,rel_tol=1e-9,abs_tol=1e-9):
        raise ValueError('Facing must be a unit vector')
    if math.hypot(spatial['knockback_x'],spatial['knockback_z']) > profile['physics']['knockback_speed_cap'] + 1e-9:
        raise ValueError('Knockback exceeds cap')


def _revalidate_player_motion(player, previous, profile):
    """Validate a replacement position against the rest of the proven life."""
    if previous['life']['kind'] != 'alive' or type(player) is not dict or player.keys() != previous.keys():
        return False
    if any(player[key] is not value for key,value in previous.items() if key!='life'):
        return False
    life, old_life = player['life'], previous['life']
    if (type(life) is not dict or life.keys()!=old_life.keys()
            or any(life[key] is not value for key,value in old_life.items() if key!='spatial')):
        return False
    _validate_spatial(life['spatial'],profile)
    return True


def _validate_live_action(action, channel, tick, instances, next_id):
    if action is None:
        return
    _fields(action,('action_id','kind','target','params','started_at','progress','phase'),'action')
    _unique_instance(action['action_id'],instances,next_id)
    identifier(action['kind'],'action kind'); identifier(action['phase'],'action phase')
    integer(action['started_at'],'action start')
    _number(action['progress'],'action progress',minimum=0)
    if action['started_at'] > tick or not isinstance(action['params'],dict):
        raise ValueError('Invalid action state')
    if channel == 'movement':
        if action['kind'] != 'move' or action['target'] is not None or set(action['params']) != {'x','z'}:
            raise ValueError('Invalid L2 movement action')
        for value in action['params'].values(): _number(value,'movement direction')
    elif action['kind'] not in ('attack','break_block','break_bed','place_block','chest_transfer',
                                 'consume','shoot','place_tnt') or not (
                                     action['target'] is None or isinstance(action['target'],dict)):
        raise ValueError('Invalid L2 interaction action')
    elif action['kind'] in ('break_block','place_block'):
        from bedwars_arena.interfaces.l2_actions import request_error
        if request_error({'request_id':'state-check','kind':action['kind'],'payload':action['params']}) is not None:
            raise ValueError('Invalid L2 building action parameters')
        if action['kind']=='place_block':
            if action['target']!=action['params']: raise ValueError('Invalid L2 placement target')
        else:
            target=action['target']
            _fields(target,('x','z','layer','instance_id','material'),'L2 block target')
            if (any(type(target[key]) is not int or abs(target[key])>MAX_SAFE_INTEGER for key in ('x','z')) or
                    target['layer'] not in ('bridge','wall') or target['material'] not in ('wool','wood','end_stone') or
                    not isinstance(target['instance_id'],str) or not ID_PATTERN.fullmatch(target['instance_id']) or
                    int(target['instance_id'][1:],16)>=next_id or type(action['progress']) is not int):
                raise ValueError('Invalid L2 block target or work progress')


_CONTROL_FIELDS = frozenset(('spatial','held_item','movement','interaction'))


def _revalidate_player_controls(player, proof, profile, now, instances, next_id):
    """Reuse the lifetime proof when only the control channels may differ."""
    previous, prior_ids, _ = proof
    prior = previous['life']
    if prior['kind'] != 'alive' or type(player) is not dict or player.keys() != previous.keys():
        return None
    if any(player[key] is not value for key,value in previous.items() if key!='life'):
        return None
    life = player['life']
    if (type(life) is not dict or life.keys() != prior.keys() or
            any(life[key] is not value for key,value in prior.items() if key not in _CONTROL_FIELDS)):
        return None
    channels = ('movement','interaction')
    stable = prior_ids.difference(prior[channel]['action_id'] for channel in channels if prior[channel] is not None)
    if not instances.isdisjoint(stable):
        return None
    if life['spatial'] is not prior['spatial']:
        _validate_spatial(life['spatial'],profile)
    if life['held_item'] is not None and life['held_item'] not in life['inventory']:
        raise ValueError('Held item missing from inventory')
    seen = instances.copy()
    instances.update(stable)
    for channel in channels:
        action = life[channel]
        if action is not None and action is prior[channel]:
            _unique_instance(action['action_id'],instances,next_id)
        else:
            _validate_live_action(action,channel,now,instances,next_id)
    return instances - seen


def _validate_player(player, profile, cursor, instances, next_id):
    tick = cursor['tick']
    _fields(player, ('player_id','team_id','life_index','stats','progression','cooldowns','life'), 'player')
    identifier(player['player_id'], 'player_id'); identifier(player['team_id'], 'team_id')
    integer(player['life_index'], 'life_index', 1)
    _fields(player['stats'], ('kills','deaths','final_kills','final_deaths'), 'stats')
    for value in player['stats'].values(): integer(value, 'statistic')
    progress = player['progression']
    _fields(progress, ('armor_tier','shears_unlocked','axe_tier','pickaxe_tier'), 'progression')
    if type(progress['armor_tier']) is not int or progress['armor_tier'] not in (0,1,2) or progress['shears_unlocked'] is not True:
        raise ValueError('Invalid L2 equipment progression')
    for key in ('axe_tier','pickaxe_tier'):
        if progress[key] is not None and (type(progress[key]) is not int or progress[key] not in (1,2)):
            raise ValueError('Invalid L2 tool progression')
    if not isinstance(player['cooldowns'],dict) or player['cooldowns'].keys() - {'attack','hurt'}:
        raise ValueError('Invalid cooldowns')
    for value in player['cooldowns'].values(): integer(value, 'cooldown')
    life = player['life']
    if not isinstance(life,dict) or life.get('kind') not in ('alive','respawning','eliminated'):
        raise ValueError('Invalid life branch')
    if life['kind'] == 'respawning':
        _fields(life,('kind','died_at','respawn_at'),'respawning')
        integer(life['died_at'],'died_at'); integer(life['respawn_at'],'respawn_at',1)
        if (life['died_at'] > tick or life['respawn_at'] <= life['died_at'] or
                _past_due(life['respawn_at'],10,cursor)):
            raise ValueError('Invalid respawn interval')
        return
    if life['kind'] == 'eliminated':
        _fields(life,('kind','eliminated_at','reason'),'eliminated')
        integer(life['eliminated_at'],'eliminated_at')
        if life['eliminated_at'] > tick or life['reason'] != 'final_death':
            raise ValueError('Invalid elimination')
        return
    _fields(life,('kind','born_at','spatial','vitality','inventory','held_item','effects',
                  'regeneration','movement','interaction','last_attacker'),'alive')
    integer(life['born_at'],'born_at')
    if life['born_at'] > tick: raise ValueError('Birth lies in future')
    _validate_spatial(life['spatial'],profile)
    vitality = life['vitality']
    _fields(vitality,('health','absorption'),'vitality')
    _number(vitality['health'],'health',minimum=0,maximum=profile['combat']['max_hp'])
    _number(vitality['absorption'],'absorption',minimum=0,maximum=profile['consumables']['golden_apple_absorption'])
    if vitality['health'] <= 0: raise ValueError('Alive health must be positive')
    inventory = life['inventory']
    _inventory(inventory,profile,profile['inventory']['stack_capacity'])
    if life['held_item'] is not None and life['held_item'] not in inventory:
        raise ValueError('Held item missing from inventory')
    if sum(inventory.get(sword,0) for sword in ('wooden_sword','iron_sword','diamond_sword')) != 1 or inventory.get('shears') != 1 or inventory.get('bow',0) > 1:
        raise ValueError('Invalid owned equipment')
    for kind in ('axe','pickaxe'):
        owned = [tier for tier in (1,2) if inventory.get(f'{kind}_{tier}',0)]
        expected = [] if progress[f'{kind}_tier'] is None else [progress[f'{kind}_tier']]
        if owned != expected or any(inventory.get(f'{kind}_{tier}',0) != 1 for tier in owned):
            raise ValueError('Tool item disagrees with progression')
    if not isinstance(life['effects'],list): raise ValueError('Invalid effects')
    kinds = set(); source_keys = set()
    for effect in life['effects']:
        _fields(effect,('effect_id','effect_type','source','level','expires_at','next_trigger_at'),'effect')
        _unique_instance(effect['effect_id'],instances,next_id)
        kind = effect['effect_type']
        if kind not in ('spawn_protection','speed','invisibility','absorption','mining_fatigue'):
            raise ValueError('Invalid L2 effect')
        _fields(effect['source'],('kind','source_id'),'effect source')
        identifier(effect['source']['kind'],'effect source kind'); identifier(effect['source']['source_id'],'effect source id')
        source_key = (kind,effect['source']['kind'],effect['source']['source_id'])
        if source_key in source_keys or kind == 'absorption' and kind in kinds:
            raise ValueError('Duplicate L2 effect source')
        source_keys.add(source_key); kinds.add(kind)
        expected_level = 1 if kind in ('speed','mining_fatigue') else None
        if type(effect['level']) is not type(expected_level) or effect['level'] != expected_level or effect['next_trigger_at'] is not None:
            raise ValueError('Invalid L2 effect metadata')
        integer(effect['expires_at'],'effect expiry',1)
        if _past_due(effect['expires_at'], 0, cursor): raise ValueError('Expired effect remains active')
    if vitality['absorption'] > 0 and 'absorption' not in kinds:
        raise ValueError('Absorption must have an active effect')
    regen = life['regeneration']
    _fields(regen,('next_trigger_at','schedule_id'),'regeneration')
    integer(regen['next_trigger_at'],'next regeneration',1)
    if _past_due(regen['next_trigger_at'], 55, cursor): raise ValueError('Regeneration schedule has expired')
    _unique_instance(regen['schedule_id'],instances,next_id)
    for channel in ('movement','interaction'):
        _validate_live_action(life[channel],channel,tick,instances,next_id)
    if life['last_attacker'] is not None:
        _fields(life['last_attacker'],('player_id','attacked_at'),'last attacker')
        identifier(life['last_attacker']['player_id'],'attacker')
        integer(life['last_attacker']['attacked_at'],'attacked_at')
        if life['last_attacker']['attacked_at'] > tick: raise ValueError('Future attacker')


def _ground_support_visits(body, cells):
    """Return the visit at which the rectangle first overlaps ground."""
    candidates=((x,z) for x in range(math.floor(body[0]),math.ceil(body[1]))
                for z in range(math.floor(body[2]),math.ceil(body[3])))
    for visits,cell in enumerate(counted(candidates,'validation_support_cells'),1):
        if cell in cells:return visits
    return 0


def _ground_supported(body, cells):
    """Whether a rectangle overlaps any unit ground cell, excluding edge contact."""
    return bool(_ground_support_visits(body,cells))


def _plain_json_values(value, depth=0):
    """Recognize plain safe JSON values without allocating a serialized copy.

    Unusual types, invalid numbers and very deep structures fall back to the
    canonical encoder, preserving its existing validation and error behavior.
    """
    kind=type(value)
    if value is None or kind is str or kind is bool: return True
    if kind is int: return -MAX_SAFE_INTEGER<=value<=MAX_SAFE_INTEGER
    if kind is float: return math.isfinite(value)
    if depth>=128: return False
    if kind is list:
        for child in value:
            if not _plain_json_values(child,depth+1): return False
        return True
    if kind is dict:
        for key,child in value.items():
            if type(key) is not str or not _plain_json_values(child,depth+1): return False
        return True
    return False


def _plain_json_changes(value, previous, depth=0):
    """Check changed paths against a plain, immutable tree at the same depth."""
    if value is previous:
        return True
    if depth < 128 and type(value) is dict and type(previous) is dict:
        return all(type(key) is str and _plain_json_changes(child, previous.get(key), depth+1)
                   for key, child in value.items())
    return _plain_json_values(value, depth)


def _validate_state_json(state, previous=None):
    plain = plain_state_json(state, previous)
    if plain is None:
        plain = (_plain_json_values(state) if previous is None
                 else _plain_json_changes(state, previous))
    if not plain:
        _json(state)
    return plain


@dataclass(frozen=True, slots=True)
class _ValidatedTerrain:
    source: dict
    next_id: int
    ids: set
    placed: list
    walls: list
    ground: set


@dataclass(frozen=True, slots=True)
class _ValidatedEntities:
    source: dict
    obstacles: object
    valid_through: tuple
    ids: set
    source_lives: dict
    ground_proofs: dict
    ground_batches: dict
    work: object
    changes: tuple | None = None


@dataclass(frozen=True, slots=True)
class _ValidatedScene:
    inputs: tuple
    at: tuple
    next_id: int
    valid_through: tuple
    bounds: tuple
    beds: tuple
    terrain: _ValidatedTerrain
    ids: set
    players: dict
    bodies: dict
    teams: tuple
    generators: tuple
    entities: _ValidatedEntities
    work: object


class _SceneObstacles:
    """Unit obstacles indexed by coordinate and original validation order."""

    def __init__(self,terrain,beds):
        self.terrain=terrain
        self.beds=beds
        self.boxes=(*terrain.walls,*beds)
        self.ranks={}
        for rank,(x,_,z,_) in enumerate(self.boxes,1):
            self.ranks.setdefault((x,z),rank)

    def overlaps(self,body):
        left,right=math.floor(body[0]),math.ceil(body[1])
        bottom,top=math.floor(body[2]),math.ceil(body[3])
        count=len(self.boxes)
        if (right-left)*(top-bottom)>count:
            return any(_overlap(body,obstacle)
                       for obstacle in counted(self.boxes,'validation_obstacle_checks'))
        if body[0]>=body[1] or body[2]>=body[3]:
            return any(_overlap(body,obstacle)
                       for obstacle in counted(self.boxes,'validation_obstacle_checks'))
        missing=count+1
        first=min((self.ranks.get((x,z),missing) for x in range(left,right) for z in range(bottom,top)),
                  default=missing)
        charge_visits('validation_obstacle_checks',min(first,count))
        return first!=missing


class _FeedbackValidation:
    """Reuse feedback limits checks for an unchanged window of owned inputs."""

    def __init__(self):
        self.base = None
        self.sized = None

    def counts(self, state, now, index, roster):
        execution = state['execution']
        current = execution['round']
        observed = None if current is None else current['observed_tick']
        inputs = (roster, execution['round_history'], execution['request_records'],
                  execution['action_outcomes'], execution['packet_errors'])
        proof = self.base
        if (proof is not None and proof[0] == (now, observed)
                and all(old is new for old, new in zip(proof[1], inputs))
                and replay_geometry(proof[4], allow_new_scope=True)):
            since, counts = proof[2:4]
        else:
            start = geometry_snapshot()
            since, counts = pending_feedback_base(state, now, _index=index)
            self.base = (now, observed), inputs, since, counts, geometry_delta(start)
        # Ledger events are added by the caller after its own validation.
        return since, counts.copy(), ((now, observed), inputs)

    def sizes(self, state, now, counts, events, index, context):
        window, inputs = context
        inputs += state['execution']['seen_messages'], events
        proof = self.sized
        if (proof is not None and proof[0] == window
                and all(old is new for old, new in zip(proof[1], inputs))
                and replay_geometry(proof[3], allow_new_scope=True)):
            return proof[2]
        start = geometry_snapshot()
        sizes = pending_feedback_utf8_sizes(state, now=now, counts=counts, _events=events, _index=index,
                                             _validated_counts=True)
        self.sized = window, inputs, sizes, geometry_delta(start)
        return sizes


class _L2ValidationCache:
    """One prior validation for private copy-on-write state in a single world."""
    def __init__(self):
        self.json_state = None
        self.terrain = None
        self.tasks = None
        self.task_rows = {}
        self.task_index = None
        self.accepted_requests = None
        self.active_sizes = None
        self.ledger = None
        self.players = {}
        self.scene = None
        self.obstacles = None
        self.placed = None
        self.validation_work = None
        self.execution_work = None
        self.projectile_bounds = None
        self.cancelled_ordered = False
        self.intents_ordered = False
        self.boundary=False
        self.definition_data = None
        self.feedback = _FeedbackIndex()
        self.feedback_validation = _FeedbackValidation()
        self.history_sizes = _HistorySizes()


@lru_cache(maxsize=16)
def _original_terrain(islands):
    original = frozenset((x,-1,z) for left,right,bottom,top in islands
                         for x in range(left,right) for z in range(bottom,top))
    return original, {_terrain_key(*cell): None for cell in original}


def _validate_terrain(terrain, map_data, bounds, instances, next_id, previous, *, plain_json):
    islands = tuple((region['min_x'],region['max_x'],region['min_z'],region['max_z'])
                    for region in (island['bounds'] for island in map_data['terrain']['islands']))
    charge('validation_original_cells',sum((right-left)*(top-bottom) for left,right,bottom,top in islands))
    if (previous is not None and previous.source is terrain and next_id >= previous.next_id
            and previous.ids.isdisjoint(instances)):
        charge_visits('validation_terrain_cells',len(terrain))
        return previous

    original, keys = _original_terrain(islands)
    if plain_json and geometry_budget_allows(len(terrain)):
        scanned = scan_terrain(terrain,keys,bounds,next_id)
        if scanned is not None and scanned[0].isdisjoint(instances):
            ids, placed_keys = scanned
            charge_visits('validation_terrain_cells',len(terrain))
            placed = [tuple(map(int,key.split(','))) for key in placed_keys]
            walls = [(x,x+1,z,z+1) for x,y,z in placed if y == 0]
            ground = {(x,z) for x,_,z in original}
            ground.update((x,z) for x,y,z in placed if y == -1)
            return _ValidatedTerrain(terrain,next_id,ids,placed,walls,ground)

    player_and_trap_ids = instances.copy()
    present = set()
    placed = []
    walls = []
    for key,block in counted(terrain.items(),'validation_terrain_cells'):
        if not isinstance(key,str) or not re.fullmatch(r'-?(0|[1-9][0-9]*),-?(0|[1-9][0-9]*),-?(0|[1-9][0-9]*)',key):
            raise ValueError('Invalid terrain coordinate')
        x,y,z = map(int,key.split(','))
        if key != _terrain_key(x,y,z) or y not in (-1,0) or not _inside((x,x+1,z,z+1),bounds):
            raise ValueError('Terrain outside L2 map')
        _fields(block,('instance_id','kind'),'block')
        _unique_instance(block['instance_id'],instances,next_id)
        if block['kind'] == 'original' and y == -1: present.add((x,y,z))
        elif block['kind'] in ('wool','wood','end_stone'):
            placed.append((x,y,z))
            if y == 0: walls.append((x,x+1,z,z+1))
        else: raise ValueError('Invalid terrain material')
    if present != original: raise ValueError('Original island terrain must remain intact')
    ground = {(x,z) for x,y,z in original}
    ground.update((x,z) for x,y,z in placed if y == -1)
    ids=instances-player_and_trap_ids
    instances.difference_update(ids)
    return _ValidatedTerrain(terrain, next_id, ids, placed, walls, ground)


def _validate_ground_entity(entity,profile,bounds,beds,ground,cursor,generator_defs,entries):
    _fields(entity,('entity_id','kind','item_key','quantity','spatial','created_at','pickup_ready_at',
                    'expires_at','source'),'ground entity')
    if entity['item_key'] not in profile['container']['allowed_items']: raise ValueError('Invalid ground item')
    integer(entity['quantity'],'ground quantity',1)
    if entity['quantity'] > profile['ground_items']['entity_limit']: raise ValueError('Ground stack too large')
    _fields(entity['spatial'],('x','y','z'),'ground spatial')
    for coordinate in entity['spatial'].values(): _number(coordinate,'ground coordinate')
    body = _center_box(entity['spatial'],profile['ground_items']['width'],profile['ground_items']['depth'])
    # A wall may be placed around an existing stationary item. Creation
    # still requires safe_ground; later terrain does not destroy inventory.
    if entity['spatial']['y'] != profile['ground_items']['center_y'] or not _inside(body,bounds) or any(
            _overlap(body,ob) for ob in counted(beds,'validation_obstacle_checks')):
        raise ValueError('Invalid ground entity position')
    support_visits=_ground_support_visits(body,ground)
    if not support_visits: raise ValueError('Ground entity is unsupported')
    for key in ('created_at','pickup_ready_at','expires_at'): integer(entity[key],key)
    if entity['created_at'] > cursor['tick'] or entity['pickup_ready_at'] < entity['created_at'] or _past_due(entity['expires_at'],0,cursor):
        raise ValueError('Invalid ground entity timing')
    _fields(entity['source'],('kind','source_id','batch_id'),'ground source')
    if entity['source']['kind'] not in ('preset','generator','player_drop','death','recovery'):
        raise ValueError('Invalid ground source')
    identifier(entity['source']['source_id'],'ground source ID')
    if entity['source']['kind'] == 'generator' and entity['source']['source_id'] not in generator_defs:
        raise ValueError('Unknown generator source')
    if entity['source']['kind'] in ('player_drop','death','recovery') and entity['source']['source_id'] not in entries:
        raise ValueError('Unknown ground player source')
    source=entity['source']; batch=source['batch_id']
    if not isinstance(batch,str) or not ID_PATTERN.fullmatch(batch):
        raise ValueError('Invalid ground batch ID')
    signature=(source['kind'],source['source_id'],entity['item_key'],entity['created_at'],
               entity['pickup_ready_at'],entity['expires_at'],entity['spatial']['x'],
               entity['spatial']['y'],entity['spatial']['z'])
    return batch,signature,support_visits


def _validate_arrow_spatial(entity, bounds, beds, profile):
    spatial = entity['spatial']
    _fields(spatial,('x','z','velocity_x','velocity_z'),'arrow spatial')
    for coordinate in spatial.values(): _number(coordinate,'arrow coordinate')
    # A wall built after phase 30 can enclose an in-flight arrow;
    # the next phase-30 sweep then hits that wall at fraction 0.
    # Arrow creation itself still checks the launch geometry.
    if not (bounds[0] <= spatial['x'] < bounds[1] and bounds[2] <= spatial['z'] < bounds[3]) or any(
        ob[0] < spatial['x'] < ob[1] and ob[2] < spatial['z'] < ob[3]
        for ob in counted(beds,'validation_obstacle_checks')):
        raise ValueError('Arrow is outside map or inside obstacle')
    if not math.isclose(math.hypot(spatial['velocity_x'],spatial['velocity_z']),
                        profile['arrow']['speed_per_tick'],rel_tol=1e-9,abs_tol=1e-9):
        raise ValueError('Invalid arrow speed')


def _reuse_entity_rows(state, profile, bounds, obstacles, generator_defs, entries,
                          limits, instances, next_id, prior):
    """Check changed ground rows and arrow motion against a validated entity set."""
    # Sparse comparison and proof copying cost more than scanning small maps.
    if len(prior.source) < 16 or not prior.ground_proofs or prior.work is None:
        return None
    compare = owned_json_object_changes()
    if compare is None:
        return None
    cursor = state['execution']['cursor']
    if ((cursor['tick'], cursor['phase']) > prior.valid_through
            or not instances.isdisjoint(prior.ids)
            or any(state['players'][pid]['life_index'] < life for pid, life in prior.source_lives.items())):
        return None
    entities = state['entities']
    changes = compare(entities, prior.source)
    if not changes or len(prior.ground_proofs) + len(entities) - len(prior.source) > limits['ground_entities']:
        return None

    ids = prior.ids.copy()
    proofs = prior.ground_proofs.copy()
    batches = prior.ground_batches.copy()
    valid_through = prior.valid_through
    added_support = 0
    # Failed speculative checks leave work accounting to the ordinary ordered
    # scan. It still determines which validation or budget error is reported.
    with unmetered_geometry():
        try:
            for entity_id, entity in changes.items():
                if type(entity) is not dict or entity.get('entity_id') != entity_id:
                    return None
                kind = entity.get('kind')
                if kind == 'arrow' and entity_id in prior.source:
                    previous_arrow = prior.source[entity_id]
                    if (previous_arrow['kind'] != 'arrow' or entity.keys() != previous_arrow.keys()
                            or entity['created_at'] is not previous_arrow['created_at']
                            or entity['expires_at'] is not previous_arrow['expires_at']
                            or entity['source'] is not previous_arrow['source']):
                        return None
                    _validate_arrow_spatial(entity, bounds, obstacles.beds, profile)
                    continue
                if kind != 'ground_item':
                    return None
                previous = proofs.get(entity_id)
                if previous is None:
                    if entity_id in prior.source:
                        return None
                    _unique_instance(entity_id, ids, next_id, obstacles.terrain.ids)
                    if entity_id in instances:
                        return None
                batch, signature, visits = _validate_ground_entity(
                    entity, profile, bounds, obstacles.beds, obstacles.terrain.ground,
                    cursor, generator_defs, entries)
                if previous is not None:
                    if (batch, signature) != previous[1:3]:
                        return None
                    added_support -= previous[3]
                if batch in batches:
                    if batches[batch] != signature:
                        return None
                else:
                    _unique_instance(batch, ids, next_id, obstacles.terrain.ids)
                    if batch in instances:
                        return None
                    batches[batch] = signature
                proofs[entity_id] = entity, batch, signature, visits
                valid_through = min(valid_through, (entity['expires_at'], 0))
                added_support += visits
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

    source, old_counts, extra = prior.work
    counts = old_counts.copy()
    added = len(entities) - len(prior.source)
    counts['validation_support_cells'] += added_support
    if obstacles.beds:
        counts['validation_obstacle_checks'] += added * len(obstacles.beds)
    if source.revision >= 3:
        counts['validation_entity_count_scans'] += added
        counts['validation_entity_checks'] += added
        if source.extra_limit is not None:
            extra += added * 2
    work = source, counts, extra
    if not replay_geometry(work, allow_new_scope=True):
        return None
    instances.update(ids)
    return _ValidatedEntities(entities, obstacles, valid_through, ids, prior.source_lives,
                              proofs, batches, work, (prior.source, changes))


def _validate_entities(state, profile, bounds, obstacles, regions, generator_defs, entries,
                       limits, instances, next_id, prior, *, cache):
    entities = state['entities']
    cursor = state['execution']['cursor']
    now = cursor['tick']
    same_obstacles = prior is not None and prior.obstacles is obstacles
    if (same_obstacles and entities is prior.source and (now, cursor['phase']) <= prior.valid_through
            and instances.isdisjoint(prior.ids)
            and all(state['players'][pid]['life_index'] >= life for pid, life in prior.source_lives.items())
            and replay_geometry(prior.work, allow_new_scope=True)):
        instances.update(prior.ids)
        return prior

    if cache and same_obstacles and entities is not prior.source:
        proof = _reuse_entity_rows(state, profile, bounds, obstacles, generator_defs, entries,
                                      limits, instances, next_id, prior)
        if proof is not None:
            return proof

    start = geometry_snapshot() if cache else None
    previous_ids = instances.copy() if cache else None
    terrain, beds = obstacles.terrain, obstacles.beds
    ground = terrain.ground
    source_lives = {}
    valid_through = (MAX_SAFE_INTEGER, 90)
    ground_count = sum(e.get('kind') == 'ground_item'
                       for e in counted(entities.values(),'validation_entity_count_scans',since=3))
    if ground_count > limits['ground_entities'] or len(entities) - ground_count > limits['other_entities']:
        raise ValueError('L2 entity budget exceeded')
    tnt_cells = set(); ground_batches={}; ground_proofs={}
    proven_ground = prior.ground_proofs if same_obstacles else {}
    for entity_id,entity in counted(entities.items(),'validation_entity_checks',since=3):
        if not isinstance(entity,dict) or entity.get('entity_id') != entity_id: raise ValueError('Invalid entity identity')
        _unique_instance(entity_id,instances,next_id,terrain.ids)
        kind = entity.get('kind')
        if kind in ('arrow','tnt'):
            fields = ('entity_id','kind','created_at','source')
            fields += ('expires_at','spatial') if kind == 'arrow' else ('detonate_at','cell')
            _fields(entity,fields,'independent entity')
            source = entity['source']
            _fields(source,('player_id','life_index','team_id'),'entity source')
            if entries.get(source['player_id']) != source['team_id']:
                raise ValueError('Independent entity source mismatch')
            integer(source['life_index'],'source life index',1)
            pid = source['player_id']
            if source['life_index'] > state['players'][pid]['life_index']:
                raise ValueError('Entity source life is in the future')
            source_lives[pid] = max(source_lives.get(pid, 0), source['life_index'])
            integer(entity['created_at'],'created_at')
            if entity['created_at'] > now: raise ValueError('Entity created in future')
            if kind == 'arrow':
                _validate_arrow_spatial(entity, bounds, beds, profile)
                integer(entity['expires_at'],'arrow expiry',1)
                if entity['expires_at'] != entity['created_at'] + profile['arrow']['expires_after_ticks'] or _past_due(entity['expires_at'],0,cursor):
                    raise ValueError('Invalid arrow lifetime')
                valid_through = min(valid_through, (entity['expires_at'], 0))
            else:
                cell = entity['cell']; _fields(cell,('x','z'),'TNT cell')
                if type(cell['x']) is not int or type(cell['z']) is not int:
                    raise ValueError('Invalid TNT cell')
                target = (cell['x'],cell['x']+1,cell['z'],cell['z']+1)
                # Once created, an independent TNT keeps its fuse even if a
                # different explosion removes the bridge below it.
                if not _inside(target,bounds) or obstacles.overlaps(target) or any(
                        _overlap(target,ob) for ob in counted(regions,'validation_obstacle_checks')):
                    raise ValueError('Invalid TNT position')
                key = (cell['x'],cell['z'])
                if key in tnt_cells: raise ValueError('Duplicate TNT cell')
                tnt_cells.add(key)
                integer(entity['detonate_at'],'TNT detonation',1)
                if entity['detonate_at'] != entity['created_at'] + profile['tnt']['fuse_ticks'] or _past_due(entity['detonate_at'],45,cursor):
                    raise ValueError('Invalid TNT fuse')
                valid_through = min(valid_through, (entity['detonate_at'], 45))
            continue
        if kind != 'ground_item': raise ValueError('Unknown entity type')
        proof=proven_ground.get(entity_id)
        if proof is not None and entity is proof[0]:
            _,batch,signature,support_visits=proof
            charge_visits('validation_obstacle_checks',len(beds))
            charge_visits('validation_support_cells',support_visits)
            if _past_due(entity['expires_at'],0,cursor):
                raise ValueError('Invalid ground entity timing')
        else:
            batch,signature,support_visits=_validate_ground_entity(
                entity,profile,bounds,beds,ground,cursor,generator_defs,entries)
            proof=entity,batch,signature,support_visits
        ground_proofs[entity_id]=proof
        valid_through = min(valid_through, (entity['expires_at'], 0))
        if batch not in ground_batches:
            _unique_instance(batch,instances,next_id,terrain.ids); ground_batches[batch]=signature
        elif ground_batches[batch]!=signature:
            raise ValueError('Ground batch metadata mismatch')

    if cache:
        return _ValidatedEntities(entities, obstacles, valid_through, instances - previous_ids,
                                  source_lives, ground_proofs, ground_batches, geometry_delta(start))
    return None


_EXECUTION_TAIL_FIELDS = (
    'version','next_id','pending_tasks','pending_intents','seen_messages','cancelled','pending_requests',
    'request_records','round','round_history','action_outcomes','packet_errors','pending_deaths','diagnostics',
    'rng_seed_hex','rng_states','attributed_beds',
)


def _reuse_execution_validation(state, previous, at, boundary, instances, terrain, cache):
    """Replay the non-spatial checks for the same execution data within a tick."""
    proof = cache.execution_work
    if (proof is None or proof[0] is not previous or boundary != cache.boundary
            or state['tick'] != previous['tick'] or state['result'] is not None or previous['result'] is not None
            or state['match_id'] is not previous['match_id']):
        return False
    execution, earlier = state['execution'], previous['execution']
    if (at[0] != earlier['cursor']['tick'] or execution['pending_intents']
            or execution['request_records'] is not earlier['request_records']
            or execution['seen_messages'] is not earlier['seen_messages']
            or execution['log_cursor'] != earlier['log_cursor']
            or any(execution[key] is not earlier[key] for key in _EXECUTION_TAIL_FIELDS)):
        return False
    scene = cache.scene
    if (scene is None or terrain is not scene.terrain or instances != scene.ids
            or any(state[key] is not previous[key] for key in ('teams','generators','entities'))):
        return False
    if state['players'] is not previous['players']:
        for pid, player in state['players'].items():
            prior = previous['players'][pid]
            if player['life_index'] != prior['life_index']:
                return False
            life, old_life = player['life'], prior['life']
            if life is old_life:
                continue
            kind = life['kind']
            if kind != old_life['kind']:
                return False
            if kind == 'alive' and (life['effects'] is not old_life['effects'] or
                                     life['regeneration'] is not old_life['regeneration']):
                return False
            if kind == 'respawning' and life['respawn_at'] != old_life['respawn_at']:
                return False
    if cache.tasks:
        task = cache.tasks[0][1]
        due = task.execute_at, task.phase
        if due < at or boundary and due == at:
            return False
    pending = execution['pending_requests']
    if pending and (pending[0]['tick'],pending[0]['phase']) < at:
        return False
    if at[0] == cache.definition_data[1]['schedule']['global_bed_destruction_tick']:
        return False
    if not replay_geometry(proof[1], allow_new_scope=True):
        return False
    cache.execution_work = state, proof[1]
    return True


def _validate_scene_teams(state, profile, entries, now, instances, next_id, prior):
    teams, containers = state['teams'], state['containers']
    if (prior is not None and teams is prior[0] and containers is prior[1]
            and instances.isdisjoint(prior[2])):
        instances.update(prior[2])
        return prior
    traps = set()
    allowed = {'sharpened_swords':1,'reinforced_armor':2,'maniac_miner':2,'forge':2}
    for team_id, raw in teams.items():
        team = TeamState.from_dict(raw)
        if team.team_id != team_id or any(key.value not in allowed or level > allowed[key.value]
                                           for key,level in team.upgrades.items()):
            raise ValueError('Unsupported team upgrade')
        if team.bed_state.destroyed_at is not None and team.bed_state.destroyed_at > now:
            raise ValueError('Future bed destruction')
        if len(team.trap_queue) > profile['traps']['capacity']:
            raise ValueError('Trap queue exceeds capacity')
        for trap in team.trap_queue:
            _unique_instance(trap.trap_id,instances,next_id)
            if trap.trap_type.value not in ('miner_fatigue','reveal') or entries.get(trap.purchased_by) != team_id or trap.purchased_at > now:
                raise ValueError('Invalid trap')
            traps.add(trap.trap_id)
        box = containers[team_id]
        _fields(box,('team_id','inventory'),'team chest')
        if box['team_id'] != team_id: raise ValueError('Team chest identity mismatch')
        _inventory(box['inventory'],profile,profile['container']['team_chest_capacity'],chest=True)
    return teams,containers,traps


def _validate_scene_generators(generators, definitions, at, instances, next_id, terrain_ids, prior):
    if (prior is not None and generators is prior[0] and at <= prior[1]
            and instances.isdisjoint(prior[2]) and terrain_ids.isdisjoint(prior[2])):
        instances.update(prior[2])
        return prior
    if set(generators) != definitions.keys(): raise ValueError('Generator set mismatch')
    ids = set()
    valid_through = MAX_SAFE_INTEGER,90
    for gid,gen in generators.items():
        _fields(gen,('generator_id','next_spawn_at','schedule_id'),'generator')
        if gen['generator_id'] != gid: raise ValueError('Generator ID mismatch')
        when = integer(gen['next_spawn_at'],'next spawn',1),25
        if when < at: raise ValueError('Generator schedule expired')
        _unique_instance(gen['schedule_id'],instances,next_id,terrain_ids)
        ids.add(gen['schedule_id'])
        valid_through = min(valid_through,when)
    return generators,valid_through,ids


def _task_binding(task, raw, cancelled):
    if task.task_id in cancelled:
        return None
    payload=raw['payload']
    fields=_TASK_FIELDS[task.kind]
    if len(payload)!=len(fields):
        return None
    values=tuple(payload.get(name,_UNSET) for name in fields)
    if any(value is _UNSET or type(value) in (dict,list) for value in values):
        return None
    return task.kind, task.execute_at, values


def _indexed_task_bindings(rows, prior_rows, prior_index, cancelled):
    """Reuse the ordered queue's validated task bindings by raw row identity."""
    cancelled=set(cancelled)
    if prior_index is None:
        bindings={}
        mandatory={'global_bed_destruction':[],'game_end':[]}
        removed=()
        added=rows.keys()
    else:
        bindings, earlier_mandatory=prior_index
        bindings=bindings.copy()
        mandatory={kind:items.copy() for kind,items in earlier_mandatory.items()}
        removed=prior_rows.keys()-rows.keys()
        added=rows.keys()-prior_rows.keys()
    for key in removed:
        raw,(_,task)=prior_rows[key]
        if task.kind in mandatory:
            mandatory[task.kind].remove(task)
        binding=_task_binding(task,raw,cancelled)
        if binding is not None:
            retained=bindings[binding]-1
            if retained:
                bindings[binding]=retained
            else:
                del bindings[binding]
    for key in added:
        raw,(_,task)=rows[key]
        if task.kind in mandatory:
            mandatory[task.kind].append(task)
        binding=_task_binding(task,raw,cancelled)
        if binding is not None:
            bindings[binding]=bindings.get(binding,0)+1
    return bindings,mandatory


def validate_l2_state(state, definitions, *, boundary=False, _cache=None, _ledger_parent=None):
    """Validate L2 values and references before a boundary or transaction is published."""
    if _cache is not None and _cache.definition_data is not None and _cache.definition_data[0] is not definitions:
        _cache.__init__()
    start=geometry_snapshot() if _cache is not None else None
    _fields(state,('match_id','definition_ref','tick','players','teams','terrain','generators',
                   'containers','entities','execution','execution_limits','result','preset_source'),'L2 world')
    previous = None if _cache is None else _cache.json_state
    plain_json = _validate_state_json(state, previous)
    identifier(state['match_id'],'match_id'); integer(state['tick'],'tick')
    if previous is None or state['definition_ref'] is not previous['definition_ref']:
        if state['definition_ref'] != l2_definition_ref(definitions):
            raise ValueError('L2 definition reference mismatch')
    raw_limits = state['execution_limits']
    same_limits = previous is not None and raw_limits is previous['execution_limits']
    limits = raw_limits if same_limits else validate_limits(raw_limits)
    if limits['purpose']=='formal' and limits['formal_definition_ref']!=state['definition_ref']:
        raise ValueError('Formal L2 execution limits do not match the definitions')
    if state['preset_source'] is not None: identifier(state['preset_source'],'preset source')
    if not all(isinstance(state[k],dict) for k in ('players','teams','terrain','generators','containers','entities','execution')):
        raise ValueError('Invalid world collections')
    data = None if _cache is None else _cache.definition_data
    if data is None or data[0] is not definitions:
        profile, map_data, scenario = definitions.profile.data, definitions.map.data, definitions.scenario.data
        entries = {row['player_id']:row['team_id'] for row in scenario['players']}
        team_ids = {team['team_id'] for team in map_data['teams']}
        bounds = _rect(map_data['bounds'],'bounds')
        regions = tuple(_rect(region['bounds'],region['id']) for region in map_data['protected_regions'])
        generator_defs = {g['generator_id']:g for g in map_data['generators']}
        roster_order = {pid:index for index,pid in enumerate(entries)}
        data = (definitions, profile, map_data, entries, team_ids, bounds, regions, generator_defs, roster_order)
        if _cache is not None:
            _cache.definition_data = data
    _, profile, map_data, entries, team_ids, bounds, regions, generator_defs, roster_order = data
    if set(state['players']) != entries.keys() or set(state['teams']) != team_ids or set(state['containers']) != team_ids:
        raise ValueError('L2 roster or container mismatch')
    execution = state['execution']
    _fields(execution,('version','next_id','revision','cursor','pending_tasks','pending_intents','seen_messages',
                       'cancelled','pending_requests','request_records','round','round_history','action_outcomes',
                       'packet_errors','pending_deaths','diagnostics','rng_seed_hex','rng_states','log_cursor',
                       'attributed_beds'),'execution')
    if type(execution['version']) is not int or execution['version'] != 3: raise ValueError('Invalid L2 execution version')
    next_id = integer(execution['next_id'],'next_id',1)
    integer(execution['revision'],'revision'); integer(execution['log_cursor'],'log cursor')
    cursor = execution['cursor']; _fields(cursor,('tick','phase'),'cursor')
    integer(cursor['tick'],'cursor tick')
    if type(cursor['phase']) is not int or cursor['phase'] not in PHASES or cursor['tick'] not in (state['tick'],state['tick']+1):
        raise ValueError('Invalid phase cursor')
    if boundary and cursor != {'tick':state['tick'],'phase':90}: raise ValueError('Not a completed boundary')
    if not isinstance(execution['pending_intents'],list): raise ValueError('Invalid execution collection')
    now = cursor['tick']; at=(now,cursor['phase']); instances = set()
    previous_execution=previous['execution'] if previous is not None else None
    forward=(previous_execution is not None and next_id>=previous_execution['next_id'] and
             at>=(previous_execution['cursor']['tick'],previous_execution['cursor']['phase']))
    scene_inputs=tuple(state[key] for key in ('players','teams','terrain','generators','containers','entities'))
    scene_inputs+=execution['pending_intents'],
    scene=_cache.scene if same_limits and plain_json else None
    # Every time-sensitive scene rule checks creation at or before the current
    # cursor, or expiry at or after it. IDs stay allocated as the cursor grows.
    if (scene is not None and forward and scene.at <= at <= scene.valid_through
            and next_id >= scene.next_id
            and all(old is new for old, new in zip(scene.inputs, scene_inputs))
            and replay_geometry(scene.work, allow_new_scope=True)):
        bounds, beds, terrain = scene.bounds, scene.beds, scene.terrain
        instances, player_proofs = scene.ids, scene.players
    else:
        scene_start=geometry_snapshot() if _cache is not None else None
        proven_players=_cache.players if forward else {}
        player_proofs={}
        for pid, player in state['players'].items():
            proof=proven_players.get(pid)
            reused_ids = None
            if proof is not None and at<=proof[2]:
                if (instances.isdisjoint(proof[1]) and
                        (player is proof[0] or (plain_json and _revalidate_player_motion(player,proof[0],profile)))):
                    reused_ids = proof[1]
                    instances.update(reused_ids)
                elif plain_json:
                    reused_ids = _revalidate_player_controls(player,proof,profile,now,instances,next_id)
            if reused_ids is not None:
                player_proofs[pid] = proof if player is proof[0] else (player,reused_ids,proof[2])
            else:
                used=instances.copy() if _cache is not None else None
                _validate_player(player,profile,cursor,instances,next_id)
                if player['player_id'] != pid or player['team_id'] != entries[pid]: raise ValueError('Player roster mismatch')
                attacker = player['life'].get('last_attacker')
                if attacker is not None and attacker['player_id'] not in entries: raise ValueError('Unknown attacker')
                if used is not None:
                    player_proofs[pid]=(player,instances-used,_next_player_deadline(player['life']))
        team_proof = _validate_scene_teams(state, profile, entries, now, instances, next_id,
                                           scene.teams if forward and scene is not None else None)
        terrain = _validate_terrain(state['terrain'],map_data,bounds,instances,next_id,
                                    None if _cache is None else _cache.terrain,plain_json=plain_json)
        beds = tuple((team['bed']['x'],team['bed']['x']+1,team['bed']['z'],team['bed']['z']+1)
                     for team in map_data['teams'] if state['teams'][team['team_id']]['bed_state']['status']=='present')
        obstacles=None if _cache is None else _cache.obstacles
        if obstacles is None or obstacles.terrain is not terrain or obstacles.beds!=beds:
            obstacles=_SceneObstacles(terrain,beds)
            if _cache is not None:_cache.obstacles=obstacles
        placed=None if _cache is None else _cache.placed
        if placed is None or placed[0] is not obstacles or not replay_geometry(placed[1],allow_new_scope=True):
            placement_start=geometry_snapshot() if _cache is not None else None
            for x,y,z in terrain.placed:
                box = (x,x+1,z,z+1)
                if any(_overlap(box,region) for region in counted(regions,'validation_region_checks')) or any(
                        _overlap(box,bed) for bed in counted(beds,'validation_obstacle_checks')):
                    raise ValueError('Placed block intersects protected region or bed')
                if y == 0 and _terrain_key(x,-1,z) not in state['terrain']:
                    raise ValueError('Wall has no supporting ground')
            if _cache is not None:_cache.placed=obstacles,geometry_delta(placement_start)
        ground = terrain.ground
        pending = execution['pending_intents']
        store_bodies = _cache is not None and plain_json and not pending
        bodies = {}
        proven_bodies = (scene.bodies if store_bodies and scene is not None and
                         scene.entities.obstacles is obstacles else {})
        subjects = (state['players'].items() if plain_json else
                    ((None, player) for player in state['players'].values()))
        for pid,player in subjects:
            life = player['life']
            if life['kind'] != 'alive': continue
            spatial = life['spatial']
            proof = proven_bodies.get(pid)
            if proof is not None and spatial['x'] is proof[0] and spatial['z'] is proof[1]:
                # Only supported bodies with an empty void-intent queue are
                # cached. They visited every obstacle and this support prefix.
                charge_visits('validation_obstacle_checks',len(obstacles.boxes))
                charge_visits('validation_support_cells',proof[2])
                bodies[pid] = proof
                continue
            body = _center_box(spatial,profile['physics']['player_width'],profile['physics']['player_depth'])
            if not _inside(body,bounds) or obstacles.overlaps(body):
                raise ValueError('Player body is outside map or intersects an obstacle')
            pending_void = (not plain_json or bool(pending)) and any(isinstance(intent,dict) and intent.get('kind')=='void_death_candidate' and
                                isinstance(intent.get('payload'),dict) and
                                intent['payload'].get('player_id')==player['player_id'] and
                                intent['payload'].get('life_index')==player['life_index']
                                for intent in counted(pending,'validation_void_intent_scans',since=3))
            support = _ground_support_visits(body,ground)
            if not support and not pending_void:
                raise ValueError('Alive player has no ground support')
            if store_bodies:
                bodies[pid] = spatial['x'],spatial['z'],support
        generator_proof = _validate_scene_generators(state['generators'], generator_defs, at, instances,
                                                     next_id, terrain.ids,
                                                     scene.generators if forward and scene is not None else None)
        prior = scene.entities if forward and scene is not None else None
        entity_proof = _validate_entities(state, profile, bounds, obstacles, regions,
                                          generator_defs, entries, limits, instances, next_id, prior,
                                          cache=_cache is not None and plain_json)
        if entity_proof is not None:
            valid_through = min(entity_proof.valid_through,
                                min((proof[2] for proof in player_proofs.values()), default=(MAX_SAFE_INTEGER,90)),
                                generator_proof[1])
            scene = _ValidatedScene(scene_inputs, at, next_id, valid_through, bounds, beds, terrain,
                                    instances, player_proofs, bodies, team_proof, generator_proof,
                                    entity_proof, geometry_delta(scene_start))
    if (not boundary and same_limits and plain_json and forward
            and _reuse_execution_validation(state, previous, at, boundary, instances, terrain, _cache)):
        _cache.json_state = state
        _cache.terrain = terrain
        _cache.players = player_proofs
        _cache.scene = scene
        _cache.projectile_bounds = bounds,beds
        _cache.validation_work = geometry_delta(start)
        return
    record_execution = _cache is not None and plain_json and not boundary and not execution['pending_intents']
    execution_start = geometry_snapshot() if record_execution else None
    for key in ('pending_tasks','pending_intents','cancelled','pending_requests','pending_deaths','diagnostics'):
        if not isinstance(execution[key],list): raise ValueError('Invalid execution collection')
    for key in ('seen_messages','request_records','round_history','action_outcomes','packet_errors','attributed_beds'):
        if not isinstance(execution[key],dict): raise ValueError('Invalid execution ledger')
    if execution['pending_deaths']:
        raise ValueError('L2 death processing is not yet supported')
    from bedwars_arena.interfaces import l2_actions
    from bedwars_arena.interfaces.actions import validate_execution_requests
    request_proof=((previous_execution,_cache.accepted_requests) if
                   plain_json and same_limits and state['match_id']==previous['match_id'] and
                   _cache.accepted_requests is not None else None)
    accepted_requests=validate_execution_requests(execution,state,profile,action_spec=l2_actions,budget=limits,
                                                  _previous=request_proof)
    if limits['schema_version']>=2:
        enforce_history_limits(execution,limits['history_limits'],
                               _previous=previous_execution if same_limits else None,
                               _sizes=_cache.history_sizes if _cache is not None and plain_json else None,
                               _ledger_parent=_ledger_parent)
    active_sizes=None
    if limits['schema_version']>=3:
        if _cache is not None and plain_json:
            entity_changes = None if scene is None else scene.entities.changes
            active_sizes=cached_active_sizes(state,limits['active_limits'],limits['ground_units'],
                                            _cache.active_sizes,_entity_changes=entity_changes)
        if active_sizes is None:
            enforce_active_limits(state,limits['active_limits'],limits['ground_units'])
    for pid, outcomes in execution['action_outcomes'].items():
        records=execution['request_records'].get(pid,{})
        if (forward and outcomes is previous_execution['action_outcomes'].get(pid) and
                records is previous_execution['request_records'].get(pid)):
            charge_visits('validation_outcome_checks',len(outcomes),since=3)
            continue
        completed = set()
        for outcome in counted(outcomes,'validation_outcome_checks',since=3):
            _fields(outcome,('request_id','action_id','at_tick','status','reason'),'action outcome')
            identifier(outcome['request_id'],'outcome request id')
            identifier(outcome['reason'],'outcome reason')
            integer(outcome['at_tick'],'outcome tick')
            entry = records.get(outcome['request_id'])
            action_id = outcome['action_id']
            if (entry is None or entry['result']['action_id'] != action_id or
                    not isinstance(action_id,str) or not ID_PATTERN.fullmatch(action_id) or
                    int(action_id[1:],16) >= next_id or outcome['at_tick'] > now or
                    outcome['status'] not in ('completed','interrupted') or action_id in completed):
                raise ValueError('Invalid L2 action outcome')
            completed.add(action_id)
    current = execution['round']
    # The sealed roster belongs to the observed complete boundary. During the
    # next tick a phase-10 respawn may add a live player before state.tick is
    # published; that new life was not eligible to submit in the old round.
    if (current is not None and current['sealed'] and current['observed_tick']==state['tick']
            and cursor['tick']==state['tick']):
        required = {pid for pid,p in state['players'].items() if p['life']['kind'] == 'alive'}
        if not required.issubset(current['submitted']):
            raise ValueError('Sealed round is missing required players')
    pending_order = [(item['tick'],item['phase'],l2_actions.ORDER[item['group']],
                      roster_order[item['player_id']],item['request_id']) for item in execution['pending_requests']]
    if pending_order != sorted(pending_order): raise ValueError('L2 pending request order mismatch')
    if len(execution['pending_tasks']) > limits['active_scheduled_tasks'] or len(execution['pending_intents']) > limits['pending_intents'] or len(execution['seen_messages']) > limits['seen_messages_and_requests']:
        raise ValueError('L2 execution budget exceeded')
    # A new round makes the previous boundary's feedback available. Retained
    # history remains recoverable, but only newer results/events and packet
    # errors from that round count against the pending feedback limit.
    feedback_index = _cache.feedback if _cache is not None and plain_json else None
    feedback_proof = _cache.feedback_validation if feedback_index is not None and limits['schema_version'] >= 3 else None
    if feedback_proof is None:
        feedback_since, feedback_counts = pending_feedback_base(state, now, _index=feedback_index)
    else:
        feedback_since, feedback_counts, feedback_context = feedback_proof.counts(state, now, feedback_index, entries)
    messages=execution['seen_messages']
    prior_messages=previous_execution['seen_messages'] if forward else None
    prior_ledger=(_cache.ledger if prior_messages is not None and
                  (messages is prior_messages or _ledger_parent is prior_messages) else None)
    appended_ids = appended_commits = None
    if prior_ledger is None:
        facts=0; commit_ids=set(); feedback_events=[]
        added=messages.items()
    else:
        charge_visits('validation_message_checks',len(prior_messages),since=3)
        facts,commit_ids,feedback_events=prior_ledger
        for happened_at,encoded in feedback_events:
            if feedback_since<happened_at<=now:
                add_pending_feedback_fact(state,feedback_since,now,feedback_counts,json.loads(encoded))
        if messages is prior_messages:
            added=()
        else:
            # The private transaction builder only appends new message IDs.
            # Old key bindings, timestamps and cause links are still valid.
            added=_appended_message_items(messages,len(prior_messages))
            commit_ids=commit_ids.copy(); feedback_events=feedback_events.copy()
            appended_ids, appended_commits = set(), set()
    for msg_id,encoded in counted(added,'validation_message_checks',since=3):
        if not isinstance(encoded,str):raise ValueError('Invalid message fingerprint')
        message_id,category,commit_id,cause_id,happened_at,kind,created_at,message_phase,_=_inspect_ledger_message(encoded)
        if message_id!=msg_id or not ID_PATTERN.fullmatch(msg_id) or int(msg_id[1:],16)>=next_id:
            raise ValueError('Invalid message ledger')
        if appended_ids is not None:
            appended_ids.add(msg_id)
        if category=='fact':
            if (happened_at,message_phase)>at:raise ValueError('L2 fact lies in the future of the execution cursor')
            facts+=1
            if not ID_PATTERN.fullmatch(commit_id) or int(commit_id[1:],16)>=next_id:
                raise ValueError('Invalid commit ID')
            commit_ids.add(commit_id)
            if appended_commits is not None:
                appended_commits.add(commit_id)
            if kind in ('melee_hit','arrow_hit','tnt_hit','trap_triggered'):
                feedback_events.append((happened_at,encoded))
                if feedback_since<happened_at<=now:
                    add_pending_feedback_fact(state,feedback_since,now,feedback_counts,json.loads(encoded))
        elif created_at>now:
            raise ValueError('L2 message creation lies in the future of the execution cursor')
        if cause_id is not None and cause_id not in messages:raise ValueError('Unknown message cause')
    ledger=facts,commit_ids,feedback_events
    if any(count>limits['pending_feedback_per_player'] for count in feedback_counts.values()):
        raise ValueError('L2 feedback budget exceeded')
    if limits['schema_version']>=3:
        if feedback_proof is None:
            sizes = pending_feedback_utf8_sizes(state, now=now, counts=feedback_counts,
                                                _events=feedback_events, _index=feedback_index)
        else:
            sizes = feedback_proof.sizes(state, now, feedback_counts, feedback_events, feedback_index,
                                         feedback_context)
        if any(size>limits['pending_feedback_bytes_per_player'] for size in sizes.values()):
            raise ValueError('L2 feedback utf8_bytes budget exceeded')
    # The key view can compare the smaller collection without walking the
    # entire message history. Preserve iteration behavior for custom JSON types.
    messages_disjoint = messages.keys().isdisjoint if plain_json else lambda ids: ids.isdisjoint(messages)
    if prior_ledger is None or not plain_json:
        if (execution['log_cursor']!=facts or not messages_disjoint(instances) or not messages_disjoint(terrain.ids) or
                not commit_ids.isdisjoint(instances) or not commit_ids.isdisjoint(terrain.ids) or
                not messages_disjoint(commit_ids)):
            raise ValueError('Invalid fact count or ID collision')
    else:
        # Reuse the disjoint sets from the validated prefix wherever the
        # current scene or terrain has kept its identifiers.
        prior_scene = _cache.scene
        if prior_scene is None or instances is not prior_scene.ids:
            messages_to_check = messages_disjoint
            commits_to_check = commit_ids
        else:
            messages_to_check = (appended_ids or set()).isdisjoint
            commits_to_check = appended_commits or set()
        if (execution['log_cursor'] != facts
                or not messages_to_check(instances) or not commits_to_check.isdisjoint(instances)
                or (terrain is not _cache.terrain and
                    (not messages_disjoint(terrain.ids) or not commit_ids.isdisjoint(terrain.ids)))
                or (appended_ids is not None and
                    (not terrain.ids.isdisjoint(appended_ids) or not terrain.ids.isdisjoint(appended_commits)
                     or not commit_ids.isdisjoint(appended_ids) or not messages_disjoint(appended_commits)))):
            raise ValueError('Invalid fact count or ID collision')
    raw_tasks = execution['pending_tasks']
    task_data = (_cache.tasks if previous is not None and raw_tasks is previous['execution']['pending_tasks']
                 else None)
    proven_tasks=task_data is not None
    task_rows = prior_task_rows = _cache.task_rows if _cache is not None and plain_json else None
    if task_data is None:
        task_data = []
        reused = task_rows
        if reused is not None:
            task_rows = {}
        for value in counted(raw_tasks,'validation_task_checks',since=3):
            row = None if reused is None else reused.get(id(value))
            if row is None:
                encoded = _json(value)
                task = _inspect_ledger_message(encoded)[-1]
            else:
                _, (encoded, task) = row
            if task is None or execution['seen_messages'].get(task.task_id)!=encoded:
                raise ValueError('Invalid task time or ledger')
            proof = (encoded,task) if row is None else row[1]
            task_data.append(proof)
            if task_rows is not None:
                task_rows[id(value)] = (value,proof) if row is None else row
        keys = [task.key for _,task in task_data]
        if keys != sorted(keys) or len({task.task_id for _,task in task_data}) != len(task_data):
            raise ValueError('Invalid pending task order')
    elif prior_ledger is not None:
        charge_visits('validation_task_checks',len(task_data),since=3)
    else:
        # Task contents are immutable; ledger bindings can change with a plan.
        for encoded,task in counted(task_data,'validation_task_checks',since=3):
            if execution['seen_messages'].get(task.task_id)!=encoded:
                raise ValueError('Invalid task time or ledger')
    tasks = [task for _,task in task_data]
    if len(set(execution['cancelled'])) != len(execution['cancelled']) or any(
        value not in execution['seen_messages'] or _inspect_ledger_message(execution['seen_messages'][value])[1] != 'task'
        for value in execution['cancelled']): raise ValueError('Invalid cancelled task')
    if proven_tasks:
        if tasks:
            first=(tasks[0].execute_at,tasks[0].phase)
            if first<at or boundary and first==at:raise ValueError('Invalid task time or ledger')
    else:
        task_phases={'generator_spawn':25,'global_bed_destruction':50,'game_end':90,
                     'natural_regeneration':55,'expire_l2_effect':0,'expire_ground_item':0,
                     'expire_arrow':0,'explode_tnt':45,'respawn':10}
        for task in tasks:
            due=(task.execute_at,task.phase)
            if due<at or boundary and due==at:raise ValueError('Invalid task time or ledger')
            if task.kind not in task_phases or task.phase!=task_phases[task.kind]:
                raise ValueError('Unsupported L2 task or phase')
    prior_bindings = (_cache.task_index if task_rows is not None and previous_execution is not None and
                      execution['cancelled'] is previous_execution['cancelled'] else None)
    same_task_bindings = prior_bindings is not None and proven_tasks
    if task_rows is not None:
        task_index = (prior_bindings if same_task_bindings else
                      _indexed_task_bindings(task_rows,prior_task_rows,prior_bindings,execution['cancelled']))
        active_tasks,mandatory=task_index

        def has_task(kind,due,*values):
            return (kind,due,values) in active_tasks
    else:
        task_index=None
        active_tasks={};mandatory={'global_bed_destruction':[],'game_end':[]}
        cancelled=set(execution['cancelled'])
        for task,raw in zip(tasks,raw_tasks):
            if task.kind in mandatory:mandatory[task.kind].append(task)
            if task.task_id not in cancelled:
                payload=raw['payload'] if plain_json else task.payload
                active_tasks.setdefault((task.kind,task.execute_at),[]).append(payload)

        def has_task(kind,due,*values):
            return dict(zip(_TASK_FIELDS[kind],values)) in active_tasks.get((kind,due),())
    # Matching depends on the active queue and each collection's contents.
    # Task deadlines and mandatory schedule conditions still depend on time.
    if not same_task_bindings or state['generators'] is not previous['generators']:
        for gid,gen in state['generators'].items():
            if not has_task('generator_spawn',gen['next_spawn_at'],gid,gen['schedule_id']):
                raise ValueError('Generator missing schedule')
    if not same_task_bindings or state['players'] is not previous['players']:
        for pid,player in state['players'].items():
            life = player['life']; index = player['life_index']
            if life['kind'] == 'respawning':
                if not has_task('respawn',life['respawn_at'],pid,index,life['respawn_at']):
                    raise ValueError('Respawn missing schedule')
            if life['kind'] != 'alive': continue
            regen = life['regeneration']
            if not has_task('natural_regeneration',regen['next_trigger_at'],pid,index,regen['schedule_id']):
                raise ValueError('Regeneration missing schedule')
            for effect in life['effects']:
                if not has_task('expire_l2_effect',effect['expires_at'],pid,index,effect['effect_id']):
                    raise ValueError('Effect missing expiry schedule')
    if not same_task_bindings or state['entities'] is not previous['entities']:
        for entity_id,entity in state['entities'].items():
            kind = entity['kind']
            task_kind,due = (('expire_ground_item',entity['expires_at']) if kind == 'ground_item' else
                             ('expire_arrow',entity['expires_at']) if kind == 'arrow' else
                             ('explode_tnt',entity['detonate_at']))
            if not has_task(task_kind,due,entity_id):
                raise ValueError('Entity missing matching schedule')
    bed_tick=profile['schedule']['global_bed_destruction_tick']; end_tick=profile['schedule']['game_end_tick']
    for kind,due,phase in (('global_bed_destruction',bed_tick,50),('game_end',end_tick,90)):
        matching=mandatory[kind]
        if (len(matching)>1 or any(task.execute_at!=due or task.payload_json!='{}' or task.task_id in execution['cancelled']
                                  for task in matching)):
            raise ValueError(f'Invalid mandatory L2 schedule task: {kind}')
        if (now,cursor['phase'])<(due,phase) and state['result'] is None and not has_task(kind,due):
            raise ValueError(f'Missing mandatory L2 schedule task: {kind}')
    if (now,cursor['phase'])>(bed_tick,50) and any(
            team['bed_state']['status']=='present' for team in state['teams'].values()):
        raise ValueError('L2 beds remain after scheduled destruction')
    if boundary and now>=end_tick and state['result'] is None:
        raise ValueError('L2 Game End boundary has no result')
    intents = [Intent.from_dict(value) for value in execution['pending_intents']]
    if boundary and intents: raise ValueError('Complete L2 boundary cannot have pending intents')
    if len({intent.intent_id for intent in intents}) != len(intents): raise ValueError('Duplicate intents')
    for intent in intents:
        if intent.created_at != cursor['tick'] or intent.target_phase <= cursor['phase'] or execution['seen_messages'].get(intent.intent_id) != _json(intent.to_dict()):
            raise ValueError('Invalid pending intent')
        if intent.kind not in ('damage_candidate','void_death_candidate') or intent.target_phase != 60:
            raise ValueError('Unsupported L2 intent')
        if intent.kind == 'damage_candidate':
            validate_damage_candidate(intent.to_dict()['payload'],state)
        else:
            validate_void_candidate(intent.to_dict()['payload'],state)
    if set(execution['attributed_beds']) != team_ids: raise ValueError('Invalid bed counters')
    for count in execution['attributed_beds'].values(): integer(count,'bed counter')
    if state['result'] is not None:
        from .l2_outcome import active_teams, scores_for, score_leaders
        result=state['result']; _fields(result,('kind','winner_team_id','reason','tick','leaders','scores'),'L2 result')
        integer(result['tick'],'result tick',1)
        if not isinstance(result['leaders'],list) or not isinstance(result['scores'],dict):
            raise ValueError('Invalid L2 result comparison')
        for score in result['scores'].values():
            _fields(score,('remaining_players','attributed_beds'),'L2 result score')
            integer(score['remaining_players'],'remaining players')
            integer(score['attributed_beds'],'attributed beds')
        if result['tick']!=now or cursor['phase']!=90:
            raise ValueError('L2 result must be at its completed outcome phase')
        active=active_teams(state,definitions)
        if result['reason']=='game_end':
            if result['tick']!=profile['schedule']['game_end_tick'] or len(active)<2:
                raise ValueError('Invalid L2 Game End time or teams')
            scores=scores_for(state,active); leaders=score_leaders(scores)
        elif result['reason'] in ('elimination','mutual_elimination'):
            if (result['reason']=='elimination' and len(active)!=1 or
                    result['reason']=='mutual_elimination' and active):
                raise ValueError('L2 elimination result does not match lives')
            scores={}; leaders=active
        else: raise ValueError('Invalid L2 result reason')
        winner=leaders[0] if len(leaders)==1 else None
        if (result['scores']!=scores or result['leaders']!=leaders or result['winner_team_id']!=winner or
                result['kind']!=('win' if winner is not None else 'draw')):
            raise ValueError('L2 result does not match the recorded comparison')
    if (previous_execution is None or execution['rng_seed_hex'] is not previous_execution['rng_seed_hex'] or
            execution['rng_states'] is not previous_execution['rng_states']):
        if (not isinstance(execution['rng_seed_hex'],str) or not re.fullmatch(r'[0-9a-f]{16}',execution['rng_seed_hex']) or
                not isinstance(execution['rng_states'],dict) or set(execution['rng_states'])!=set(RNG_STREAMS)):
            raise ValueError('Invalid L2 RNG streams')
        for value in execution['rng_states'].values():
            if not isinstance(value,list) or len(value)!=3 or not isinstance(value[1],list):raise ValueError('Invalid RNG state')
            try:random.Random().setstate((value[0],tuple(value[1]),value[2]))
            except (TypeError,ValueError) as error:raise ValueError('Invalid RNG state') from error
    if _cache is not None:
        _cache.json_state = state if plain_json else None
        _cache.terrain = terrain if plain_json else None
        _cache.tasks = task_data if plain_json else None
        _cache.task_rows = task_rows if plain_json else {}
        _cache.task_index=task_index if plain_json else None
        _cache.accepted_requests = accepted_requests if plain_json else None
        _cache.active_sizes = active_sizes
        _cache.ledger = ledger if plain_json else None
        _cache.players = player_proofs if plain_json else {}
        _cache.scene = scene if plain_json else None
        _cache.validation_work=geometry_delta(start) if plain_json else None
        _cache.execution_work=(state, geometry_delta(execution_start)) if record_execution else None
        _cache.projectile_bounds=(bounds,beds) if plain_json else None
        _cache.cancelled_ordered=plain_json and all(a<=b for a,b in zip(execution['cancelled'],execution['cancelled'][1:]))
        keys=[(item['target_phase'],item['id']) for item in execution['pending_intents']]
        _cache.intents_ordered=all(a<=b for a,b in zip(keys,keys[1:]))
        _cache.boundary=boundary


def reuse_l2_boundary_validation(state,cache):
    """Account for an observation of the exact boundary already validated by the engine."""
    return (cache is not None and cache.boundary and cache.json_state is state and
            replay_geometry(cache.validation_work,allow_new_scope=True))


def reuse_l2_flat_input(candidate, previous, cache):
    """Publish request rows constructed by the owned, fresh-packet receiver."""
    if (cache.json_state is not previous or not cache.boundary or cache.accepted_requests is None
            or geometry_snapshot() is not None or candidate['tick'] >= MAX_SAFE_INTEGER):
        return False
    execution, old = candidate['execution'], previous['execution']
    if execution['revision'] > MAX_SAFE_INTEGER:
        return False
    limits = candidate['execution_limits']
    records, earlier = execution['request_records'], old['request_records']
    total = len(execution['seen_messages']) + sum(map(len, records.values()))
    if total > limits['seen_messages_and_requests']:
        raise ValueError('Message/request ledger budget exceeded')
    if limits['schema_version'] >= 2:
        enforce_history_limits(execution,limits['history_limits'],_previous=old,_sizes=cache.history_sizes)
    if limits['schema_version'] >= 3:
        active = cached_active_sizes(candidate,limits['active_limits'],limits['ground_units'],cache.active_sizes)
        if active is None:
            return False
        cache.active_sizes = active

    # The receiver has appended accepted records and their pending tasks in
    # canonical order. Accepted requests have no processed tick and add no
    # feedback to this observation window.
    accepted = cache.accepted_requests.copy()
    for pid, rows in records.items():
        prior = earlier.get(pid)
        if rows is not prior:
            suffix = _appended_message_items(rows,len(prior) if prior is not None else 0)
            accepted[pid] = accepted.get(pid, ()) + tuple(request_id for request_id,_ in suffix)
    cache.accepted_requests = accepted
    cache.json_state = candidate
    cache.validation_work = None
    cache.execution_work = None
    return True


def reuse_l2_round_update(candidate, cache):
    """Check a round-only submission or seal on an already validated boundary."""
    if cache is None or not cache.boundary or cache.json_state is None:
        return False
    previous = cache.json_state
    if type(candidate) is not dict or candidate.keys() != previous.keys():
        return False
    execution, earlier = candidate['execution'], previous['execution']
    if type(execution) is not dict or execution.keys() != earlier.keys():
        return False
    before, after = earlier['round'], execution['round']
    if (before is None or before['sealed'] or type(after) is not dict or after.keys() != before.keys()
            or after['id'] is not before['id'] or after['observed_tick'] is not before['observed_tick']):
        return False
    revision = execution['revision']
    if (type(revision) is not int or revision != earlier['revision'] + 1 or revision > MAX_SAFE_INTEGER
            or any(candidate[key] is not value for key,value in previous.items() if key != 'execution')
            or any(execution[key] is not value for key,value in earlier.items() if key not in ('revision','round'))):
        return False
    submitted = after['submitted']
    if after['sealed'] is True:
        if submitted is not before['submitted']:
            return False
        required = {pid for pid,player in candidate['players'].items() if player['life']['kind'] == 'alive'}
        if not required.issubset(submitted) or not replay_geometry(cache.validation_work,allow_new_scope=True):
            return False
        # Sealing makes the current round one byte smaller.
    else:
        if after['sealed'] is not False or type(submitted) is not list or geometry_snapshot() is not None:
            return False
        players = candidate['players']
        if (len(submitted) > len(players) or any(type(pid) is not str or pid not in players for pid in submitted)
                or len(set(submitted)) != len(submitted)):
            return False
        limits = candidate['execution_limits']
        if limits['schema_version'] >= 3:
            active = cached_active_sizes(candidate,limits['active_limits'],limits['ground_units'],cache.active_sizes)
            if active is None:
                return False
            cache.active_sizes = active
    cache.json_state = candidate
    return True


def reuse_l2_finalization(candidate, cache):
    """Publish a quiet phase tail using the checked state from this same tick."""
    if cache is None or cache.json_state is None or cache.boundary or cache.scene is None:
        return False
    previous = cache.json_state
    tick = candidate.get('tick')
    if (type(candidate) is not dict or type(tick) is not int or tick != previous['tick'] + 1 or tick > MAX_SAFE_INTEGER
            or candidate.keys() != previous.keys() or candidate['result'] is not None):
        return False
    execution, earlier = candidate['execution'], previous['execution']
    if type(execution) is not dict or execution.keys() != earlier.keys():
        return False
    cursor = execution['cursor']
    if (type(cursor) is not dict or cursor != {'tick':tick,'phase':90}
            or type(cursor['tick']) is not int or type(cursor['phase']) is not int
            or earlier['cursor']['tick'] != tick):
        return False
    # Entering each remaining phase advances revision even when there was no
    # work to commit. All other execution values must still be the same.
    revision = execution['revision']
    remaining_phases = len(PHASES) - 1 - PHASES.index(earlier['cursor']['phase'])
    if (type(revision) is not int or revision != earlier['revision'] + remaining_phases
            or revision > MAX_SAFE_INTEGER
            or any(candidate[key] is not value for key,value in previous.items() if key not in ('tick','execution'))
            or any(execution[key] is not value for key,value in earlier.items() if key not in ('cursor','revision'))):
        return False

    at = (tick,90)
    if cache.scene.valid_through < at or execution['pending_intents']:
        return False
    if cache.tasks:
        task = cache.tasks[0][1]
        if (task.execute_at,task.phase) <= at:
            return False
    requests = execution['pending_requests']
    if requests and (requests[0]['tick'],requests[0]['phase']) < at:
        return False
    schedule = cache.definition_data[1]['schedule']
    if tick >= schedule['game_end_tick']:
        return False
    if tick >= schedule['global_bed_destruction_tick'] and any(
            team['bed_state']['status'] == 'present' for team in candidate['teams'].values()):
        return False
    if not replay_geometry(cache.validation_work):
        return False
    cache.json_state = candidate
    cache.boundary = True
    return True


def reuse_l2_round_open(candidate, cache):
    """Check a new round at an already verified, unmetered boundary."""
    if cache is None or not cache.boundary or cache.json_state is None or geometry_snapshot() is not None:
        return False
    previous = cache.json_state
    execution, earlier = candidate['execution'], previous['execution']
    current = execution['round']
    if (type(candidate) is not dict or type(execution) is not dict or
            type(current) is not dict or current.keys() != {'id','observed_tick','sealed','submitted'} or
            current['sealed'] is not False or type(current['submitted']) is not list or current['submitted'] or
            current['observed_tick'] is not previous['tick'] or type(current['id']) is not str):
        return False
    revision = execution['revision']
    if (type(revision) is not int or revision != earlier['revision']+1 or revision > MAX_SAFE_INTEGER or
            execution['packet_errors'] or execution['pending_requests'] or
            candidate.keys() != previous.keys() or execution.keys() != earlier.keys() or
            any(candidate[key] is not value for key,value in previous.items() if key!='execution') or
            any(execution[key] is not value for key,value in earlier.items()
                if key not in ('revision','round','round_history'))):
        return False
    round_id = current['id']
    history, old_history = execution['round_history'], earlier['round_history']
    if (type(history) is not dict or len(history) != len(old_history)+1 or round_id in old_history or
            history.get(round_id) is not previous['tick'] or
            any(type(key) is not str or type(value) is not int or
                (key != round_id and old_history.get(key) is not value) for key,value in history.items())):
        return False
    # The observed tick equals the feedback window's end. With no packet
    # errors there are no published feedback rows or events in that window.
    identifier(round_id,'round id')
    limits = previous['execution_limits']
    if limits['schema_version'] >= 2:
        enforce_history_limits(execution,limits['history_limits'],_previous=earlier,
                               _sizes=cache.history_sizes,_append_round=(old_history,round_id))
    if limits['schema_version'] >= 3:
        active = cached_active_sizes(candidate,limits['active_limits'],limits['ground_units'],cache.active_sizes)
        if active is None:
            return False
        if _EMPTY_FEEDBACK_SIZE > limits['pending_feedback_bytes_per_player']:
            raise ValueError('L2 feedback utf8_bytes budget exceeded')
        cache.active_sizes = active
    cache.feedback.append_round(history,old_history,round_id,current['observed_tick'])
    cache.json_state = candidate
    cache.validation_work = None
    return True


@lru_cache(maxsize=1)
def _empty_arrow_plan_bytes():
    # Exclude the three 1-digit counters and the two entity table brackets.
    return transaction_usage(ChangeSet(0,0,0))['plan_utf8_bytes'] - 5


def _carry_arrow_scene(cache, state, entities):
    """Keep the scene proof when the only entity edits are verified positions."""
    scene=cache.scene
    execution=state['execution']
    if (scene is None or scene.entities.source is not state['entities']
            or any(old is not state[key] for old,key in zip(scene.inputs,
                       ('players','teams','terrain','generators','containers','entities')))
            or scene.inputs[6] is not execution['pending_intents']
            or cache.projectile_bounds != (scene.bounds,scene.beds)):
        return
    # Position checks visit every present bed on success. Metadata, deadlines,
    # allocation, source lives and charged work still belong to this scene.
    source=replace(scene.entities,source=entities,changes=None)
    cache.scene=replace(scene,inputs=scene.inputs[:5]+(entities,scene.inputs[6]),entities=source)


def commit_quiet_arrow_moves(state, arrows, sweep_work, cache):
    """Stage already swept, contact-free moves with their ordered commit limits.

    The first arrow was processed normally and measured an identical sweep.
    Any unproven row or insufficient budget leaves the ordinary per-arrow loop
    to run from the same state, preserving its first failure and partial work.
    """
    execution=state['execution']
    budget=state['execution_limits']
    limits=budget.get('transaction_limits')
    revision=execution['revision']
    validation_work=cache.validation_work
    source, sweep_counts, extra = sweep_work
    if (cache.json_state is not state or cache.projectile_bounds is None or cache.active_sizes is None
            or not cache.intents_ordered or not cache.cancelled_ordered or limits is None
            or budget['schema_version']<3 or source.revision!=3 or source.extra_limit is not None or extra
            or validation_work is None or validation_work[0] is not source or validation_work[2]
            or revision+len(arrows)>MAX_SAFE_INTEGER):
        return None
    sizes, parent, rows, totals, units = cache.active_sizes
    entities=state['entities']
    if parent is not entities or limits['facts_utf8_bytes']<2:
        return None
    plan_overhead=_empty_arrow_plan_bytes()+2*len(str(execution['next_id']))+2
    arrow_count,arrow_bytes=totals['arrow']
    other_bytes=sum(total[1] for total in totals.values())-arrow_bytes
    active=budget['active_limits']
    arrow_limit=active['arrows']['utf8_bytes']-arrow_count-1
    entity_limit=active['entities']['utf8_bytes']-other_bytes-len(entities)-1
    size_limit=min(arrow_limit,entity_limit)
    bounds,beds=cache.projectile_bounds
    changes={}
    for offset,arrow in enumerate(arrows):
        entity_id=arrow['entity_id']
        spatial=arrow['spatial']
        old_x,old_z=spatial['x'],spatial['z']
        x=float(old_x)+float(spatial['velocity_x'])
        z=float(old_z)+float(spatial['velocity_z'])
        if (not (bounds[0]<=x<bounds[1] and bounds[2]<=z<bounds[3])
                or any(left<x<right and bottom<z<top for left,right,bottom,top in beds)):
            return None
        old_arrow, old_size = rows[entity_id]
        if old_arrow is not arrow:
            return None
        # These are finite built-in numbers from the validated row. The
        # canonical JSON encoder uses their Python spellings, including -0.0.
        size=old_size+len(repr(x))+len(repr(z))-len(repr(old_x))-len(repr(old_z))
        arrow_bytes+=size-old_size
        if arrow_bytes>size_limit or size+plan_overhead+len(str(revision+offset))>limits['plan_utf8_bytes']:
            return None
        changes[entity_id]=({**arrow,'spatial':{**spatial,'x':x,'z':z}},size)

    tasks=len(execution['pending_tasks'])
    intents=len(execution['pending_intents'])
    if intents>budget['pending_intents'] or len(execution['seen_messages'])>budget['seen_messages_and_requests']:
        return None
    counts=Counter(sweep_counts)
    counts.update(validation_work[1])
    counts['transaction_attempts']+=1
    if tasks: counts['transaction_task_scans']+=tasks
    counts['transaction_task_sort_items']+=tasks
    if intents: counts['transaction_intent_scans']+=intents
    counts['transaction_intent_sort_items']+=intents
    if state['terrain']: counts['transaction_terrain_id_scans']+=2*len(state['terrain'])
    counts['transaction_entity_id_scans']+=2*len(entities)
    work=source,{key:count*len(arrows) for key,count in counts.items()},0
    if not replay_geometry(work):
        return None

    updated_entities=entities.copy()
    updated_entities.update((key,row) for key,(row,_) in changes.items())
    candidate={**state,'entities':updated_entities,'execution':{**execution,'revision':revision+len(arrows)}}
    cache.active_sizes=(sizes,updated_entities,rows | changes,totals | {'arrow':(arrow_count,arrow_bytes)},units)
    _carry_arrow_scene(cache,state,updated_entities)
    cache.json_state=candidate
    return candidate


def validate_arrow_position_update(candidate,previous,entity_id,cache):
    """Reuse a same-phase proof when one existing arrow only changes position.

    The transaction builder guarantees that `entity_id` is the only entity row
    it touched. Check all other inputs to the prior validation before borrowing
    its result and charges. Return false for the full, ordered checks.
    """
    if cache.json_state is not previous or cache.projectile_bounds is None:
        return False
    old=previous['entities'].get(entity_id); updated=candidate['entities'].get(entity_id)
    if (old is None or updated is None or old['kind']!='arrow' or type(updated) is not dict or
            updated.keys()!=old.keys()):
        return False
    if any(type(updated[key]) is not type(old[key]) or updated[key]!=old[key]
           for key in ('entity_id','kind','created_at','expires_at')):
        return False
    source=old['source']; other=updated['source']
    if type(other) is not dict or source.keys()!=other.keys() or any(
            type(other[key]) is not type(value) or other[key]!=value for key,value in source.items()):
        return False
    spatial=updated['spatial']; prior=old['spatial']
    if type(spatial) is not dict or spatial.keys()!=prior.keys():return False
    if any(type(spatial[key]) is not type(prior[key]) or spatial[key]!=prior[key]
           for key in ('velocity_x','velocity_z')):
        return False
    x,z=spatial['x'],spatial['z']
    if type(x) is not float or type(z) is not float:return False
    bounds,beds=cache.projectile_bounds
    if (not (bounds[0]<=x<bounds[1] and bounds[2]<=z<bounds[3]) or
            any(left<x<right and bottom<z<top for left,right,bottom,top in beds)):
        return False
    if any(candidate[key] is not value for key,value in previous.items() if key not in ('execution','entities')):
        return False
    execution=candidate['execution']
    if (execution['revision']>MAX_SAFE_INTEGER or any(execution[key] is not value
            for key,value in previous['execution'].items() if key!='revision')):
        return False
    active=cache.active_sizes
    limits=candidate['execution_limits']
    if limits['schema_version']>=3:
        if active is None:return False
        try:active=cached_active_sizes(candidate,limits['active_limits'],limits['ground_units'],active,
                                       _account=False,_moved_arrow=entity_id)
        except ValueError:return False
        if active is None:return False
    if not replay_geometry(cache.validation_work):return False
    cache.active_sizes=active
    _carry_arrow_scene(cache,previous,candidate['entities'])
    cache.json_state=candidate
    return True


def validate_void_candidate(payload, state):
    _fields(payload,('player_id','life_index','position'),'void candidate')
    if payload['player_id'] not in state['players']:
        raise ValueError('Unknown void candidate player')
    integer(payload['life_index'],'void life index',1)
    if payload['life_index'] > state['players'][payload['player_id']]['life_index']:
        raise ValueError('Void candidate references a future life')
    _fields(payload['position'],('x','z'),'void position')
    for value in payload['position'].values(): _number(value,'void position')


def validate_damage_candidate(payload, state):
    """Validate lineage without requiring the original attacker or entity to survive."""
    _fields(payload,('source','target','mechanism','amount','knockback_x','knockback_z'),'damage candidate')
    source,target = payload['source'],payload['target']
    _fields(source,('player_id','life_index','team_id','entity_id','entity_created_at'),'damage source')
    _fields(target,('player_id','life_index'),'damage target')
    players = state['players']
    if source['player_id'] not in players or target['player_id'] not in players or players[source['player_id']]['team_id'] != source['team_id']:
        raise ValueError('Unknown damage source or target')
    for reference in (source,target):
        integer(reference['life_index'],'damage life index',1)
        if reference['life_index'] > players[reference['player_id']]['life_index']:
            raise ValueError('Damage references a future life')
    if payload['mechanism'] not in ('melee','arrow','tnt'):
        raise ValueError('Invalid damage mechanism')
    if source['entity_id'] is not None:
        identifier(source['entity_id'],'damage source entity')
        if not ID_PATTERN.fullmatch(source['entity_id']) or int(source['entity_id'][1:],16) >= state['execution']['next_id']:
            raise ValueError('Unknown damage source entity')
    if payload['mechanism'] == 'melee' and source['entity_id'] is not None or payload['mechanism'] != 'melee' and source['entity_id'] is None:
        raise ValueError('Damage mechanism/source mismatch')
    if payload['mechanism']=='melee':
        if source['entity_created_at'] is not None: raise ValueError('Invalid melee entity timestamp')
    else:
        integer(source['entity_created_at'],'damage entity created_at')
        if source['entity_created_at'] > state['execution']['cursor']['tick']:
            raise ValueError('Damage source creation lies in the future')
    _number(payload['amount'],'damage',minimum=0)
    _number(payload['knockback_x'],'knockback_x'); _number(payload['knockback_z'],'knockback_z')


def live_damage_target(payload, state):
    """A stale target life is not the player's later life, even if the ID is the same."""
    validate_damage_candidate(payload,state)
    target = state['players'][payload['target']['player_id']]
    if target['life_index'] != payload['target']['life_index'] or target['life']['kind'] != 'alive':
        return None
    return target['player_id']


class L2Boundary:
    """Validated state, request intake and atomic commits; no tick processor."""
    boundary_engine='boundary-v1'
    def __init__(self,definitions,state,*,initial_facts=()):
        validate_l2_state(state,definitions,boundary=True)
        self.definitions = definitions
        self._state = deepcopy(state)
        self._initial_facts = tuple(deepcopy(initial_facts))

    @classmethod
    def create(cls,definitions,*,seed,limits,match_id=None,preset=None):
        state,facts = create_l2_state(definitions,seed=seed,limits=limits,match_id=match_id,preset=preset)
        return cls(definitions,state,initial_facts=facts)

    @property
    def state(self): return deepcopy(self._state)

    @property
    def initial_facts(self): return tuple(deepcopy(self._initial_facts))

    def _publish_input(self,candidate):
        candidate['execution']['revision'] += 1
        validate_l2_state(candidate,self.definitions,boundary=True)
        self._state = candidate

    def open_round(self,round_id):
        identifier(round_id,'decision round id')
        execution = self._state['execution']; current = execution['round']
        if current is not None and current['observed_tick'] == self._state['tick']:
            raise ValueError('A round already exists at this boundary')
        if round_id in execution['round_history'] or execution['pending_requests']:
            raise ValueError('Round ID already used or earlier input remains pending')
        # Round publication changes only execution and its history.
        candidate = self._state.copy()
        candidate['execution'] = execution.copy()
        candidate['execution']['round_history'] = execution['round_history'].copy()
        candidate['execution']['round'] = {'id':round_id,'observed_tick':candidate['tick'],
                                           'sealed':False,'submitted':[]}
        candidate['execution']['round_history'][round_id] = candidate['tick']
        self._publish_input(candidate)

    def receive_actions_batch(self,packets):
        from bedwars_arena.interfaces import l2_actions
        from bedwars_arena.interfaces.l2_feedback import public_receipt
        from bedwars_arena.interfaces.receiver import receive
        if not isinstance(packets,list): raise ValueError('Packets must be an array')
        candidate = self._state; replies = []
        for packet in packets:
            candidate,reply = receive(candidate,self.definitions,packet,action_spec=l2_actions,
                                      max_bytes=self._state['execution_limits']['input_bytes_per_player_per_round'],
                                      shape_limits=self._state['execution_limits'].get('input_shape_limits'),
                                      _share_unmodified=True)
            replies.append(public_receipt(reply))
        if candidate is not self._state:
            self._publish_input(candidate)
        return replies

    def receive_actions(self,packet):
        return self.receive_actions_batch([packet])[0]

    def seal_round(self):
        current = self._state['execution']['round']
        if current is None or current['observed_tick'] != self._state['tick'] or current['sealed']:
            raise ValueError('No open round at this boundary')
        required = {pid for pid,p in self._state['players'].items() if p['life']['kind'] == 'alive'}
        if not required.issubset(current['submitted']): raise ValueError('Required player packets are missing')
        candidate = self._state.copy()
        candidate['execution'] = self._state['execution'].copy()
        candidate['execution']['round'] = current.copy()
        candidate['execution']['round']['sealed'] = True
        self._publish_input(candidate)

    def commit(self,plan):
        candidate,facts = apply_plan(self._state,plan,budget=self._state['execution_limits'],
                                     validate=lambda value:validate_l2_state(value,self.definitions,boundary=True))
        self._state = candidate
        return tuple(fact.to_dict() for fact in facts)

    def snapshot(self):
        return {'kind':'bedwars-l2-world-boundary','schema_version':2,'runtime':runtime_info(),
                'boundary_revision':'l2-s5-1','boundary_engine':self.boundary_engine,
                'definition_ref':l2_definition_ref(self.definitions),
                'state':self.state}

    @classmethod
    def restore(cls,snapshot,definitions):
        _fields(snapshot,('kind','schema_version','runtime','boundary_revision','boundary_engine','definition_ref','state'),'L2 snapshot')
        if (snapshot['kind'] != 'bedwars-l2-world-boundary' or type(snapshot['schema_version']) is not int or
                snapshot['schema_version'] != 2 or snapshot['boundary_revision'] != 'l2-s5-1'):
            raise ValueError('Unsupported L2 snapshot')
        if snapshot['boundary_engine'] != cls.boundary_engine:
            raise ValueError('L2 snapshot engine mismatch')
        if snapshot['runtime'] != runtime_info() or snapshot['definition_ref'] != l2_definition_ref(definitions):
            raise ValueError('L2 snapshot runtime or definitions mismatch')
        return cls(definitions,deepcopy(snapshot['state']))
