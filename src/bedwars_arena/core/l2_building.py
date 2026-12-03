"""L2 timed building and instance-bound material breaking.

The adopted work rates and geometry are platform experiments; see
BW-WORLD-01/04 and BW-COMBAT-02 for the separate historical references.
"""
from copy import deepcopy

from .controls import _outcome
from .geometry import AABB, Vec2, distance
from .geometry_work import counted
from .l2_items import capacity_for, create_ground, safe_ground
from .l2_life import _require_phase
from .l2_upgrades import mining_work_rate
from .legality import _aim, _pending_void
from .messages import Intent
from .terrain import Terrain
from .transactions import ChangeSet


def _geometry(state,definitions,player,x,z,*,ignore=None):
    terrain=Terrain.from_world(state,definitions.map._data_view()); profile=definitions.profile._data_view()
    spatial=player['life']['spatial']; origin=Vec2(spatial['x'],spatial['z']); target=Vec2(x+0.5,z+0.5)
    if distance(origin,target)>profile['building']['range_blocks']: return 'OUT_OF_RANGE'
    if not _aim(player,target,profile['building']['facing_half_angle_degrees']): return 'BAD_FACING'
    if not terrain.line_of_sight(origin,target,ignore=ignore): return 'OCCLUDED'
    return None


def placement_error(state,definitions,player_id,payload):
    player=state['players'][player_id]
    if player['life']['kind']!='alive' or _pending_void(state,player): return 'WRONG_LIFE'
    life=player['life']; item=life['held_item']
    if item not in ('wool','wood','end_stone') or life['inventory'].get(item,0)<1: return 'ITEM_NOT_HELD'
    x,z,layer=payload['x'],payload['z'],payload['layer']; bounds=definitions.map._data_view()['bounds']
    if not (bounds['min_x']<=x<bounds['max_x'] and bounds['min_z']<=z<bounds['max_z']): return 'OUT_OF_BOUNDS'
    terrain=Terrain.from_world(state,definitions.map._data_view())
    ignore=(x,z,'wall','') if (x,z) in terrain.walls else None
    error=_geometry(state,definitions,player,x,z,ignore=ignore)
    if error: return error
    box=AABB(x,x+1,z,z+1)
    if any(box.overlaps(AABB(r['bounds']['min_x'],r['bounds']['max_x'],r['bounds']['min_z'],r['bounds']['max_z']))
           for r in counted(definitions.map._data_view()['protected_regions'],'building_region_checks',since=3)): return 'PROTECTED_REGION'
    if any((bx,bz)==(x,z) for _,bx,bz in counted(terrain.beds,'building_bed_checks',since=3)): return 'OCCUPIED'
    if layer=='bridge':
        if terrain.ground_at(x,z): return 'OCCUPIED'
        if not any(terrain.ground_at(x+dx,z+dz) for dx,dz in ((1,0),(-1,0),(0,1),(0,-1))):
            return 'UNSUPPORTED_BLOCK'
    else:
        if (x,z) in terrain.walls or any(e['kind']=='tnt' and e['cell']=={'x':x,'z':z}
                for e in counted(state['entities'].values(),'building_entity_checks',since=3)): return 'OCCUPIED'
        if not terrain.ground_at(x,z): return 'UNSUPPORTED_BLOCK'
        physics=definitions.profile._data_view()['physics']
        for other in counted(state['players'].values(),'building_player_checks',since=3):
            if other['life']['kind']!='alive': continue
            p=other['life']['spatial']
            if box.overlaps(AABB.centered(Vec2(p['x'],p['z']),physics['player_width'],physics['player_depth'])):
                return 'OCCUPIED'
    return None


def break_error(state,definitions,player_id,target):
    player=state['players'][player_id]
    if player['life']['kind']!='alive' or _pending_void(state,player): return 'WRONG_LIFE'
    life=player['life']; held=life['held_item']; profile=definitions.profile._data_view()
    if held is not None and not profile['inventory']['items'][held]['break_allowed']: return 'ITEM_NOT_HELD'
    x,z,layer=target['x'],target['z'],target['layer']; y=-1 if layer=='bridge' else 0
    block=state['terrain'].get(f'{x},{y},{z}')
    if block is None or block['instance_id']!=target['instance_id'] or block['kind']!=target['material']:
        return 'INVALID_TARGET'
    if block['kind']=='original': return 'INVALID_TARGET'
    if y==-1 and f'{x},0,{z}' in state['terrain']: return 'WALL_ABOVE_BRIDGE'
    return _geometry(state,definitions,player,x,z,ignore=(x,z,'wall','') if y==0 else None)


def _finish(plan,state,player,tick,reason):
    updated=deepcopy(player); action=updated['life']['interaction']; updated['life']['interaction']=None
    outcomes=deepcopy(state['execution']['action_outcomes'])
    _outcome({'request_records':state['execution']['request_records'],'action_outcomes':outcomes},
             player['player_id'],action,tick,reason,status='completed' if reason=='COMPLETED' else 'interrupted')
    plan.players[player['player_id']]=updated; plan.execution_updates['action_outcomes']=outcomes
    return updated


def check_building(state,definitions,tick,player_id):
    """Recheck continuous conditions and add the current tick's work at 35."""
    _require_phase(state,tick,35); player=state['players'][player_id]
    if player['life']['kind']!='alive': return None
    action=player['life']['interaction']
    if action is None or action['kind'] not in ('place_block','break_block'): return None
    error=(placement_error(state,definitions,player_id,action['params']) if action['kind']=='place_block'
           else break_error(state,definitions,player_id,action['target']))
    if error:
        plan=ChangeSet.from_state(state); _finish(plan,state,player,tick,'TARGET_INVALIDATED'); return plan
    if action['kind']!='break_block' or tick==action['started_at']: return None
    plan=ChangeSet.from_state(state); updated=deepcopy(player)
    updated['life']['interaction']['progress']+=mining_work_rate(definitions,player,state['teams'][player['team_id']])
    plan.players[player_id]=updated
    return plan


def complete_placement(state,definitions,tick,player_id):
    _require_phase(state,tick,45); player=state['players'][player_id]
    if player['life']['kind']!='alive' or _pending_void(state,player): return None
    action=player['life']['interaction']
    if action is None or action['kind']!='place_block': return None
    if tick<action['started_at']+definitions.profile._data_view()['building']['placement_duration_ticks']: return None
    plan=ChangeSet.from_state(state)
    if placement_error(state,definitions,player_id,action['params']):
        _finish(plan,state,player,tick,'TARGET_INVALIDATED'); return plan
    updated=_finish(plan,state,player,tick,'COMPLETED'); life=updated['life']; item=life['held_item']
    life['inventory'][item]-=1
    if not life['inventory'][item]: del life['inventory'][item]; life['held_item']=None
    x,z,layer=action['params']['x'],action['params']['z'],action['params']['layer']
    instance=plan.allocate(); y=-1 if layer=='bridge' else 0
    plan.terrain[f'{x},{y},{z}']={'instance_id':instance,'kind':item}
    plan.emit(kind='block_placed',tick=tick,phase=45,
              payload={'player_id':player_id,'x':x,'z':z,'layer':layer,'instance_id':instance,'item':item,'quantity':1})
    return plan


def _support_after_removal(plan,state,definitions,tick):
    changed={**state,'terrain':state['terrain'].copy()}
    for key,block in counted(plan.terrain.items(),'building_removal_checks',since=3):
        if block is None: changed['terrain'].pop(key,None)
        else: changed['terrain'][key]=deepcopy(block)
    terrain=Terrain.from_world(changed,definitions.map._data_view()); profile=definitions.profile._data_view()
    physics=profile['physics']; ground=profile['ground_items']
    for row in counted(definitions.scenario._data_view()['players'],'building_support_player_checks',since=3):
        player=state['players'][row['player_id']]
        if player['life']['kind']!='alive' or _pending_void(state,player): continue
        pos=player['life']['spatial']; point=Vec2(pos['x'],pos['z'])
        if not terrain.supported(AABB.centered(point,physics['player_width'],physics['player_depth'])):
            plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='void_death_candidate',
                created_at=tick,target_phase=60,payload={'player_id':player['player_id'],
                'life_index':player['life_index'],'position':{'x':point.x,'z':point.z}}))
    for entity in counted(state['entities'].values(),'building_support_entity_checks',since=3):
        if entity['kind']!='ground_item': continue
        pos=entity['spatial']; body=AABB.centered(Vec2(pos['x'],pos['z']),ground['width'],ground['depth'])
        if not terrain.supported(body):
            plan.entities[entity['entity_id']]=None
            plan.emit(kind='ground_item_voided',tick=tick,phase=50,
                      payload={'entity_id':entity['entity_id'],'item':entity['item_key'],'quantity':entity['quantity']})
    return changed


def complete_break(state,definitions,tick,player_id):
    _require_phase(state,tick,50); player=state['players'][player_id]
    if player['life']['kind']!='alive' or _pending_void(state,player): return None
    action=player['life']['interaction']
    if action is None or action['kind']!='break_block': return None
    rules=definitions.profile._data_view()['building']; target=action['target']; material=target['material']
    held=player['life']['held_item']; durations=rules['break_base_ticks'][material]
    base=durations.get(held,durations['other'])
    if action['progress']<base*rules['work_units_per_tick']: return None
    plan=ChangeSet.from_state(state)
    if break_error(state,definitions,player_id,target):
        _finish(plan,state,player,tick,'TARGET_INVALIDATED'); return plan
    updated=_finish(plan,state,player,tick,'COMPLETED')
    x,z=target['x'],target['z']; y=-1 if target['layer']=='bridge' else 0
    plan.terrain[f'{x},{y},{z}']=None
    changed=_support_after_removal(plan,state,definitions,tick)
    recovery={'received':0,'dropped':0,'destroyed':0}; ids=[]
    if held in durations and held!='other':
        amount=rules['recovery_quantity']; bag=updated['life']['inventory']; profile=definitions.profile._data_view()
        received=min(amount,capacity_for(bag,material,profile)); recovery['received']=received
        if received: bag[material]=bag.get(material,0)+received
        overflow=amount-received; pos=updated['life']['spatial']
        if overflow:
            if safe_ground(changed,definitions,pos['x'],pos['z']):
                ids=create_ground(plan,changed,definitions,tick=tick,item=material,quantity=overflow,
                    x=pos['x'],z=pos['z'],delay=profile['ground_items']['recovery_pickup_delay_ticks'],
                    source={'kind':'recovery','source_id':player_id})
                recovery['dropped']=overflow
            else: recovery['destroyed']=overflow
    plan.emit(kind='block_broken',tick=tick,phase=50,
              payload={'player_id':player_id,'instance_id':target['instance_id'],'x':x,'z':z,
                       'layer':target['layer'],'material':material,'recovery':recovery,'entity_ids':ids,
                       'batch_id':plan.entities[ids[0]]['source']['batch_id'] if ids else None})
    return plan
