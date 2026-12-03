"""Internal deterministic counts for L2 capacity monitoring and validation."""
from collections import Counter
from itertools import chain, islice
import json

from ._l2_data_native import JsonPreflight, json_preflight, json_utf8_size, request_history_size
from .geometry_work import charge, charge_visits, counted, geometry_budget_allows

HISTORY_FIELDS=('seen_messages','request_records','round_history','action_outcomes',
                'packet_errors','cancelled_tasks','diagnostics')
_NESTED_HISTORY=('request_records','action_outcomes','packet_errors')
ACTIVE_FIELDS=('pending_tasks','pending_intents','pending_requests','round',
               'ground_items','arrows','tnt','entities')
TRANSACTION_FIELDS=('allocated_ids','facts','facts_utf8_bytes','plan_utf8_bytes')
_ENTITY_KINDS={'ground_items':'ground_item','arrows':'arrow','tnt':'tnt'}
_EMPTY_FEEDBACK_SIZE = len(b'{"action_outcomes":[],"hit_events":[],"packet_errors":[],"request_results":[],"trap_alarms":[]}')


def pending_feedback_base(state,now,*,_index=None):
    """Return the start of the undelivered window and per-player non-event counts."""
    execution=state['execution']; current=execution['round']; history=execution['round_history']
    if _index is None:
        since=(max((tick for tick in counted(history.values(),'capacity_round_scans',since=3) if tick<now),default=now)
               if current is None else current['observed_tick'])
        previous_ids={name for name,tick in counted(history.items(),'capacity_round_scans',since=3) if tick==since}
    else:
        if current is None:
            charge_visits('capacity_round_scans',len(history),since=3)
            since=_index.previous(history,now)
        else:since=current['observed_tick']
        charge_visits('capacity_round_scans',len(history),since=3)
        previous_ids=set(_index.round_ids(history,since))
    counts={pid:0 for pid in state['players']}
    for pid in counts:
        requests=execution['request_records'].get(pid,{})
        outcomes=execution['action_outcomes'].get(pid,[])
        if _index is None:
            counts[pid]+=sum(value['result']['processed_tick'] is not None and
                             since<value['result']['processed_tick']<=now
                             for value in counted(requests.values(),'capacity_feedback_request_scans',since=3))
        else:
            charge_visits('capacity_feedback_request_scans',len(requests),since=3)
            counts[pid]+=len(_index.requests(pid,requests,since,now))
        counts[pid]+=sum(isinstance(error,dict) and error.get('decision_round_id') in previous_ids and
                         isinstance(error.get('reason'),str)
                         for error in counted(execution['packet_errors'].get(pid,[]),'capacity_feedback_error_scans',since=3))
        if _index is None:
            counts[pid]+=sum(since<outcome['at_tick']<=now
                             for outcome in counted(outcomes,'capacity_feedback_outcome_scans',since=3))
        else:
            charge_visits('capacity_feedback_outcome_scans',len(outcomes),since=3)
            counts[pid]+=len(_index.outcomes(pid,outcomes,since,now))
    return since,counts


def add_pending_feedback_fact(state,since,now,counts,raw):
    if raw['category']!='fact' or not since<raw['happened_at']<=now: return
    payload=raw['payload']
    if raw['kind'] in ('melee_hit','arrow_hit','tnt_hit'):
        actor=payload.get('player_id')
        if isinstance(actor,str) and actor in counts and payload.get('target_player_id')!=actor:
            counts[actor]+=1
    elif raw['kind']=='trap_triggered':
        team=payload.get('team_id')
        for pid,player in state['players'].items():
            if team==player['team_id']: counts[pid]+=1


def pending_feedback_counts(state,*,now=None):
    """Count pending feedback in a trusted state, without changing it."""
    if now is None: now=state['execution']['cursor']['tick']
    since,counts=pending_feedback_base(state,now)
    for encoded in state['execution']['seen_messages'].values():
        add_pending_feedback_fact(state,since,now,counts,json.loads(encoded))
    return counts


def _bytes(value):
    size = json_utf8_size(value)
    if size is not None:
        return size
    # Trace records can include diagnostic integers outside the engine's safe
    # state range; use the recorder's JSON encoding instead of state validation.
    return len(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),
                          allow_nan=False).encode('utf-8'))


def _json_exceeds_limit(value,limit):
    """Check canonical UTF-8 bytes without constructing one complete JSON string.

    A lower bound rejects oversized built-in containers and strings before JSON
    encoding. Circular containers are invalid rather than traversed forever.
    """
    preflight=json_preflight(value,limit)
    if preflight is JsonPreflight.OVERSIZE:return True
    if preflight is JsonPreflight.ENCODE:return _bytes(value)>limit
    if preflight is JsonPreflight.STREAM:return _chunked_json_exceeds(value,limit)
    remaining=limit;fast_remaining=2*1024*1024;simple=True;active=set();stack=[(iter((value,)),None)]
    while stack:
        iterator,container_id=stack[-1]
        try:item=next(iterator)
        except StopIteration:
            stack.pop()
            if container_id is not None:active.remove(container_id)
            continue
        kind=type(item)
        if kind is str:
            remaining-=len(item)+2
            fast_remaining-=6*len(item)+2
        elif kind in (dict,list,tuple):
            remaining-=2;identifier=id(item)
            if remaining<(2 if kind is dict else 1)*len(item):return True
            if kind is dict and any(type(key) is not str for key in item):simple=False
            if len(stack)>256:simple=False
            # Punctuation, plus two extra bytes for each potential non-string
            # object key, form a conservative bound for built-in JSON types.
            fast_remaining-=2+(3 if kind is dict else 1)*len(item)
            if identifier in active:raise ValueError('Circular reference detected')
            active.add(identifier)
            children=chain.from_iterable(item.items()) if kind is dict else iter(item)
            stack.append((iter(children),identifier))
        else:
            remaining-=1
            if item is None or kind is bool:fast_remaining-=5
            elif kind is int:fast_remaining-=(item.bit_length()*30103)//100000+2
            elif kind is float:fast_remaining-=32
            else:fast_remaining=-1;simple=False
        if remaining<0:return True
    # Small, provably bounded JSON values use the faster native encoder.
    if fast_remaining>=0:return _bytes(value)>limit
    if simple:return _chunked_json_exceeds(value,limit)
    encoder=json.JSONEncoder(ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    size=0
    for chunk in encoder.iterencode(value):
        size+=len(chunk.encode('utf-8'))
        if size>limit:return True
    return False


def _chunked_json_exceeds(value,limit):
    """Count plain, string-key JSON without constructing a full string value."""
    return _chunked_json_size(value,limit)>limit


def _chunked_json_size(value,limit=None):
    """Count a validated plain JSON value; optionally stop after exceeding limit."""
    size=0;stack=[iter((value,))]
    while stack:
        try:item=next(stack[-1])
        except StopIteration:
            stack.pop();continue
        kind=type(item)
        if kind is dict:
            size+=2+max(0,len(item)-1)+len(item)
            stack.append(chain.from_iterable(item.items()))
        elif kind in (list,tuple):
            size+=2+max(0,len(item)-1)
            stack.append(iter(item))
        elif kind is str:
            size+=2
            for start in range(0,len(item),8192):
                # JSON string escaping is local to each Unicode code point;
                # omit each fragment's surrounding quotes, counted above.
                fragment=json.dumps(item[start:start+8192],ensure_ascii=False)[1:-1]
                size+=len(fragment.encode('utf-8'))
                if limit is not None and size>limit:return size
        else:
            size+=len(json.dumps(item,ensure_ascii=False,allow_nan=False).encode('utf-8'))
        if limit is not None and size>limit:return size
    return size


def _captured_json_size(value,limit):
    """Measure an already captured JSON record using the bounded native encoder."""
    size=json_utf8_size(value,limit=limit)
    if size is not None:return size
    status=json_preflight(value,limit)
    if status is JsonPreflight.ENCODE:return _bytes(value)
    if status is JsonPreflight.OVERSIZE:return limit+1
    return _chunked_json_size(value,limit)


def _validate_transaction_messages(plan):
    from .messages import FactEvent, Intent, ScheduledTask
    if (not isinstance(plan.add_tasks,list) or not all(isinstance(value,ScheduledTask) for value in plan.add_tasks) or
            not isinstance(plan.add_intents,list) or not all(isinstance(value,Intent) for value in plan.add_intents) or
            not isinstance(plan.facts,list) or not all(isinstance(value,FactEvent) for value in plan.facts)):
        raise ValueError('Invalid transaction messages')


def transaction_payload(plan):
    """Return the JSON-counted contents of one internal change plan."""
    _validate_transaction_messages(plan)
    return _transaction_payload(plan,[fact.to_dict() for fact in plan.facts])


def _transaction_fields(plan):
    fields=('base_next_id','next_id','base_revision','players','teams','terrain','generators',
            'containers','entities','consume_tasks','cancel_tasks','consume_intents',
            'pending_deaths','diagnostics','execution_updates','result')
    return {name:getattr(plan,name) for name in fields}


def _transaction_payload(plan,facts):
    value=_transaction_fields(plan)
    value['add_tasks']=[task.to_dict() for task in plan.add_tasks]
    value['add_intents']=[intent.to_dict() for intent in plan.add_intents]
    value['facts']=facts
    return value


def transaction_usage(plan):
    """Count allocated IDs, facts and complete canonical UTF-8 plan bytes."""
    value=transaction_payload(plan)
    return {'allocated_ids':plan.next_id-plan.base_next_id, 'facts':len(plan.facts),
            'facts_utf8_bytes':_bytes(value['facts']), 'plan_utf8_bytes':_bytes(value)}


def _journal_limits(plan,limits,request_history):
    """Prove limits from the exact byte counts of the journal components."""
    from .messages import _message_fingerprint
    groups = plan.facts, plan.add_tasks, plan.add_intents
    # Keep object materialization and the streamed error path for large or
    # unusual plans. No special budget is applied to those plans.
    if any(type(group) is not list or len(group)>64 for group in groups):
        return None
    value = _transaction_fields(plan)
    value.update(facts=[],add_tasks=[],add_intents=[])
    limit = limits['plan_utf8_bytes']
    upper = min(limit,1024*1024)
    request_content_size = 0
    if request_history is not None:
        prior, history = request_history
        updates = value['execution_updates']
        if type(updates) is dict and 'request_records' in updates:
            measured = history.changed_request_size(updates['request_records'],prior,upper)
            if measured is not None:
                value['execution_updates'] = {**updates,'request_records':{}}
                request_content_size = measured - 2
    base_size = json_utf8_size(value,limit=upper-request_content_size)
    if base_size is None:
        return None
    base_size += request_content_size
    records = []
    added_bytes = 0
    try:
        for group in groups:
            encoded = [_message_fingerprint(message) for message in group]
            if any(part is None for part in encoded):
                return None
            size = max(0,len(encoded)-1) + sum(len(part.encode('utf-8')) for part in encoded)
            if not records and size+2>limits['facts_utf8_bytes']:
                return None
            added_bytes += size
            records.append(encoded)
    except UnicodeError:
        # Preserve the ordered, bounded checks and their diagnostics.
        return None
    if base_size+added_bytes>limit:
        return None
    return records


def enforce_transaction_limits(plan,limits,*,_prepare=False,_request_history=None):
    """Reject one oversized plan before it is committed or published."""
    if plan.next_id-plan.base_next_id>limits['allocated_ids']:
        raise ValueError('L2 transaction allocated_ids budget exceeded')
    if not isinstance(plan.facts,list): raise ValueError('Invalid transaction messages')
    if len(plan.facts)>limits['facts']:
        raise ValueError('L2 transaction facts budget exceeded')
    _validate_transaction_messages(plan)
    # Canonical message payloads are embedded in the encoded plan as objects.
    # A payload longer than the whole limit proves failure without parsing it.
    if any(len(fact.payload_json)>limits['facts_utf8_bytes'] for fact in plan.facts):
        raise ValueError('L2 transaction facts_utf8_bytes budget exceeded')
    if _prepare:
        journal = _journal_limits(plan,limits,_request_history)
        if journal is not None:
            return journal
    facts=[fact.to_dict() for fact in plan.facts]
    if _json_exceeds_limit(facts,limits['facts_utf8_bytes']):
        raise ValueError('L2 transaction facts_utf8_bytes budget exceeded')
    if any(len(message.payload_json)>limits['plan_utf8_bytes']
           for message in chain(plan.add_tasks,plan.add_intents,plan.facts)):
        raise ValueError('L2 transaction plan_utf8_bytes budget exceeded')
    value=_transaction_payload(plan,facts)
    if _json_exceeds_limit(value,limits['plan_utf8_bytes']):
        raise ValueError('L2 transaction plan_utf8_bytes budget exceeded')


def _history_value(execution,name):
    return execution['cancelled' if name=='cancelled_tasks' else name]


def _history_count(name,value):
    return sum(len(rows) for rows in value.values()) if name in _NESTED_HISTORY else len(value)


def execution_history_usage(execution):
    """Count retained history and its complete canonical JSON representation."""
    values={name:_history_value(execution,name) for name in HISTORY_FIELDS}
    return {name:{'count':_history_count(name,value),'utf8_bytes':_bytes(value)}
            for name,value in values.items()}


def _object_size(count,contents):
    return contents+2+max(0,count-1)


def _appended_message_items(rows, old_count):
    """Visit a proven append-only suffix in its original insertion order."""
    if old_count >= 256 and type(rows) is dict:
        added_count = len(rows) - old_count
        if 0 < added_count <= old_count:
            return reversed(list(islice(reversed(rows.items()), added_count)))
    return islice(rows.items(), old_count, None)


class _HistorySizes:
    """Keep exact JSON lengths for the owned, copy-on-write ledgers."""

    def __init__(self):
        self._messages=None
        self._rounds=None
        self._requests={}
        self._request_total=None

    def messages(self,rows,parent):
        previous=self._messages
        if previous is not None and rows is previous[0]:return previous[1]
        if previous is not None and parent is previous[0]:
            size,old_count=previous[1],len(parent)
            added=sum(_bytes(key)+1+_bytes(text)
                      for key,text in _appended_message_items(rows,old_count))
            size+=added+max(0,len(rows)-1)-max(0,old_count-1)
        else:size=_bytes(rows)
        self._messages=(rows,size)
        return size

    def rounds(self, rows, appended):
        previous = self._rounds
        if previous is not None and rows is previous[0]:
            return previous[1]
        if previous is not None and appended is not None and appended[0] is previous[0]:
            round_id = appended[1]
            size = previous[1] + _bytes(round_id) + 1 + _bytes(rows[round_id]) + bool(previous[0])
        else:
            size = _bytes(rows)
        self._rounds = rows,size
        return size

    def changed_request_size(self,value,prior,limit):
        receipt = self._request_total
        if (receipt is None or receipt[0] is not prior or not 4096 <= receipt[1] <= limit
                or type(value) is not dict):
            return None
        return request_history_size(value,prior,receipt[1],limit)

    def requests(self,rows,limit):
        receipt = self._request_total
        if receipt is not None:
            if rows is receipt[0]:
                return receipt[1]
            size = self.changed_request_size(rows,receipt[0],limit)
            if size is not None:
                self._request_total = rows,size
                self._requests = {}
                return size
        latest={};total=0
        for pid,records in rows.items():
            before=self._requests.get(pid)
            if before is not None and records is before[0]:
                latest[pid]=before
                total+=before[1]
                continue
            if len(records)<=16:
                sizes={};size=_bytes(pid)+1+_bytes(records)
            else:
                old_rows,_,old_sizes=before if before is not None else ({},0,{})
                sizes={key:(old_sizes[key] if record is old_rows.get(key) and key in old_sizes else
                            _bytes(key)+1+_bytes(record)) for key,record in records.items()}
                size=_bytes(pid)+1+_object_size(len(records),sum(sizes.values()))
            latest[pid]=(records,size,sizes)
            total+=size
        self._requests=latest
        size = _object_size(len(rows),total)
        self._request_total = rows,size
        return size


def enforce_history_limits(execution,limits,*,_previous=None,_sizes=None,_ledger_parent=None,_append_round=None):
    """Reject a candidate that exceeds any separately configured history limit."""
    for name in HISTORY_FIELDS:
        value=_history_value(execution,name)
        if _previous is not None and value is _history_value(_previous,name):
            continue
        if _history_count(name,value)>limits[name]['count']:
            raise ValueError(f'L2 {name} history count budget exceeded')
        if _sizes is not None and name == 'round_history':
            size = _sizes.rounds(value,_append_round)
        elif _sizes is not None and name in ('seen_messages','request_records'):
            try:
                size=(_sizes.messages(value,_ledger_parent) if name=='seen_messages' else _sizes.requests(value,limits[name]['utf8_bytes']))
            except UnicodeError:
                # Preserve the original encoder's position for a malformed string.
                size=_bytes(value)
        else:size=_bytes(value)
        if size>limits[name]['utf8_bytes']:
            raise ValueError(f'L2 {name} history utf8_bytes budget exceeded')


def _active_value(state,name):
    if name in ('pending_tasks','pending_intents','pending_requests','round'):
        return state['execution'][name]
    entities=state['entities']
    if name=='entities': return entities
    return {key:value for key,value in counted(entities.items(),'capacity_entity_scans',since=3)
            if value['kind']==_ENTITY_KINDS[name]}


def _active_count(name,value):
    return int(value is not None) if name=='round' else len(value)


def execution_active_usage(state):
    """Measure live queues, current round and entities by canonical JSON size."""
    values={name:_active_value(state,name) for name in ACTIVE_FIELDS}
    usage={name:{'count':_active_count(name,value),'utf8_bytes':_bytes(value)}
           for name,value in values.items()}
    usage['ground_units']=sum(item['quantity'] for item in values['ground_items'].values())
    return usage


def _active_size_check(name,count,size,limits):
    if count>limits[name]['count']:
        raise ValueError(f'L2 {name} active count budget exceeded')
    if size>limits[name]['utf8_bytes']:
        raise ValueError(f'L2 {name} active utf8_bytes budget exceeded')


def cached_active_sizes(state,limits,ground_units,previous,*,_account=True,_moved_arrow=None,
                        _entity_changes=None):
    """Check live limits on validated, engine-owned copy-on-write JSON."""
    execution=state['execution']; entities=state['entities']
    if _account and not geometry_budget_allows(3*len(entities),since=3):return None
    old_sizes,old_entities,old_rows,old_totals,old_units=({},None,{},None,0) if previous is None else previous
    sizes={}
    for name in ('pending_tasks','pending_intents','pending_requests','round'):
        value=execution[name]
        count=_active_count(name,value)
        old=old_sizes.get(name)
        # Keep the count check before encoding an over-capacity value.
        _active_size_check(name,count,0,limits)
        if old is not None and old[0] is value:
            size=old[1]
            sizes[name]=old
        elif name=='pending_tasks' and len(value)>=16:
            previous_sizes=old[2] if old is not None and len(old)==3 else {}
            try:
                rows={}
                size=2+max(0,count-1)
                for row in value:
                    ref=id(row)
                    row_size=previous_sizes.get(ref)
                    if row_size is None:row_size=_bytes(row)
                    rows[ref]=row_size
                    size+=row_size
                sizes[name]=(value,size,rows)
            except UnicodeError:
                size=_bytes(value)
                sizes[name]=(value,size)
        else:
            size=_bytes(value)
            sizes[name]=(value,size)
        _active_size_check(name,count,size,limits)
    if entities is old_entities:
        rows,totals,units=old_rows,old_totals,old_units
    elif _moved_arrow is not None and _moved_arrow in old_rows:
        # The same-phase arrow validator has proved that only this position
        # changed. Other entity sizes and all entity counts are still valid.
        row=entities[_moved_arrow]
        try:size=_bytes(_moved_arrow)+1+_bytes(row)
        except (TypeError,ValueError,OverflowError):return None
        rows=old_rows.copy()
        totals=old_totals.copy()
        count,previous_size=totals['arrow']
        totals['arrow']=(count,previous_size+size-old_rows[_moved_arrow][1])
        rows[_moved_arrow]=(row,size)
        units=old_units
    elif (_entity_changes is not None and old_entities is _entity_changes[0]
          and len(_entity_changes[1])*2 <= len(entities)):
        # Scene validation has identified all replacements and appends. The
        # capacity proof must belong to that same parent collection.
        rows = old_rows.copy()
        totals = {kind:list(total) for kind,total in old_totals.items()}
        units = old_units
        for key,row in _entity_changes[1].items():
            kind = row['kind']
            try:
                size = _bytes(key)+1+_bytes(row)
            except (TypeError,ValueError,OverflowError):
                return None
            old = rows.get(key)
            if old is not None:
                old_row, old_size = old
                old_kind = old_row['kind']
                totals[old_kind][0] -= 1
                totals[old_kind][1] -= old_size
                if old_kind == 'ground_item':
                    units -= old_row['quantity']
            rows[key] = row,size
            totals[kind][0] += 1
            totals[kind][1] += size
            if kind == 'ground_item':
                units += row['quantity']
    else:
        rows={}; totals={kind:[0,0] for kind in _ENTITY_KINDS.values()}; units=0
        for key,row in entities.items():
            old=old_rows.get(key)
            try:size=old[1] if old is not None and old[0] is row else _bytes(key)+1+_bytes(row)
            except (TypeError,ValueError,OverflowError):return None
            rows[key]=(row,size)
            total=totals[row['kind']]; total[0]+=1;total[1]+=size
            if row['kind']=='ground_item':units+=row['quantity']
    for name,kind in _ENTITY_KINDS.items():
        if _account:charge_visits('capacity_entity_scans',len(entities),since=3)
        count,size=totals[kind]
        _active_size_check(name,count,size+2+max(0,count-1),limits)
    count=len(entities)
    _active_size_check('entities',count,sum(value[1] for value in totals.values())+2+max(0,count-1),limits)
    if units>ground_units:
        raise ValueError('L2 ground_units active count budget exceeded')
    return sizes,entities,rows,totals,units


def enforce_active_limits(state,limits,ground_units):
    """Reject a candidate exceeding any independent live-state capacity."""
    ground_count=0
    for name in ACTIVE_FIELDS:
        value=_active_value(state,name)
        if _active_count(name,value)>limits[name]['count']:
            raise ValueError(f'L2 {name} active count budget exceeded')
        if _bytes(value)>limits[name]['utf8_bytes']:
            raise ValueError(f'L2 {name} active utf8_bytes budget exceeded')
        if name=='ground_items': ground_count=sum(item['quantity'] for item in value.values())
    if ground_count>ground_units:
        raise ValueError('L2 ground_units active count budget exceeded')


def _pending_feedback_payloads(state,counts,*,_events=None,_index=None,_validated_counts=False):
    """Reconstruct the next publishable feedback for byte accounting only."""
    from bedwars_arena.interfaces.l2_feedback import public_reason
    from bedwars_arena.interfaces.l2_observations import _feedback, _feedback_context
    execution=state['execution'];current=execution['round'];tick=state['tick']
    if current is not None and current['observed_tick']==tick:
        history=execution['round_history']
        round_ids=({name for name,at in history.items() if at==tick} if _index is None else
                   set(_index.round_ids(history,tick)))
        payloads={pid:{'request_results':[],
            'packet_errors':[{'reason':public_reason(error['reason']),'decision_round_id':error.get('decision_round_id')}
                for error in execution['packet_errors'].get(pid,[]) if isinstance(error,dict) and
                error.get('decision_round_id') in round_ids and isinstance(error.get('reason'),str)],
            'action_outcomes':[],'hit_events':[],'trap_alarms':[]} for pid in state['players']}
    else:
        name='capacity-audit'
        while name in execution['round_history']: name+='-x'
        context=_feedback_context(state,name,_events=_events,_index=_index)
        observed=current['observed_tick'] if current is not None else context['since']
        reuse_empty=(_validated_counts and _index is not None and context['since']==observed)
        payloads={}
        for pid in state['players']:
            if reuse_empty and counts[pid]==0:
                requests=len(execution['request_records'].get(pid,()))
                charge('feedback_request_sort_items',requests,since=3)
                charge_visits('feedback_request_checks',requests,since=3)
                charge_visits('feedback_error_checks',len(execution['packet_errors'].get(pid,())),since=3)
                charge_visits('feedback_outcome_checks',len(execution['action_outcomes'].get(pid,())),since=3)
                payloads[pid]=None
            else:
                payloads[pid]=_feedback(state,pid,name,context=context,_enforce_budget=False,_index=_index)
    if any(payload is not None and sum(map(len,payload.values()))!=counts[pid] for pid,payload in payloads.items()):
        raise ValueError('Pending feedback accounting does not match the observation window')
    return payloads


def pending_feedback_utf8_sizes(state,*,now=None,counts=None,_events=None,_index=None,_validated_counts=False):
    """Measure the public feedback due at the current transactional cursor."""
    if now is None: now=state['execution']['cursor']['tick']
    if counts is None: counts=pending_feedback_counts(state,now=now)
    execution=state['execution']
    current=execution['round']
    if (_index is not None and current is not None and current['observed_tick']==now
            and not execution['packet_errors'] and counts.keys()==state['players'].keys()
            and not any(counts.values())):
        # The current-round projection contains only packet errors. It has
        # no additional metered scans when the error ledger is empty.
        return dict.fromkeys(state['players'],_EMPTY_FEEDBACK_SIZE)
    if (_validated_counts and _index is not None and _events is not None and current is not None
            and current['observed_tick']+1==now
            and execution['round_history'].get(current['id'])==current['observed_tick']
            and counts.keys()==state['players'].keys() and not any(counts.values())):
        # The previous recorded integer tick is exactly this round's observed
        # tick. Verified zero counts prove every upcoming payload is empty.
        rounds=2*len(execution['round_history'])
        messages=len(execution['seen_messages'])
        requests=sum(map(len,execution['request_records'].values()))
        errors=sum(map(len,execution['packet_errors'].values()))
        outcomes=sum(map(len,execution['action_outcomes'].values()))
        if geometry_budget_allows(rounds+messages+2*requests+errors+outcomes,since=3):
            charge_visits('feedback_round_scans',rounds,since=3)
            charge_visits('feedback_message_scans',messages,since=3)
            charge('feedback_request_sort_items',requests,since=3)
            charge_visits('feedback_request_checks',requests,since=3)
            charge_visits('feedback_error_checks',errors,since=3)
            charge_visits('feedback_outcome_checks',outcomes,since=3)
            return dict.fromkeys(state['players'],_EMPTY_FEEDBACK_SIZE)
    # A transaction may already be processing t+1 while state.tick remains t.
    # Project only its tick for the observation window; never mutate the state.
    projected=state if state['tick']==now else {**state,'tick':now}
    payloads=_pending_feedback_payloads(projected,counts,_events=_events,_index=_index,
                                        _validated_counts=_validated_counts)
    return {pid:(_EMPTY_FEEDBACK_SIZE if payload is None else _bytes(payload)) for pid,payload in payloads.items()}


def _packet_bytes(encoded):
    """Measure a recorded packet using the receiver's envelope encoding."""
    if not isinstance(encoded,dict) or not isinstance(encoded.get('json'),str): return None
    try:
        packet=json.loads(encoded['json'])
        return len(json.dumps(packet,ensure_ascii=False,sort_keys=True,separators=(',',':'),
                              allow_nan=True).encode('utf-8'))
    except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
        return None


def _input_metrics(records):
    primary=[];replacement=[];external=[];complete_rounds=[];incomplete_rounds=0
    for row in records['rounds']:
        sizes=[_packet_bytes(packet) for packet in row['batch']]
        primary.extend(sizes)
        if all(size is not None for size in sizes): complete_rounds.append(sum(sizes))
        else: incomplete_rounds+=1
        replacement.extend(_packet_bytes(entry['packet']) for entry in row['replacements'])
    external.extend(_packet_bytes(entry.get('packet')) if isinstance(entry,dict) else None
                    for entry in records['external_inputs'])
    def summary(sizes):
        values=[size for size in sizes if size is not None]
        return {'measured_packets':len(values),'unmeasurable_packets':len(sizes)-len(values),
                'total_utf8_bytes':sum(values),'max_packet_utf8_bytes':max(values,default=0)}
    return {'primary_packets':summary(primary),'replacement_packets':summary(replacement),
            'external_packets':summary(external),'complete_primary_rounds':len(complete_rounds),
            'incomplete_primary_rounds':incomplete_rounds,
            'max_complete_primary_round_utf8_bytes':max(complete_rounds,default=None)}


def _aggregate_input_metrics(records):
    """Measure recorded packets per seat/round, without asserting their authority."""
    player_round={};rounds={};unmeasurable=unattributed=unresolved=unbound=0;measured=0
    bound_rounds=claimed_rounds=0

    def add(encoded,player_id,round_id,*,external=False):
        nonlocal unmeasurable,unattributed,unresolved,unbound,measured
        size=_packet_bytes(encoded)
        if size is None:unmeasurable+=1
        else:measured+=1
        if external and player_id is None:unbound+=1
        if not isinstance(player_id,str) or not player_id:unattributed+=1;player_id=None
        if not isinstance(round_id,str) or not round_id:unresolved+=1;round_id=None
        if size is None or round_id is None:return
        total,count=rounds.get(round_id,(0,0));rounds[round_id]=(total+size,count+1)
        if player_id is not None:
            key=(player_id,round_id);total,count=player_round.get(key,(0,0))
            player_round[key]=(total+size,count+1)

    def packet(encoded):
        if not isinstance(encoded,dict) or not isinstance(encoded.get('json'),str):return None
        try:
            value=json.loads(encoded['json'])
            return value if isinstance(value,dict) else None
        except (ValueError,TypeError,RecursionError):return None

    for row in records['rounds']:
        round_id=row.get('round_id')
        for encoded in row['batch']:
            value=packet(encoded);add(encoded,None if value is None else value.get('player_id'),round_id)
        for entry in row['replacements']:
            add(entry.get('packet'),entry.get('player_id'),round_id)
    for entry in records['external_inputs']:
        if not isinstance(entry,dict):
            claimed_rounds+=1
            add(None,None,None,external=True);continue
        value=packet(entry.get('packet'))
        bound_round=entry.get('bound_round_id')
        if isinstance(bound_round,str) and bound_round:
            bound_rounds+=1;round_id=bound_round
        else:
            claimed_rounds+=1;round_id=None if value is None else value.get('decision_round_id')
        add(entry.get('packet'),entry.get('bound_player_id'),
            round_id,external=True)
    return {'measured_packets':measured,'unmeasurable_packets':unmeasurable,
            'unattributed_packets':unattributed,'unresolved_round_packets':unresolved,
            'unbound_external_packets':unbound,'measured_player_rounds':len(player_round),
            'max_player_round_utf8_bytes':max((value[0] for value in player_round.values()),default=None),
            'max_player_round_packets':max((value[1] for value in player_round.values()),default=None),
            'measured_rounds':len(rounds),'max_round_utf8_bytes':max((value[0] for value in rounds.values()),default=None),
            'max_round_packets':max((value[1] for value in rounds.values()),default=None),
            'complete':not (unmeasurable or unattributed or unresolved),
            'external_round_attribution':('mixed' if bound_rounds and claimed_rounds else
                                          'adapter_bound' if bound_rounds else 'packet_claimed'),
            'bound_external_round_packets':bound_rounds,'claimed_external_round_packets':claimed_rounds}


def measure_l2_capacity(snapshot,*,records=None):
    """Measure a trusted internal match snapshot; this does not validate it."""
    if not isinstance(snapshot,dict) or snapshot.get('kind')!='bedwars-l2-match-boundary':
        raise ValueError('Expected an L2 match snapshot')
    state=snapshot['world']['state'];execution=state['execution']
    groups={'pending_tasks':execution['pending_tasks'],'pending_intents':execution['pending_intents'],
            'pending_requests':execution['pending_requests'],'seen_messages':execution['seen_messages'],
            'request_records':execution['request_records'],'round_history':execution['round_history'],
            'action_outcomes':execution['action_outcomes'],'packet_errors':execution['packet_errors'],
            'cancelled_tasks':execution['cancelled'],'diagnostics':execution['diagnostics']}
    count={name:(sum(len(rows) for rows in value.values()) if name in
                 ('request_records','action_outcomes','packet_errors') else len(value))
           for name,value in groups.items()}
    entities=Counter(entity['kind'] for entity in state['entities'].values())
    entity_groups={kind:{key:value for key,value in state['entities'].items() if value['kind']==kind}
                   for kind in entities}
    references=snapshot['public_references']['teams']
    feedback_counts=pending_feedback_counts(state)
    feedback_payloads=_pending_feedback_payloads(state,feedback_counts)
    result={'schema_version':4,'tick':state['tick'],'snapshot_utf8_bytes':_bytes(snapshot),
            'execution_counts':count,'execution_utf8_bytes':{name:_bytes(value) for name,value in groups.items()},
            'pending_feedback_by_player':feedback_counts,
            'pending_feedback_utf8_bytes_by_player':{pid:_bytes(payload) for pid,payload in feedback_payloads.items()},
            'feedback_history_by_player':{pid:{'action_outcomes':len(execution['action_outcomes'].get(pid,[])),
                'packet_errors':len(execution['packet_errors'].get(pid,[])),
                'action_outcomes_utf8_bytes':_bytes(execution['action_outcomes'].get(pid,[])),
                'packet_errors_utf8_bytes':_bytes(execution['packet_errors'].get(pid,[]))} for pid in state['players']},
            'entities_by_kind':dict(entities),
            'entities_utf8_bytes_by_kind':{kind:_bytes(value) for kind,value in entity_groups.items()},
            'public_references_by_team':{team:{'count':len(value['instances']),'utf8_bytes':_bytes(value)}
                                         for team,value in references.items()}}
    if records is not None:
        keys=('rounds','frames','external_inputs','snapshots')
        if not isinstance(records,dict) or set(records)!=set(keys) or not all(isinstance(records[k],list) for k in keys):
            raise ValueError('Expected four L2 record collections')
        result['record_collections']={key:{'count':len(records[key]),'utf8_bytes':_bytes(records[key])} for key in keys}
        result['recorded_input_bytes']=_input_metrics(records)
        result['recorded_input_aggregate']=_aggregate_input_metrics(records)
    return result
