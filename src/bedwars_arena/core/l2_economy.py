"""L2 shop, resource drops and team-chest transactions.

Prices and quantities are platform experiment parameters, not claims about the
current Hypixel shop (BW-SHOP-01, BW-ECON-02/04/05).
"""
from copy import deepcopy

from .controls import _outcome
from .economy import _request_finish, _valid_player
from .geometry import Vec2, distance
from .l2_items import capacity_for, create_ground, safe_ground
from .l2_life import _require_phase, interrupt_interaction
from .legality import _pending_void
from .terrain import Terrain
from .transactions import ChangeSet


def _clear_lost_held(state, plan, player, tick):
    life=player['life']; held=life['held_item']
    if held is None or held in life['inventory']:
        return
    life['held_item']=None
    if life['interaction'] is None or life['interaction']['kind']=='chest_transfer':
        return
    outcomes=deepcopy(state['execution']['action_outcomes'])
    interrupt_interaction(state,player,tick,'HELD_ITEM_CHANGED',outcomes)
    plan.execution_updates['action_outcomes']=outcomes


def _slots(inventory, profile):
    catalog=profile['inventory']['items']
    return sum((count+catalog[item]['stack_limit']-1)//catalog[item]['stack_limit']
               for item,count in inventory.items())


def buy_item(state, definitions, tick, request):
    """Debit and deliver one catalog quote, or leave the player unchanged."""
    _require_phase(state,tick,40)
    if request['kind']!='buy' or request['tick']!=tick or request['phase']!=40:
        raise ValueError('Invalid L2 item purchase request')
    plan=ChangeSet.from_state(state); player=_valid_player(state,request)
    if player is None:
        _request_finish(plan,state,request,tick,'WRONG_LIFE'); return plan
    profile=definitions.profile._data_view(); shop=next(t['shop'] for t in definitions.map._data_view()['teams']
                                               if t['team_id']==player['team_id'])
    pos=player['life']['spatial']
    if distance(Vec2(pos['x'],pos['z']),Vec2(shop['x'],shop['z']))>profile['shop']['range_blocks']:
        _request_finish(plan,state,request,tick,'OUT_OF_RANGE'); return plan
    product=request['payload']['product']; quote=profile['shop']['products'][product]
    inventory=player['life']['inventory']; progress=player['progression']; kind=quote['kind']
    if kind=='sword':
        swords=('wooden_sword','iron_sword','diamond_sword')
        owned=next(item for item in swords if inventory.get(item,0))
        if swords.index(product)<=swords.index(owned):
            _request_finish(plan,state,request,tick,'ALREADY_OWNED'); return plan
    elif kind in ('axe','pickaxe','armor'):
        current=progress[f'{kind}_tier'] or 0; target=int(product[-1])
        if target!=current+1:
            _request_finish(plan,state,request,tick,'TARGET_LEVEL_CHANGED'); return plan
    elif product=='bow' and inventory.get('bow',0):
        _request_finish(plan,state,request,tick,'ALREADY_OWNED'); return plan
    currency,price=quote['currency'],quote['price']
    if inventory.get(currency,0)<price:
        _request_finish(plan,state,request,tick,'INSUFFICIENT_RESOURCES'); return plan
    updated=deepcopy(player); bag=updated['life']['inventory']; bag[currency]-=price
    if bag[currency]==0: del bag[currency]
    if kind=='sword':
        del bag[owned]
    elif kind in ('axe','pickaxe'):
        old=progress[f'{kind}_tier']
        if old is not None: del bag[f'{kind}_{old}']
        updated['progression'][f'{kind}_tier']=target
    elif kind=='armor':
        updated['progression']['armor_tier']=target
    if kind!='armor':
        result=quote['result']; bag[result]=bag.get(result,0)+quote['quantity']
    if _slots(bag,profile)>profile['inventory']['stack_capacity']:
        _request_finish(plan,state,request,tick,'INVENTORY_FULL'); return plan
    _clear_lost_held(state,plan,updated,tick)
    plan.players[player['player_id']]=updated
    _request_finish(plan,state,request,tick,'OK')
    plan.emit(kind='item_purchased',tick=tick,phase=40,
              payload={'player_id':player['player_id'],'product':product,'currency':currency,
                       'cost':price,'quantity':quote['quantity']})
    return plan


def drop_resource(state, definitions, tick, request):
    _require_phase(state,tick,45)
    if request['kind']!='drop_resource' or request['tick']!=tick or request['phase']!=45:
        raise ValueError('Invalid L2 resource drop request')
    plan=ChangeSet.from_state(state); player=_valid_player(state,request)
    if player is None:
        _request_finish(plan,state,request,tick,'WRONG_LIFE'); return plan
    item=request['payload']['resource']; quantity=request['payload']['quantity']; life=player['life']
    if life['inventory'].get(item,0)<quantity:
        _request_finish(plan,state,request,tick,'INSUFFICIENT_RESOURCES'); return plan
    pos=life['spatial']
    if not safe_ground(state,definitions,pos['x'],pos['z']):
        _request_finish(plan,state,request,tick,'INVALID_TARGET'); return plan
    updated=deepcopy(player); bag=updated['life']['inventory']; bag[item]-=quantity
    if bag[item]==0: del bag[item]
    _clear_lost_held(state,plan,updated,tick); plan.players[player['player_id']]=updated
    ids=create_ground(plan,state,definitions,tick=tick,item=item,quantity=quantity,x=pos['x'],z=pos['z'],
                      delay=definitions.profile._data_view()['ground_items']['drop_pickup_delay_ticks'],
                      source={'kind':'player_drop','source_id':player['player_id']})
    _request_finish(plan,state,request,tick,'OK')
    plan.emit(kind='resource_dropped',tick=tick,phase=45,
              payload={'player_id':player['player_id'],'item':item,'quantity':quantity,'entity_ids':ids,
                       'batch_id':plan.entities[ids[0]]['source']['batch_id']})
    return plan


def chest_error(state, definitions, player_id, owner):
    """Recheck team permission, distance and sight without exposing inventory."""
    player=state['players'][player_id]
    if player['life']['kind']!='alive' or _pending_void(state,player): return 'WRONG_LIFE'
    if owner not in state['containers']: return 'INVALID_TARGET'
    owner_active=any(p['team_id']==owner and p['life']['kind']!='eliminated'
                     for p in state['players'].values())
    if owner!=player['team_id'] and owner_active: return 'INVALID_TARGET'
    target=next(t['chest'] for t in definitions.map._data_view()['teams'] if t['team_id']==owner)
    spatial=player['life']['spatial']; point=Vec2(spatial['x'],spatial['z']); end=Vec2(target['x'],target['z'])
    if distance(point,end)>definitions.profile._data_view()['container']['range_blocks']: return 'OUT_OF_RANGE'
    if not Terrain.from_world(state,definitions.map._data_view()).line_of_sight(point,end): return 'OCCLUDED'
    return None


def complete_chest_transfer(state, definitions, tick, player_id):
    """Transfer once in roster order, with partial transfers and no reservation."""
    _require_phase(state,tick,45); player=state['players'][player_id]
    if player['life']['kind']!='alive' or _pending_void(state,player): return None
    action=player['life']['interaction']
    if action is None or action['kind']!='chest_transfer': return None
    payload=action['params']; owner=payload['team_id']; error=chest_error(state,definitions,player_id,owner)
    plan=ChangeSet.from_state(state); updated=deepcopy(player); updated['life']['interaction']=None
    outcomes=deepcopy(state['execution']['action_outcomes'])
    outcome={'request_records':state['execution']['request_records'],'action_outcomes':outcomes}
    if error:
        _outcome(outcome,player_id,action,tick,'TARGET_INVALIDATED')
    else:
        box=deepcopy(state['containers'][owner]); bag=updated['life']['inventory']; contents=box['inventory']
        source,dest=(bag,contents) if payload['direction']=='deposit' else (contents,bag)
        item=payload['item']; profile=definitions.profile._data_view()
        capacity=profile['container']['team_chest_capacity'] if payload['direction']=='deposit' else profile['inventory']['stack_capacity']
        amount=min(payload['quantity'],source.get(item,0),capacity_for(dest,item,profile,capacity=capacity))
        if amount:
            source[item]-=amount
            if not source[item]: del source[item]
            dest[item]=dest.get(item,0)+amount
            if updated['life']['held_item'] not in bag: updated['life']['held_item']=None
            plan.containers[owner]=box
            plan.emit(kind='chest_transfer',tick=tick,phase=45,
                      payload={'player_id':player_id,'team_id':owner,'direction':payload['direction'],
                               'item':item,'quantity':amount})
        _outcome(outcome,player_id,action,tick,'COMPLETED' if amount else 'NO_CHANGE',status='completed')
    plan.players[player_id]=updated; plan.execution_updates['action_outcomes']=outcomes
    return plan
