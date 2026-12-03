"""L2 trap purchase and phase-80 trigger transactions."""
from copy import deepcopy

from .economy import _request_finish, _valid_player
from .geometry import Vec2, distance
from .l2_life import _add_effect, _require_phase, interrupt_interaction, remove_effects
from .transactions import ChangeSet

PUBLIC_TO_INTERNAL={'mining_fatigue':'miner_fatigue','reveal':'reveal'}
INTERNAL_TO_PUBLIC={value:key for key,value in PUBLIC_TO_INTERNAL.items()}


def buy_trap(state,definitions,tick,request):
    """Atomically pay the current queue price and append one trap."""
    _require_phase(state,tick,40)
    if request['kind']!='buy_trap' or request['tick']!=tick or request['phase']!=40:
        raise ValueError('Invalid L2 trap purchase request')
    plan=ChangeSet.from_state(state); player=_valid_player(state,request)
    if player is None:
        _request_finish(plan,state,request,tick,'WRONG_LIFE'); return plan
    pid=player['player_id']; team_id=player['team_id']; profile=definitions.profile._data_view()
    shop=next(team['shop'] for team in definitions.map._data_view()['teams'] if team['team_id']==team_id)
    pos=player['life']['spatial']
    if distance(Vec2(pos['x'],pos['z']),Vec2(shop['x'],shop['z']))>profile['shop']['range_blocks']:
        _request_finish(plan,state,request,tick,'OUT_OF_RANGE'); return plan
    team=state['teams'][team_id]; queue=team['trap_queue']; rules=profile['traps']
    if len(queue)>=rules['capacity']:
        _request_finish(plan,state,request,tick,'QUEUE_FULL'); return plan
    cost=rules['prices'][len(queue)]
    if cost>request['payload']['max_cost']:
        _request_finish(plan,state,request,tick,'PRICE_LIMIT'); return plan
    if player['life']['inventory'].get(rules['currency'],0)<cost:
        _request_finish(plan,state,request,tick,'INSUFFICIENT_RESOURCES'); return plan
    trap_type=request['payload']['trap_type']
    if trap_type not in PUBLIC_TO_INTERNAL: raise ValueError('Unsupported L2 trap')
    updated=deepcopy(player); bag=updated['life']['inventory']; bag[rules['currency']]-=cost
    if not bag[rules['currency']]:
        del bag[rules['currency']]
        if updated['life']['held_item']==rules['currency']:
            updated['life']['held_item']=None
            outcomes=deepcopy(state['execution']['action_outcomes'])
            interrupt_interaction(state,updated,tick,'HELD_ITEM_CHANGED',outcomes)
            plan.execution_updates['action_outcomes']=outcomes
    trap_id=plan.allocate(); updated_team=deepcopy(team)
    updated_team['trap_queue'].append({'trap_id':trap_id,'trap_type':PUBLIC_TO_INTERNAL[trap_type],
                                       'purchased_by':pid,'purchased_at':tick})
    plan.players[pid]=updated; plan.teams[team_id]=updated_team
    _request_finish(plan,state,request,tick,'OK')
    plan.emit(kind='trap_purchased',tick=tick,phase=40,
              payload={'player_id':pid,'team_id':team_id,'trap_id':trap_id,'trap_type':trap_type,'cost_diamond':cost})
    return plan


def trigger_trap(state,definitions,tick,team_id):
    """Consume one eligible queue head in roster order and publish one fact."""
    _require_phase(state,tick,80)
    team=state['teams'][team_id]; profile=definitions.profile._data_view(); rules=profile['traps']
    if (not team['trap_queue'] or tick<team['trap_ready_at'] or not any(
            p['team_id']==team_id and p['life']['kind']!='eliminated' for p in state['players'].values())):
        return None
    team_def=next(row for row in definitions.map._data_view()['teams'] if row['team_id']==team_id)
    island_id=team_def['direction']+'_base'
    bounds=next(island['bounds'] for island in definitions.map._data_view()['terrain']['islands'] if island['id']==island_id)
    intruder=None
    for row in definitions.scenario._data_view()['players']:
        player=state['players'][row['player_id']]
        if player['team_id']==team_id or player['life']['kind']!='alive': continue
        pos=player['life']['spatial']
        if bounds['min_x']<=pos['x']<bounds['max_x'] and bounds['min_z']<=pos['z']<bounds['max_z']:
            intruder=player; break
    if intruder is None: return None
    plan=ChangeSet.from_state(state); updated_team=deepcopy(team); trap=updated_team['trap_queue'].pop(0)
    updated_team['trap_ready_at']=tick+rules['cooldown_ticks']; plan.teams[team_id]=updated_team
    player=deepcopy(intruder); public_type=INTERNAL_TO_PUBLIC[trap['trap_type']]
    if public_type=='mining_fatigue':
        source={'kind':'trap','source_id':team_id}
        player['life']['effects']=[e for e in player['life']['effects']
            if not (e['effect_type']=='mining_fatigue' and e['source']==source)]
        _add_effect(plan,definitions,player,tick,'mining_fatigue',rules['fatigue_duration_ticks'],source)
    else:
        remove_effects(player,'invisibility')
    plan.players[player['player_id']]=player
    plan.emit(kind='trap_triggered',tick=tick,phase=80,
              payload={'team_id':team_id,'trap_id':trap['trap_id'],'trap_type':public_type,
                       'triggered_by':player['player_id'],'life_index':player['life_index']})
    return plan
