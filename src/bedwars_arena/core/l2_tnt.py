"""L2 timed TNT placement, ordered explosions and support rechecks."""
from copy import deepcopy
import math

from .controls import _outcome
from .geometry import AABB, Vec2, distance, distance_to_aabb
from .geometry_work import charge, counted
from .l2_life import _require_phase, remove_effects
from .legality import _aim, _pending_void
from .messages import Intent, ScheduledTask
from .terrain import Terrain
from .transactions import ChangeSet


def placement_error(state,definitions,player_id,x,z):
    player=state['players'][player_id]
    if player['life']['kind']!='alive' or _pending_void(state,player): return 'WRONG_LIFE'
    life=player['life']; profile=definitions.profile._data_view()
    if life['held_item']!='tnt' or life['inventory'].get('tnt',0)<1: return 'ITEM_NOT_HELD'
    bounds=definitions.map._data_view()['bounds']
    if not (bounds['min_x']<=x<bounds['max_x'] and bounds['min_z']<=z<bounds['max_z']):
        return 'OUT_OF_BOUNDS'
    terrain=Terrain.from_world(state,definitions.map._data_view())
    target=Vec2(x+0.5,z+0.5); spatial=life['spatial']; origin=Vec2(spatial['x'],spatial['z'])
    if distance(origin,target)>profile['building']['range_blocks']: return 'OUT_OF_RANGE'
    if not _aim(player,target,profile['building']['facing_half_angle_degrees']): return 'BAD_FACING'
    if not terrain.line_of_sight(origin,target): return 'OCCLUDED'
    box=AABB(x,x+1,z,z+1)
    if any(box.overlaps(AABB(r['bounds']['min_x'],r['bounds']['max_x'],
                             r['bounds']['min_z'],r['bounds']['max_z']))
           for r in counted(definitions.map._data_view()['protected_regions'],'tnt_region_checks',since=3)): return 'PROTECTED_REGION'
    if not terrain.ground_at(x,z): return 'UNSUPPORTED_BLOCK'
    if ((x,z) in terrain.walls or any((bx,bz)==(x,z) for _,bx,bz in counted(terrain.beds,'tnt_bed_checks',since=3)) or
            any(e['kind']=='tnt' and e['cell']=={'x':x,'z':z}
                for e in counted(state['entities'].values(),'tnt_placement_entity_checks',since=3))):
        return 'OCCUPIED'
    return None


def _end_action(plan,state,player,tick,reason,status):
    updated=deepcopy(player); action=updated['life']['interaction']; updated['life']['interaction']=None
    outcomes=deepcopy(state['execution']['action_outcomes'])
    _outcome({'request_records':state['execution']['request_records'],'action_outcomes':outcomes},
             player['player_id'],action,tick,reason,status=status)
    plan.players[player['player_id']]=updated; plan.execution_updates['action_outcomes']=outcomes
    return updated


def check_placement(state,definitions,tick,player_id):
    _require_phase(state,tick,35)
    player=state['players'][player_id]
    if player['life']['kind']!='alive': return None
    action=player['life']['interaction']
    if action is None or action['kind']!='place_tnt': return None
    error=placement_error(state,definitions,player_id,action['params']['x'],action['params']['z'])
    if error is None: return None
    plan=ChangeSet.from_state(state); _end_action(plan,state,player,tick,'TARGET_INVALIDATED','interrupted')
    return plan


def complete_placement(state,definitions,tick,player_id):
    _require_phase(state,tick,45)
    player=state['players'][player_id]
    if player['life']['kind']!='alive' or _pending_void(state,player): return None
    action=player['life']['interaction']
    if action is None or action['kind']!='place_tnt': return None
    profile=definitions.profile._data_view(); rules=profile['tnt']
    if tick<action['started_at']+rules['placement_ticks']: return None
    x,z=action['params']['x'],action['params']['z']
    if placement_error(state,definitions,player_id,x,z) is not None:
        plan=ChangeSet.from_state(state); _end_action(plan,state,player,tick,'TARGET_INVALIDATED','interrupted')
        return plan
    plan=ChangeSet.from_state(state); updated=_end_action(plan,state,player,tick,'COMPLETED','completed')
    inventory=updated['life']['inventory']; inventory['tnt']-=1
    if not inventory['tnt']:
        del inventory['tnt']; updated['life']['held_item']=None
    if remove_effects(updated,'spawn_protection'):
        plan.emit(kind='protection_removed',tick=tick,phase=45,
                  payload={'player_id':player_id,'life_index':player['life_index']})
    entity_id=plan.allocate(); detonate=tick+rules['fuse_ticks']
    plan.entities[entity_id]={'entity_id':entity_id,'kind':'tnt','created_at':tick,'detonate_at':detonate,
        'cell':{'x':x,'z':z},'source':{'player_id':player_id,'life_index':player['life_index'],
                                        'team_id':player['team_id']}}
    plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='explode_tnt',created_at=tick,
        execute_at=detonate,phase=45,source_order=0,payload={'entity_id':entity_id}))
    plan.emit(kind='tnt_placed',tick=tick,phase=45,
              payload={'player_id':player_id,'life_index':player['life_index'],'entity_id':entity_id,'x':x,'z':z})
    return plan


def explode_tnt(state,definitions,task):
    """Plan one explosion from its own pre-blast world and commit all effects."""
    tick=task.execute_at; _require_phase(state,tick,45)
    if task.kind!='explode_tnt' or set(task.payload)!={'entity_id'}: raise ValueError('Invalid TNT task')
    plan=ChangeSet.from_state(state); plan.consume_tasks.append(task.task_id)
    entity=state['entities'].get(task.payload['entity_id'])
    if (task.task_id in state['execution']['cancelled'] or entity is None or entity['kind']!='tnt' or
            entity['detonate_at']!=tick):
        plan.diagnostics.append({'tick':tick,'phase':45,'task_id':task.task_id,'reason':'stale_instance'})
        return plan
    profile=definitions.profile._data_view(); rules=profile['tnt']; cell=entity['cell']
    center=Vec2(cell['x']+0.5,cell['z']+0.5); terrain=Terrain.from_world(state,definitions.map._data_view())
    radius=max(rules['wool_radius'],rules['wood_radius']); low_x=math.floor(center.x-radius)-1
    high_x=math.ceil(center.x+radius)+1; low_z=math.floor(center.z-radius)-1; high_z=math.ceil(center.z+radius)+1
    for x in range(low_x,high_x+1):
        for z in range(low_z,high_z+1):
            charge('tnt_blast_cells',since=3)
            block_distance=distance_to_aabb(center,AABB(x,x+1,z,z+1))
            for y in counted((-1,0),'tnt_blast_layers',since=3):
                key=f'{x},{y},{z}'; block=state['terrain'].get(key)
                if block is None: continue
                limit=rules['wool_radius'] if block['kind']=='wool' else rules['wood_radius'] if block['kind']=='wood' else None
                if limit is not None and block_distance<=limit: plan.terrain[key]=None
    for key in counted(list(plan.terrain),'tnt_removed_block_checks',since=3):
        x,y,z=map(int,key.split(','))
        if y==-1 and f'{x},0,{z}' in state['terrain']:
            plan.terrain[f'{x},0,{z}']=None
    plan.entities[entity['entity_id']]=None
    source=entity['source']; excluded=set()
    for row in counted(definitions.scenario._data_view()['players'],'tnt_damage_player_checks',since=3):
        pid=row['player_id']; player=state['players'][pid]
        if player['life']['kind']!='alive' or _pending_void(state,player): continue
        if player['team_id']==source['team_id'] and pid!=source['player_id']: continue
        pos=player['life']['spatial']; point=Vec2(pos['x'],pos['z']); delta=point-center; length=delta.length()
        if length>=rules['damage_radius'] or not terrain.line_of_sight(center,point): continue
        scale=1-length/rules['damage_radius']
        direction=delta.normalized() if length else Vec2(rules['overlap_direction_x'],rules['overlap_direction_z'])
        impulse=direction*(rules['max_knockback']*scale)
        payload={'source':{**source,'entity_id':entity['entity_id'],'entity_created_at':entity['created_at']},
                 'target':{'player_id':pid,'life_index':player['life_index']},'mechanism':'tnt',
                 'amount':rules['max_damage']*scale,'knockback_x':impulse.x,'knockback_z':impulse.z}
        plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='damage_candidate',created_at=tick,
                                             target_phase=60,payload=payload,caused_by={'category':'task','id':task.task_id}))
    changed={**state,'terrain':state['terrain'].copy()}
    for key in counted(plan.terrain,'tnt_apply_removals',since=3): changed['terrain'].pop(key,None)
    after=Terrain.from_world(changed,definitions.map._data_view()); physics=profile['physics']; ground=profile['ground_items']
    for row in counted(definitions.scenario._data_view()['players'],'tnt_support_player_checks',since=3):
        pid=row['player_id']; player=state['players'][pid]
        if player['life']['kind']!='alive' or _pending_void(state,player): continue
        pos=player['life']['spatial']; point=Vec2(pos['x'],pos['z'])
        if not after.supported(AABB.centered(point,physics['player_width'],physics['player_depth'])):
            excluded.add(pid)
            plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='void_death_candidate',created_at=tick,
                target_phase=60,payload={'player_id':pid,'life_index':player['life_index'],
                                         'position':{'x':point.x,'z':point.z}},caused_by={'category':'task','id':task.task_id}))
    for item in sorted((e for e in counted(state['entities'].values(),'tnt_entity_scans',since=3)
                        if e['kind']=='ground_item'),key=lambda e:(e['created_at'],e['entity_id'])):
        charge('tnt_ground_support_checks',since=3)
        pos=item['spatial']; body=AABB.centered(Vec2(pos['x'],pos['z']),ground['width'],ground['depth'])
        if not after.supported(body):
            plan.entities[item['entity_id']]=None
            plan.emit(kind='ground_item_voided',tick=tick,phase=45,
                      payload={'entity_id':item['entity_id'],'item':item['item_key'],'quantity':item['quantity']},
                      caused_by={'category':'task','id':task.task_id})
    plan.emit(kind='tnt_exploded',tick=tick,phase=45,
              payload={'entity_id':entity['entity_id'],'player_id':source['player_id'],
                       'cell':deepcopy(cell),'removed_blocks':sorted(plan.terrain),'void_players':sorted(excluded)},
              caused_by={'category':'task','id':task.task_id})
    return plan
