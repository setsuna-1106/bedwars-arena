"""The L2 generator timing needed to exercise Forge in controlled scenarios.

Pickup, dropped-item merging and the rest of S2 are deliberately separate.
"""
from copy import deepcopy

from .geometry_work import counted
from .l2_items import create_ground
from .l2_life import _require_phase
from .l2_upgrades import generator_period
from .messages import ScheduledTask
from .transactions import ChangeSet


def generator_attempt(state, definitions, task):
    tick=task.execute_at; _require_phase(state,tick,25)
    if task.kind!='generator_spawn' or set(task.payload)!={'generator_id','schedule_id'}:
        raise ValueError('Invalid L2 generator task')
    plan=ChangeSet.from_state(state); plan.consume_tasks.append(task.task_id)
    raw=task.payload; gen=state['generators'].get(raw['generator_id'])
    if (task.task_id in state['execution']['cancelled'] or gen is None or
            gen['schedule_id']!=raw['schedule_id'] or gen['next_spawn_at']!=tick):
        plan.diagnostics.append({'tick':tick,'phase':25,'task_id':task.task_id,'reason':'stale_instance'})
        return plan
    gdef=next(g for g in counted(definitions.map._data_view()['generators'],'generator_definition_scans',since=3)
              if g['generator_id']==gen['generator_id'])
    profile=definitions.profile._data_view(); rules=profile['generators'][gdef['kind']]
    item=rules['resource']; pos=gdef['position']; half=profile['generators']['accumulation_half_width']
    count=sum(e['quantity'] for e in counted(state['entities'].values(),'generator_entity_scans',since=3)
              if e['kind']=='ground_item' and
              e['item_key']==item and pos['x']-half<=e['spatial']['x']<pos['x']+half and
              pos['z']-half<=e['spatial']['z']<pos['z']+half and
              profile['generators']['accumulation_min_y']<=e['spatial']['y']<profile['generators']['accumulation_max_y'])
    amount=min(rules['quantity'],max(0,rules['capacity']-count))
    team=state['teams'][gdef['team_id']] if gdef['team_id'] is not None else None
    period=generator_period(definitions,gdef,team)
    updated=deepcopy(gen); updated['next_spawn_at']=tick+period
    plan.generators[gen['generator_id']]=updated
    plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='generator_spawn',
        created_at=tick,execute_at=updated['next_spawn_at'],phase=25,source_order=task.source_order,
        payload={'generator_id':gen['generator_id'],'schedule_id':gen['schedule_id']},
        caused_by={'category':'task','id':task.task_id}))
    if amount:
        ids=create_ground(plan,state,definitions,tick=tick,item=item,quantity=amount,x=pos['x'],z=pos['z'],
                          delay=profile['ground_items']['generator_pickup_delay_ticks'],
                          source={'kind':'generator','source_id':gen['generator_id']})
        plan.emit(kind='resource_generated',tick=tick,phase=25,
                  payload={'generator_id':gen['generator_id'],'item':item,'quantity':amount,'entity_ids':ids,
                           'batch_id':plan.entities[ids[0]]['source']['batch_id']},
                  caused_by={'category':'task','id':task.task_id})
    return plan


def expire_ground(state, task):
    tick=task.execute_at; _require_phase(state,tick,0)
    if task.kind!='expire_ground_item' or set(task.payload)!={'entity_id'}:
        raise ValueError('Invalid ground item expiry task')
    plan=ChangeSet.from_state(state); plan.consume_tasks.append(task.task_id)
    entity=state['entities'].get(task.payload['entity_id'])
    if (task.task_id in state['execution']['cancelled'] or entity is None or
            entity['kind']!='ground_item' or entity['expires_at']!=tick):
        plan.diagnostics.append({'tick':tick,'phase':0,'task_id':task.task_id,'reason':'stale_instance'})
        return plan
    plan.entities[entity['entity_id']]=None
    plan.emit(kind='ground_item_expired',tick=tick,phase=0,
              payload={'entity_id':entity['entity_id'],'item':entity['item_key'],'quantity':entity['quantity']},
              caused_by={'category':'task','id':task.task_id})
    return plan
