"""L2 team upgrade purchases and effects, using the shared transaction model."""
from copy import deepcopy

from .economy import _request_finish, _valid_player
from .geometry import Vec2, distance
from .l2_life import _require_phase
from .messages import ScheduledTask
from .transactions import ChangeSet

PRICE_KEYS={'sharpened_swords':'attack_cost','reinforced_armor':'armor_cost',
            'maniac_miner':'mining_cost','forge':'forge_cost'}


def generator_period(definitions, generator, team):
    """Base streams use their team's Forge level; other streams are unchanged."""
    profile=definitions.profile._data_view(); kind=generator['kind']
    if kind in ('base_iron','base_gold'):
        level=team['upgrades'].get('forge',0)
        key='forge_iron_periods' if kind=='base_iron' else 'forge_gold_periods'
        return profile['upgrades'][key][level]
    return profile['generators'][kind]['period_ticks']


def mining_work_rate(definitions, player, team):
    """Work rate read in phase 35; beds use their separate fixed-tick rule."""
    level=team['upgrades'].get('maniac_miner',0)
    fatigued=player['life']['kind']=='alive' and any(
        e['effect_type']=='mining_fatigue' for e in player['life']['effects'])
    key='fatigue_work_rates' if fatigued else 'mining_upgrade_work_rates'
    return definitions.profile._data_view()['building'][key][level]


def buy_upgrade(state, definitions, tick, request):
    """Recheck an explicit target tier; debit, upgrade, replan and fact are atomic."""
    _require_phase(state,tick,40)
    if request['kind']!='buy_upgrade' or request['tick']!=tick or request['phase']!=40:
        raise ValueError('Invalid L2 upgrade request')
    plan=ChangeSet.from_state(state); player=_valid_player(state,request)
    if player is None:
        _request_finish(plan,state,request,tick,'WRONG_LIFE'); return plan
    profile=definitions.profile._data_view(); player_id=player['player_id']; team_id=player['team_id']
    shop=next(t['shop'] for t in definitions.map._data_view()['teams'] if t['team_id']==team_id)
    spatial=player['life']['spatial']
    if distance(Vec2(spatial['x'],spatial['z']),Vec2(shop['x'],shop['z']))>profile['shop']['range_blocks']:
        _request_finish(plan,state,request,tick,'OUT_OF_RANGE'); return plan
    upgrade=request['payload']['upgrade']; target=request['payload']['target_level']
    costs=profile['upgrades'][PRICE_KEYS[upgrade]]; team=state['teams'][team_id]
    current=team['upgrades'].get(upgrade,0)
    if target!=current+1 or target>len(costs):
        _request_finish(plan,state,request,tick,'TARGET_LEVEL_CHANGED'); return plan
    cost=costs[target-1]; inventory=player['life']['inventory']
    if inventory.get('diamond',0)<cost:
        _request_finish(plan,state,request,tick,'INSUFFICIENT_RESOURCES'); return plan
    updated=deepcopy(player); bag=updated['life']['inventory']; bag['diamond']-=cost
    if not bag['diamond']:
        del bag['diamond']
        if updated['life']['held_item']=='diamond':
            # The payer no longer owns the held item. A dependent action cannot
            # keep running after the purchase removes its held stack.
            updated['life']['held_item']=None
            from .l2_life import interrupt_interaction
            outcomes=deepcopy(state['execution']['action_outcomes'])
            interrupt_interaction(state,updated,tick,'HELD_ITEM_CHANGED',outcomes)
            plan.execution_updates['action_outcomes']=outcomes
    new_team=deepcopy(team); new_team['upgrades'][upgrade]=target
    plan.players[player_id]=updated; plan.teams[team_id]=new_team
    if upgrade=='forge':
        for order,gdef in enumerate(definitions.map._data_view()['generators']):
            if gdef['team_id']!=team_id or gdef['kind'] not in ('base_iron','base_gold'): continue
            generator=deepcopy(state['generators'][gdef['generator_id']])
            generator['schedule_id']=plan.allocate()
            plan.generators[gdef['generator_id']]=generator
            plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='generator_spawn',
                created_at=tick,execute_at=generator['next_spawn_at'],phase=25,source_order=order,
                payload={'generator_id':gdef['generator_id'],'schedule_id':generator['schedule_id']}))
    _request_finish(plan,state,request,tick,'OK')
    plan.emit(kind='upgrade_purchased',tick=tick,phase=40,
              payload={'player_id':player_id,'team_id':team_id,'upgrade':upgrade,
                       'target_level':target,'cost_diamond':cost})
    return plan
