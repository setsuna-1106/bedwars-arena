"""Internal transaction plans: all state, queue, ID and fact changes commit together."""
from bisect import insort
from copy import deepcopy
from dataclasses import dataclass, field

from ._l2_data_native import copy_l2_changed_json, copy_l2_json
from .geometry_work import charge, charge_visits, counted
from .messages import FactEvent, Intent, ScheduledTask
from .scheduler import _json
from .time import integer


@dataclass
class ChangeSet:
    """Produced from an isolated state copy. No effect until the engine validates it."""
    base_next_id: int
    next_id: int
    base_revision: int
    players: dict = field(default_factory=dict)
    teams: dict = field(default_factory=dict)
    terrain: dict = field(default_factory=dict)
    generators: dict = field(default_factory=dict)
    containers: dict = field(default_factory=dict)
    entities: dict = field(default_factory=dict)
    add_tasks: list = field(default_factory=list)
    consume_tasks: list = field(default_factory=list)
    cancel_tasks: list = field(default_factory=list)
    add_intents: list = field(default_factory=list)
    consume_intents: list = field(default_factory=list)
    pending_deaths: list = field(default_factory=list)
    facts: list = field(default_factory=list)
    diagnostics: list = field(default_factory=list)
    execution_updates: dict = field(default_factory=dict)
    result: dict | None = None

    @classmethod
    def from_state(cls, state: dict):
        next_id = state['execution']['next_id']
        return cls(next_id, next_id, state['execution']['revision'])

    def allocate(self) -> str:
        integer(self.next_id, 'next_id', 1)
        value = f'i{self.next_id:016x}'
        self.next_id += 1
        return value

    def emit(self, *, kind: str, tick: int, phase: int, payload: dict,
             caused_by: dict | None = None) -> FactEvent:
        # All facts in one plan share the same commit ID.
        if not self.facts:
            commit_id = self.allocate()
        else:
            commit_id = self.facts[0].commit_id
        fact = FactEvent.create(fact_id=self.allocate(), commit_id=commit_id, kind=kind,
                                happened_at=tick, phase=phase, payload=payload, caused_by=caused_by)
        self.facts.append(fact)
        return fact


def _task_order(item):
    return item['execute_at'],item['phase'],item['source_order'],item['id']


def schedule(state: dict, task: ScheduledTask, budget: dict, *, _validated_queue=False, _encoded=None) -> bool:
    """Idempotent same-content retry; check closed phase even when the queue is empty."""
    if not isinstance(task, ScheduledTask):
        raise ValueError('Expected ScheduledTask')
    execution = state['execution']
    raw=task.to_dict()
    encoded = _json(raw) if _encoded is None else _encoded
    previous = execution['seen_messages'].get(task.task_id)
    if previous is not None:
        if previous != encoded:
            raise ValueError('Message ID reused with different content')
        return False
    cursor = execution['cursor']
    if (task.execute_at, task.phase) <= (cursor['tick'], cursor['phase']):
        raise ValueError('Cannot schedule into a started or completed phase')
    if len(execution['pending_tasks']) >= budget['active_scheduled_tasks']:
        raise ValueError('Scheduled task budget exceeded')
    if len(execution['seen_messages']) >= budget['seen_messages_and_requests']:
        raise ValueError('Message ledger budget exceeded')
    execution['seen_messages'][task.task_id] = encoded
    if _validated_queue:
        insort(execution['pending_tasks'],raw,key=_task_order)
    else:
        execution['pending_tasks'].append(raw)
        execution['pending_tasks'].sort(key=lambda item: ScheduledTask.from_dict(item).key)
    return True


def _fork_internal_candidate(state, plan):
    """Copy paths a transaction may write; other paths remain engine-owned.

    This is only for the L2 engine's private, immutable-between-commits state.
    Public callers continue to receive a fully detached candidate.
    """
    candidate = state.copy()
    for field_name in ('players','teams','terrain','generators','containers','entities'):
        if getattr(plan, field_name):
            candidate[field_name] = state[field_name].copy()
    execution = state['execution'].copy()
    candidate['execution'] = execution
    # schedule(), cancellations, and the final extensions mutate these
    # containers. Pending tasks and intents are rebuilt below before use.
    if plan.add_tasks or plan.add_intents or plan.facts:
        execution['seen_messages'] = execution['seen_messages'].copy()
    for key,changes in (('cancelled',plan.cancel_tasks),('pending_deaths',plan.pending_deaths),
                        ('diagnostics',plan.diagnostics)):
        if changes:execution[key]=list(execution[key])
    return candidate


def _detach_request_records(old,value):
    """Detach changed records, retaining rows already owned by the engine."""
    if type(value) is not dict or any(type(records) is not dict for records in value.values()):
        return copy_l2_json(value)
    detached={}
    for player,records in value.items():
        prior=old.get(player,{})
        detached[player]=(records if records is prior else
                          {key:(entry if entry is prior.get(key) else copy_l2_json(entry))
                           for key,entry in records.items()})
    return detached


def _transaction_tasks(execution, plan, cache, proven_order):
    tasks = execution['pending_tasks']
    if proven_order and not plan.consume_tasks:
        charge_visits('transaction_task_scans',len(tasks),since=3)
        charge('transaction_task_sort_items',len(tasks),since=3)
        if plan.add_tasks:
            execution['pending_tasks'] = tasks.copy()
        return

    if proven_order and tasks and plan.consume_tasks == [tasks[0]['id']]:
        charge_visits('transaction_task_scans',len(tasks),since=3)
        item = cache.tasks[0][1]
        cursor = execution['cursor']
        if (item.execute_at, item.phase) != (cursor['tick'], cursor['phase']):
            raise ValueError('Cannot consume task outside its phase')
        charge('transaction_task_sort_items',len(tasks)-1,since=3)
        execution['pending_tasks'] = tasks[1:]
        return

    pending = {item['id']: item for item in counted(tasks,'transaction_task_scans',since=3)}
    if len(set(plan.consume_tasks)) != len(plan.consume_tasks):
        raise ValueError('Duplicate task consumption')
    for task_id in plan.consume_tasks:
        if task_id not in pending:
            raise ValueError('Cannot consume absent task')
        item = ScheduledTask.from_dict(pending.pop(task_id))
        cursor = execution['cursor']
        if (item.execute_at, item.phase) != (cursor['tick'], cursor['phase']):
            raise ValueError('Cannot consume task outside its phase')
    charge('transaction_task_sort_items',len(pending),since=3)
    execution['pending_tasks'] = (list(pending.values()) if proven_order else
                                  sorted(pending.values(),key=lambda item:ScheduledTask.from_dict(item).key))


def _instance_id_paths(field, row):
    if type(row) is not dict:
        raise TypeError
    if field == 'terrain':
        return (row['instance_id'],)
    if field == 'generators':
        return (row['schedule_id'],)
    if field == 'teams':
        traps = row['trap_queue']
        if type(traps) is not list or any(type(trap) is not dict for trap in traps):
            raise TypeError
        return tuple(trap['trap_id'] for trap in traps)
    life = row['life']
    if type(life) is not dict or type(life['kind']) is not str:
        raise TypeError
    if life['kind'] != 'alive':
        return ()
    effects = life['effects']
    if type(effects) is not list or any(type(effect) is not dict for effect in effects):
        raise TypeError
    ids = [effect['effect_id'] for effect in effects]
    for key in ('movement','interaction','regeneration'):
        if key == 'regeneration' and key not in life:
            continue
        part = life[key]
        if part is not None or key == 'regeneration':
            if type(part) is not dict:
                raise TypeError
            ids.append(part['schedule_id' if key == 'regeneration' else 'action_id'])
    return ids


def _changed_instance_ids(state, candidate, plan, cache, allocated):
    """Prove new instance IDs by inspecting only the changed rows."""
    previous = None if cache is None else cache.json_state
    if (type(plan) is not ChangeSet or previous is None
            or plan.base_next_id < previous['execution']['next_id']
            or any(state[field] is not previous[field]
                   for field in ('terrain','generators','entities','teams','players'))):
        return None
    introduced = set()
    try:
        for field in ('terrain','generators','teams','players'):
            for key in getattr(plan,field):
                if type(key) is not str:
                    return None
                row = candidate[field].get(key)
                if row is None:
                    continue
                before = state[field].get(key)
                if before is not None and field == 'players' and type(row) is dict:
                    life, old = row['life'], before['life']
                    if (type(life) is dict and life['kind'] is old['kind']
                            and (life['kind'] != 'alive' or (
                                life['effects'] is old['effects'] and life['movement'] is old['movement']
                                and life['interaction'] is old['interaction']
                                and life.get('regeneration') is old.get('regeneration')))):
                        continue
                ids = _instance_id_paths(field,row)
                if any(type(value) is not str for value in ids):
                    return None
                if before is not None:
                    introduced.update(set(ids).difference(_instance_id_paths(field,before)))
                else:
                    introduced.update(ids)
        for key in plan.entities:
            if type(key) is not str:
                return None
            if key not in state['entities'] and key in candidate['entities']:
                introduced.add(key)
    except (TypeError,KeyError):
        # Re-run the ordinary scan at its original charge point.
        return None
    # A reference may have moved from another row. The full set difference
    # distinguishes that case from an unallocated insertion.
    return introduced if introduced <= allocated else None


def apply_plan(state: dict, plan: ChangeSet, *, budget: dict, validate,
               _share_unmodified: bool = False, _validation_cache=None) -> tuple[dict, tuple[FactEvent, ...]]:
    """Build a candidate, validate it completely, then return it with committed facts.

    `state` is never modified, including when validation raises. The caller owns
    publishing the returned candidate and must never expose intermediate ticks.
    The private sharing mode requires engine-owned state that is never mutated
    in place after publication; it must not be exposed as a detached result.
    Its validation cache can lend results for identical, untouched containers.
    """
    if (not isinstance(plan, ChangeSet) or state['execution']['next_id'] != plan.base_next_id
            or state['execution']['revision'] != plan.base_revision):
        raise ValueError('Stale or invalid transaction plan')
    integer(plan.next_id, 'next_id', 1)
    if plan.next_id < plan.base_next_id:
        raise ValueError('ID counter cannot go backwards')
    if plan.next_id - plan.base_next_id > budget['work_items_per_tick']:
        raise ValueError('Transaction ID allocation budget exceeded')
    cache = _validation_cache if _share_unmodified else None
    previous = None if cache is None else cache.json_state
    journal = None
    if 'transaction_limits' in budget:
        from .l2_capacity import enforce_transaction_limits
        request_history = None
        if (previous is not None and type(plan.execution_updates) is dict
                and 'request_records' in plan.execution_updates
                and state['execution']['request_records'] is previous['execution']['request_records']):
            request_history = previous['execution']['request_records'],cache.history_sizes
        journal = enforce_transaction_limits(plan,budget['transaction_limits'],
                                             _prepare=_share_unmodified and type(plan) is ChangeSet,
                                             _request_history=request_history)
    allocated = {f'i{number:016x}' for number in range(plan.base_next_id, plan.next_id)}
    for task in plan.add_tasks:
        if task.task_id not in state['execution']['seen_messages'] and task.task_id not in allocated:
            raise ValueError('New task ID was not allocated by this plan')
    for intent in plan.add_intents:
        if intent.intent_id not in state['execution']['seen_messages'] and intent.intent_id not in allocated:
            raise ValueError('New intent ID was not allocated by this plan')
    for fact in plan.facts:
        if fact.fact_id not in allocated or fact.commit_id not in allocated:
            raise ValueError('Fact or commit ID was not allocated by this plan')
    candidate = _fork_internal_candidate(state, plan) if _share_unmodified else deepcopy(state)
    execution = candidate['execution']
    detach=copy_l2_json if _share_unmodified else deepcopy
    allowed_execution = {'pending_requests','request_records','round','round_history','action_outcomes','packet_errors','attributed_beds','pending_deaths'}
    if not isinstance(plan.execution_updates,dict) or plan.execution_updates.keys() - allowed_execution:
        raise ValueError('Invalid execution updates')
    for key,value in plan.execution_updates.items():
        if key=='request_records' and _share_unmodified:
            execution[key]=_detach_request_records(execution[key],value)
        elif key=='action_outcomes' and previous is not None and execution[key] is previous['execution'][key]:
            execution[key]=copy_l2_changed_json(value,execution[key])
        else:
            execution[key]=detach(value)
    for field_name in ('players','teams','generators','containers','entities'):
        updates = getattr(plan, field_name)
        if not isinstance(updates, dict):
            raise ValueError('Invalid state updates')
        prior = previous[field_name] if previous is not None and state[field_name] is previous[field_name] else None
        for key, value in updates.items():
            if value is None:
                candidate[field_name].pop(key, None)
            else:
                old = None if prior is None else prior.get(key)
                candidate[field_name][key] = (detach(value) if old is None else copy_l2_changed_json(value,old))
    for key, value in plan.terrain.items():
        if value is None:
            candidate['terrain'].pop(key, None)
        else:
            candidate['terrain'][key] = deepcopy(value)
    tasks = execution['pending_tasks']
    proven_order=previous is not None and tasks is previous['execution']['pending_tasks']
    _transaction_tasks(execution, plan, cache, proven_order)
    for task_id in plan.cancel_tasks:
        if task_id not in execution['seen_messages']:
            raise ValueError('Cannot cancel an unknown task')
        record = execution['seen_messages'][task_id]
        if '"category":"task"' not in record:
            raise ValueError('Only tasks may be cancelled')
        if task_id not in execution['cancelled']:
            execution['cancelled'].append(task_id)
    if plan.cancel_tasks or not _share_unmodified:
        execution['cancelled'].sort()
    elif execution['cancelled'] and (previous is None or not cache.cancelled_ordered or
                                     execution['cancelled'] is not previous['execution']['cancelled']):
        execution['cancelled']=sorted(execution['cancelled'])
    for index,task in enumerate(plan.add_tasks):
        encoded = None if journal is None else journal[1][index]
        schedule(candidate,task,budget,_validated_queue=proven_order,_encoded=encoded)
    raw_intents=execution['pending_intents']
    if (previous is not None and cache.intents_ordered and raw_intents is previous['execution']['pending_intents'] and
            not plan.consume_intents and not plan.add_intents):
        charge_visits('transaction_intent_scans',len(raw_intents),since=3)
        charge('transaction_intent_sort_items',len(raw_intents),since=3)
    else:
        intents = {item['id']: item for item in counted(raw_intents,'transaction_intent_scans',since=3)}
        if len(set(plan.consume_intents)) != len(plan.consume_intents):
            raise ValueError('Duplicate intent consumption')
        for intent_id in plan.consume_intents:
            if intent_id not in intents:
                raise ValueError('Cannot consume absent intent')
            item = intents[intent_id]
            cursor = execution['cursor']
            if (item['created_at'], item['target_phase']) != (cursor['tick'], cursor['phase']):
                raise ValueError('Cannot consume intent outside its target phase')
            del intents[intent_id]
        for index,intent in enumerate(plan.add_intents):
            if not isinstance(intent, Intent):
                raise ValueError('Expected Intent')
            raw = intent.to_dict()
            cursor = execution['cursor']
            fingerprint = _json(raw) if journal is None else journal[2][index]
            prior_fingerprint = execution['seen_messages'].get(intent.intent_id)
            if prior_fingerprint is not None:
                if prior_fingerprint != fingerprint:
                    raise ValueError('Message ID reused with different content')
                continue
            if raw['created_at'] != cursor['tick'] or raw['target_phase'] <= cursor['phase']:
                raise ValueError('Intent must target a later phase of this tick')
            execution['seen_messages'][intent.intent_id] = fingerprint
            intents[intent.intent_id] = raw
        charge('transaction_intent_sort_items',len(intents),since=3)
        execution['pending_intents'] = sorted(intents.values(), key=lambda x: (x['target_phase'], x['id']))
    if len(execution['pending_intents']) > budget['pending_intents']:
        raise ValueError('Pending intent budget exceeded')
    if plan.pending_deaths:execution['pending_deaths'].extend(deepcopy(plan.pending_deaths))
    if plan.result is not None:
        if candidate['result'] is not None:
            raise ValueError('World result is already fixed')
        candidate['result'] = deepcopy(plan.result)
    for index,fact in enumerate(plan.facts):
        if not isinstance(fact, FactEvent):
            raise ValueError('Expected FactEvent')
        raw = fact.to_dict() if journal is None else None
        cursor = execution['cursor']
        if (fact.happened_at, fact.phase) != (cursor['tick'], cursor['phase']):
            raise ValueError('Fact time does not match commit phase')
        if fact.fact_id in execution['seen_messages']:
            raise ValueError('Fact ID already seen')
        execution['seen_messages'][fact.fact_id] = _json(raw) if journal is None else journal[0][index]
    if plan.facts and len({f.commit_id for f in plan.facts}) != 1:
        raise ValueError('Facts in a plan must share a commit ID')
    execution['log_cursor'] += len(plan.facts)
    if plan.diagnostics:execution['diagnostics'].extend(deepcopy(plan.diagnostics))
    execution['next_id'] = plan.next_id
    execution['revision'] += 1
    if len(execution['seen_messages']) > budget['seen_messages_and_requests']:
        raise ValueError('Message ledger budget exceeded')
    terrain = None if cache is None else cache.terrain
    shared_ids = (terrain.ids if terrain is not None and terrain.source is state['terrain'] is candidate['terrain']
                  else None)

    def instance_ids(value):
        if shared_ids is None:
            ids = {block['instance_id'] for block in counted(value['terrain'].values(),'transaction_terrain_id_scans',since=3)}
        else:
            charge_visits('transaction_terrain_id_scans',len(value['terrain']),since=3)
            ids = set()
        ids.update(gen['schedule_id'] for gen in value['generators'].values())
        charge('transaction_entity_id_scans',len(value['entities']),since=3)
        ids.update(value['entities'].keys())
        for team in value['teams'].values():
            ids.update(trap['trap_id'] for trap in team['trap_queue'])
        for player in value['players'].values():
            life = player['life']
            if life['kind'] == 'alive':
                ids.update(effect['effect_id'] for effect in life['effects'])
                ids.update(life[ch]['action_id'] for ch in ('movement','interaction') if life[ch] is not None)
                if 'regeneration' in life:
                    ids.add(life['regeneration']['schedule_id'])
        return ids
    if (shared_ids is not None and not (plan.players or plan.teams or plan.generators or plan.facts) and
            plan.entities.keys()<=state['entities'].keys()):
        # Existing entity keys can only be retained or removed in this plan.
        for value in (state,candidate):
            charge_visits('transaction_terrain_id_scans',len(value['terrain']),since=3)
            charge('transaction_entity_id_scans',len(value['entities']),since=3)
    elif (introduced := _changed_instance_ids(state,candidate,plan,cache,allocated)) is not None:
        for value in (state,candidate):
            charge_visits('transaction_terrain_id_scans',len(value['terrain']),since=3)
            charge('transaction_entity_id_scans',len(value['entities']),since=3)
        if plan.facts:
            commit_id = plan.facts[0].commit_id
            if commit_id in introduced or commit_id in execution['seen_messages']:
                raise ValueError('Commit ID collides with another instance or message')
    else:
        old_ids, new_ids = instance_ids(state), instance_ids(candidate)
        added = new_ids - old_ids
        if shared_ids is not None:added.difference_update(shared_ids)
        if not added <= allocated:
            raise ValueError('New instance ID was not allocated by this plan')
        if plan.facts:
            commit_id = plan.facts[0].commit_id
            if commit_id in new_ids or (shared_ids is not None and commit_id in shared_ids) or commit_id in execution['seen_messages']:
                raise ValueError('Commit ID collides with another instance or message')
    validate(candidate)
    return candidate, tuple(plan.facts)
