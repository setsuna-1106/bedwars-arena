"""L2 life/effect transaction builders for the shared phase scheduler.

These functions do not advance time or publish a world. Callers run them in
specified phases and atomically commit the resulting ChangeSet. In particular,
completed consumption is phase 45, regeneration phase 55, and damage phase 60.
"""
from copy import deepcopy

from .controls import _outcome
from .messages import ScheduledTask
from .transactions import ChangeSet


def _order(definitions, player_id):
    return next(i for i, row in enumerate(definitions.scenario._data_view()['players'])
                if row['player_id'] == player_id)


def _require_phase(state, tick, phase):
    if state['execution']['cursor'] != {'tick':tick, 'phase':phase}:
        raise ValueError(f'L2 handler requires phase {phase} at tick {tick}')


def _task(plan, *, kind, tick, due, phase, order, payload, cause=None):
    plan.add_tasks.append(ScheduledTask.create(
        task_id=plan.allocate(), kind=kind, created_at=tick, execute_at=due,
        phase=phase, source_order=order, payload=payload, caused_by=cause))


def _cause(task):
    return {'category':'task', 'id':task.task_id}


def _stale(plan, task, reason):
    plan.diagnostics.append({'tick':task.execute_at, 'phase':task.phase,
                             'task_id':task.task_id, 'reason':reason})
    return plan


def natural_regeneration(state, definitions, task):
    """Attempt one life-bound check and explicitly renew it even at full HP."""
    tick = task.execute_at
    _require_phase(state,tick,55)
    if task.kind != 'natural_regeneration' or set(task.payload) != {'player_id','life_index','schedule_id'}:
        raise ValueError('Invalid natural regeneration task')
    plan=ChangeSet.from_state(state); plan.consume_tasks.append(task.task_id)
    raw=task.payload; player=state['players'].get(raw['player_id'])
    if (task.task_id in state['execution']['cancelled'] or player is None or
            player['life']['kind'] != 'alive' or player['life_index'] != raw['life_index']):
        return _stale(plan,task,'stale_life')
    regeneration=player['life']['regeneration']
    if regeneration['schedule_id'] != raw['schedule_id'] or regeneration['next_trigger_at'] != tick:
        return _stale(plan,task,'stale_instance')
    updated=deepcopy(player); life=updated['life']; profile=definitions.profile._data_view()
    before=life['vitality']['health']
    life['vitality']['health']=min(profile['combat']['max_hp'],before+profile['life']['regeneration_amount'])
    due=tick+profile['life']['regeneration_interval_ticks']
    life['regeneration']['next_trigger_at']=due
    _task(plan,kind='natural_regeneration',tick=tick,due=due,phase=55,
          order=_order(definitions,raw['player_id']),payload=deepcopy(raw),cause=_cause(task))
    plan.players[raw['player_id']]=updated
    if life['vitality']['health'] > before:
        plan.emit(kind='natural_heal',tick=tick,phase=55,caused_by=_cause(task),
                  payload={'player_id':raw['player_id'],'life_index':raw['life_index'],
                           'amount':life['vitality']['health']-before})
    return plan


def reset_regeneration(plan, definitions, player, tick):
    """Replace the schedule after a strictly positive ordinary/absorption hit."""
    life=player['life']; pid=player['player_id']
    schedule_id=plan.allocate(); due=tick+definitions.profile._data_view()['life']['regeneration_interval_ticks']
    life['regeneration']={'schedule_id':schedule_id,'next_trigger_at':due}
    _task(plan,kind='natural_regeneration',tick=tick,due=due,phase=55,
          order=_order(definitions,pid),payload={'player_id':pid,'life_index':player['life_index'],
                                                 'schedule_id':schedule_id})


def expire_effect(state, definitions, task):
    """A stale expiry is consumed without clearing a replacement effect."""
    tick=task.execute_at
    _require_phase(state,tick,0)
    if task.kind != 'expire_l2_effect' or set(task.payload) != {'player_id','life_index','effect_id'}:
        raise ValueError('Invalid effect expiry task')
    plan=ChangeSet.from_state(state); plan.consume_tasks.append(task.task_id)
    raw=task.payload; player=state['players'].get(raw['player_id'])
    if (task.task_id in state['execution']['cancelled'] or player is None or
            player['life']['kind'] != 'alive' or player['life_index'] != raw['life_index']):
        return _stale(plan,task,'stale_life')
    effect=next((e for e in player['life']['effects'] if e['effect_id']==raw['effect_id']),None)
    if effect is None or effect['expires_at'] != tick:
        return _stale(plan,task,'stale_instance')
    updated=deepcopy(player); life=updated['life']
    life['effects']=[e for e in life['effects'] if e['effect_id'] != effect['effect_id']]
    if effect['effect_type']=='absorption':
        life['vitality']['absorption']=0
    plan.players[raw['player_id']]=updated
    plan.emit(kind='effect_expired',tick=tick,phase=0,caused_by=_cause(task),
              payload={'player_id':raw['player_id'],'life_index':raw['life_index'],
                       'effect_type':effect['effect_type']})
    return plan


def remove_effects(player, kind):
    """Remove all matching active instances; their old tasks later skip as stale."""
    effects=player['life']['effects']
    removed=[effect for effect in effects if effect['effect_type']==kind]
    player['life']['effects']=[effect for effect in effects if effect['effect_type']!=kind]
    return removed


def _add_effect(plan, definitions, player, tick, kind, duration, source):
    effect_id=plan.allocate(); due=tick+duration
    player['life']['effects'].append({'effect_id':effect_id,'effect_type':kind,'source':source,
                                     'level':1 if kind in ('speed','mining_fatigue') else None,
                                     'expires_at':due,'next_trigger_at':None})
    pid=player['player_id']
    _task(plan,kind='expire_l2_effect',tick=tick,due=due,phase=0,
          order=_order(definitions,pid),payload={'player_id':pid,'life_index':player['life_index'],
                                                'effect_id':effect_id})


def interrupt_interaction(state, player, tick, reason, outcomes):
    action=player['life']['interaction']
    if action is not None:
        work={'request_records':state['execution']['request_records'],'action_outcomes':outcomes}
        _outcome(work,player['player_id'],action,tick,reason)
        player['life']['interaction']=None


def complete_consumption(state, definitions, tick, player_id):
    """Complete an already-started use; lost eligibility interrupts without cost."""
    _require_phase(state,tick,45)
    player=state['players'][player_id]
    if player['life']['kind']!='alive': return None
    from .legality import _pending_void
    if _pending_void(state,player): return None
    action=player['life']['interaction']
    if action is None or action['kind']!='consume': return None
    item=action['params'].get('item')
    if item not in ('golden_apple','speed_potion','invisibility_potion'):
        raise ValueError('Invalid consume action')
    plan=ChangeSet.from_state(state); updated=deepcopy(player); life=updated['life']
    outcomes=deepcopy(state['execution']['action_outcomes'])
    if life['held_item']!=item or life['inventory'].get(item,0)<1:
        interrupt_interaction(state,updated,tick,'HELD_ITEM_CHANGED',outcomes)
        plan.players[player_id]=updated; plan.execution_updates['action_outcomes']=outcomes
        return plan
    profile=definitions.profile._data_view(); rules=profile['consumables']
    if tick < action['started_at']+rules['use_duration_ticks']: return None
    life['inventory'][item]-=1
    if life['inventory'][item]==0:
        del life['inventory'][item]; life['held_item']=None
    source={'kind':'consumable','source_id':player_id}
    if item=='golden_apple':
        life['vitality']['health']=min(profile['combat']['max_hp'],life['vitality']['health']+rules['golden_apple_heal'])
        life['vitality']['absorption']=rules['golden_apple_absorption']
        kind='absorption'; duration=rules['golden_apple_absorption_duration_ticks']
        remove_effects(updated,kind)
    elif item=='speed_potion':
        kind='speed'; duration=rules['speed_duration_ticks']
        life['effects']=[e for e in life['effects'] if not (e['effect_type']==kind and e['source']==source)]
    else:
        kind='invisibility'; duration=rules['invisibility_duration_ticks']
        life['effects']=[e for e in life['effects'] if not (e['effect_type']==kind and e['source']==source)]
    _add_effect(plan,definitions,updated,tick,kind,duration,source)
    work={'request_records':state['execution']['request_records'],'action_outcomes':outcomes}
    _outcome(work,player_id,action,tick,'COMPLETED',status='completed')
    life['interaction']=None
    plan.players[player_id]=updated; plan.execution_updates['action_outcomes']=outcomes
    plan.emit(kind='consumable_used',tick=tick,phase=45,
              payload={'player_id':player_id,'life_index':player['life_index'],'item':item})
    return plan


def effective_physics(profile, player):
    """Return detached movement parameters; speed never scales knockback."""
    physics=deepcopy(dict(profile['physics']))
    if player['life']['kind']=='alive' and any(e['effect_type']=='speed' for e in player['life']['effects']):
        physics['speed_blocks_per_tick'] *= profile['consumables']['speed_multiplier']
    return physics


def respawn(state, definitions, task):
    """Rebuild a new life from retained progress; a later bed loss is irrelevant."""
    tick=task.execute_at
    _require_phase(state,tick,10)
    if task.kind!='respawn' or set(task.payload)!={'player_id','life_index','respawn_at'}:
        raise ValueError('Invalid respawn task')
    plan=ChangeSet.from_state(state); plan.consume_tasks.append(task.task_id)
    raw=task.payload; player=state['players'].get(raw['player_id'])
    if (task.task_id in state['execution']['cancelled'] or player is None or
            player['life']['kind']!='respawning' or player['life_index']!=raw['life_index'] or
            player['life']['respawn_at']!=tick or raw['respawn_at']!=tick):
        return _stale(plan,task,'stale_life')
    profile=definitions.profile._data_view(); pid=player['player_id']; updated=deepcopy(player)
    updated['life_index']+=1; updated['cooldowns']={}
    team=next(t for t in definitions.map._data_view()['teams'] if t['team_id']==player['team_id'])
    inventory=dict(profile['inventory']['initial_items'])
    for tool in ('axe','pickaxe'):
        tier=updated['progression'][f'{tool}_tier']
        if tier is not None:
            tier=1; updated['progression'][f'{tool}_tier']=tier; inventory[f'{tool}_{tier}']=1
    updated['life']={'kind':'alive','born_at':tick,
        'spatial':{'x':team['spawn']['x'],'z':team['spawn']['z'],
                   'facing_x':team['facing']['x'],'facing_z':team['facing']['z'],
                   'velocity_x':0.0,'velocity_z':0.0,'knockback_x':0.0,'knockback_z':0.0},
        'vitality':{'health':profile['combat']['max_hp'],'absorption':0},
        'inventory':inventory,'held_item':profile['inventory']['initial_held_item'],
        'effects':[],'regeneration':None,'movement':None,'interaction':None,'last_attacker':None}
    _add_effect(plan,definitions,updated,tick,'spawn_protection',profile['life']['protection_duration_ticks'],
                {'kind':'system','source_id':'spawn'})
    reset_regeneration(plan,definitions,updated,tick)
    plan.players[pid]=updated
    plan.emit(kind='player_respawned',tick=tick,phase=10,caused_by=_cause(task),
              payload={'player_id':pid,'life_index':updated['life_index']})
    return plan
