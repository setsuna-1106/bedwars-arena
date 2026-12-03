"""S3 subset of phase-20 control requests, using L2's sealed ledger.

Ordinary building, chest, shooting and TNT still require their respective
later/predecessor processors. This subset explicitly fails such requests rather
than treating accepted input as an applied action.
"""
from copy import deepcopy

from ._l2_data_native import copy_l2_json
from .controls import _outcome
from .geometry import Vec2
from .geometry_work import counted
from .l2_life import _require_phase, remove_effects
from .transactions import ChangeSet


def _stage_controls(state,due):
    """Fork only the mutable paths used by requests at this phase."""
    old=state['execution']
    players=state['players'].copy()
    records=old['request_records'].copy()
    outcomes=old['action_outcomes'].copy()
    for pid in {request['player_id'] for request in due}:
        player=players[pid]
        life=player['life']
        if type(player) is dict and type(life) is dict and (
                life['kind']!='alive' or type(life['spatial']) is dict):
            life=life.copy()
            if life['kind']=='alive':
                life['spatial']=life['spatial'].copy()
            players[pid]={**player,'life':life}
        else:
            players[pid]=copy_l2_json(player)
        records[pid]=records[pid].copy()
        if pid in outcomes:outcomes[pid]=outcomes[pid].copy()
    for request in due:
        pid,rid=request['player_id'],request['request_id']
        entry=records[pid][rid]
        records[pid][rid]={**entry,'result':entry['result'].copy()}
    return {**state,'players':players,
            'execution':{**old,'request_records':records,'action_outcomes':outcomes}}


def process_controls(state, definitions, tick, *, enabled=frozenset(), resolve_block=None,_borrow_state=False):
    _require_phase(state,tick,20)
    due=[r for r in counted(state['execution']['pending_requests'],'control_request_scans',since=3)
         if r['tick']==tick and r['phase']==20]
    if not due: return None
    work=_stage_controls(state,due) if _borrow_state else copy_l2_json(state)
    execution=work['execution']; plan=ChangeSet.from_state(state)
    items=definitions.profile._data_view()['inventory']['items']
    roster={row['player_id']:index for index,row in enumerate(definitions.scenario._data_view()['players'])}
    priority={'turn':0,'select_item':1,'movement':2,'interaction':3}
    due.sort(key=lambda r:(priority[r['group']],roster[r['player_id']],r['request_id']))
    for request in counted(due,'control_request_checks',since=3):
        pid=request['player_id']; rid=request['request_id']; kind=request['kind']; payload=request['payload']
        player=work['players'][pid]; result=execution['request_records'][pid][rid]['result']
        reason='OK'; action_id=None; action_target=deepcopy(payload)
        if player['life']['kind']!='alive' or player['life_index']!=request['life_index']:
            reason='WRONG_LIFE'
        else:
            life=player['life']
            if kind=='turn':
                facing=Vec2(payload['x'],payload['z']).normalized()
                if (life['spatial']['facing_x'],life['spatial']['facing_z'])==(facing.x,facing.z):
                    reason='NO_CHANGE'
                else:
                    life['spatial']['facing_x']=facing.x; life['spatial']['facing_z']=facing.z
            elif kind=='select_item':
                item=payload['item']
                if item is not None and item not in life['inventory']:
                    reason='ITEM_NOT_HELD'
                elif item==life['held_item']:
                    reason='NO_CHANGE'
                else:
                    _outcome(execution,pid,life['interaction'],tick,'HELD_ITEM_CHANGED')
                    life['interaction']=None; life['held_item']=item
            elif kind=='cancel':
                channel=payload['channel']; old=life[channel]
                if old is None: reason='NO_CHANGE'
                else:
                    _outcome(execution,pid,old,tick,'CANCELLED'); life[channel]=None
            elif kind=='move':
                direction=Vec2(payload['x'],payload['z']).normalized()
                params={'x':direction.x,'z':direction.z}; old=life['movement']
                if old is not None and old['kind']=='move' and old['params']==params:
                    reason='NO_CHANGE'
                else:
                    _outcome(execution,pid,old,tick,'REPLACED'); action_id=plan.allocate()
                    life['movement']={'action_id':action_id,'kind':'move','target':None,
                                      'params':params,'started_at':tick,'progress':0,'phase':'active'}
            elif (kind in ('attack','consume','break_bed') or
                  kind=='chest_transfer' and 'economy' in enabled or
                  kind in ('break_block','place_block') and 'building' in enabled or
                  kind=='shoot' and 'arrow' in enabled or kind=='place_tnt' and 'tnt' in enabled):
                held=life['held_item']
                if kind=='attack':
                    if held is not None and items[held]['melee_damage'] is None:
                        reason='ITEM_NOT_HELD'
                elif kind=='consume':
                    if held!=payload['item'] or life['inventory'].get(payload['item'],0)<1:
                        reason='ITEM_NOT_HELD'
                elif kind=='shoot':
                    if held!='bow' or life['inventory'].get('arrow',0)<1:
                        reason='ITEM_NOT_HELD'
                elif kind=='place_tnt':
                    from .l2_tnt import placement_error
                    reason=placement_error(work,definitions,pid,payload['x'],payload['z']) or 'OK'
                elif kind=='chest_transfer':
                    from .l2_economy import chest_error
                    reason=chest_error(work,definitions,pid,payload['team_id']) or 'OK'
                elif kind=='place_block':
                    from .l2_building import placement_error
                    reason=placement_error(work,definitions,pid,payload) or 'OK'
                elif kind=='break_block':
                    from .l2_building import break_error
                    action_target=resolve_block(work,pid,payload['reference']) if resolve_block else None
                    reason=('INVALID_TARGET' if action_target is None else
                            break_error(work,definitions,pid,action_target) or 'OK')
                else:
                    from .l2_bed import bed_error
                    reason=bed_error(work,definitions,pid,payload['team_id']) or 'OK'
                if reason=='OK':
                    old=life['interaction']
                    if old is not None and old['kind']==kind and old['params']==payload:
                        reason='NO_CHANGE'
                    else:
                        _outcome(execution,pid,old,tick,'REPLACED')
                        action_id=plan.allocate()
                        life['interaction']={'action_id':action_id,'kind':kind,'target':action_target,
                                             'params':deepcopy(payload),'started_at':tick,
                                             'progress':0,'phase':'active'}
                        if kind in ('attack','break_bed','shoot') and remove_effects(player,'spawn_protection'):
                            plan.emit(kind='protection_removed',tick=tick,phase=20,
                                      payload={'player_id':pid,'life_index':player['life_index']})
            else:
                reason='FEATURE_UNAVAILABLE'
        result.update(status='applied' if reason in ('OK','NO_CHANGE') else 'failed',
                      reason=reason,processed_tick=tick,action_id=action_id)
        plan.players[pid]=player
    consumed={(r['player_id'],r['request_id']) for r in due}
    execution['pending_requests']=[r for r in execution['pending_requests']
                                   if (r['player_id'],r['request_id']) not in consumed]
    for key in ('request_records','pending_requests','action_outcomes'):
        plan.execution_updates[key]=execution[key]
    return plan
