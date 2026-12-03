"""L1 request validation and recoverable request ledger (protocol v1)."""
import json
import math
from itertools import chain
from threading import Lock

from bedwars_arena.core._l2_data_native import (JsonPreflight, json_preflight, json_utf8_size,
                                              owned_json_object_changes)
from bedwars_arena.core.geometry_work import charge_visits, counted, geometry_budget_allows
from bedwars_arena.core.scheduler import _json
from bedwars_arena.core.time import MAX_SAFE_INTEGER, identifier, integer

FIELDS = {'protocol_version','match_id','player_id','decision_round_id','observed_tick','life_index','requests'}
KINDS = {'turn','select_item','move','attack','break_block','break_bed','place_block','cancel','buy','drop_resource'}
GROUPS = {'turn':'turn','select_item':'select_item','move':'movement','attack':'interaction',
          'break_block':'interaction','break_bed':'interaction','place_block':'interaction',
          'buy':'buy','drop_resource':'drop_resource'}
ORDER = {'turn':0,'select_item':1,'movement':2,'interaction':3,'buy':4,'drop_resource':5}
PHASE = {'turn':20,'select_item':20,'movement':20,'interaction':20,'buy':40,'drop_resource':45}
_FINGERPRINT_CACHE_MAX_ENTRIES=65536
_FINGERPRINT_CACHE_MAX_CHARS=512
_fingerprint_cache={}
_fingerprint_cache_lock=Lock()


def _is_number(v):
    return type(v) in (int,float) and math.isfinite(v)


def request_error(request):
    if not isinstance(request,dict) or set(request) != {'request_id','kind','payload'}:
        return 'MALFORMED'
    try:
        identifier(request['request_id'],'request_id')
    except ValueError:
        return 'INVALID_ID'
    kind=request['kind']
    if not isinstance(kind,str) or kind not in KINDS:
        return 'UNKNOWN_ACTION'
    payload=request['payload']
    if not isinstance(payload,dict):
        return 'MALFORMED'
    try:
        if kind in ('turn','move'):
            if set(payload) != {'x','z'} or not all(_is_number(payload[k]) for k in ('x','z')):
                return 'MALFORMED'
            if kind == 'turn' and payload['x'] == payload['z'] == 0:
                return 'MALFORMED'
        elif kind == 'select_item':
            if set(payload) != {'item'} or payload['item'] not in ('iron','wool','wooden_sword','iron_sword','shears'):
                return 'MALFORMED'
        elif kind == 'attack':
            if set(payload) != {'player_id','life_index'}:
                return 'MALFORMED'
            identifier(payload['player_id'],'player_id');integer(payload['life_index'],'life_index',1)
        elif kind in ('break_block','place_block'):
            expected={'x','z','layer'} | ({'instance_id'} if kind=='break_block' else set())
            if set(payload) != expected or payload['layer'] not in ('bridge','wall'):
                return 'MALFORMED'
            for key in ('x','z'):
                if type(payload[key]) is not int or not -MAX_SAFE_INTEGER <= payload[key] <= MAX_SAFE_INTEGER:
                    return 'MALFORMED'
            if kind=='break_block':
                identifier(payload['instance_id'],'instance_id')
        elif kind == 'break_bed':
            if set(payload) != {'team_id'}:
                return 'MALFORMED'
            identifier(payload['team_id'],'team_id')
        elif kind == 'cancel':
            if set(payload) != {'channel'} or payload['channel'] not in ('movement','interaction'):
                return 'MALFORMED'
        elif kind == 'buy':
            if set(payload) != {'product'} or payload['product'] not in ('wool','iron_sword','armor_1'):
                return 'MALFORMED'
        elif kind == 'drop_resource':
            if set(payload) != {'resource','quantity'} or payload['resource'] != 'iron':
                return 'MALFORMED'
            integer(payload['quantity'],'quantity',1)
        _json(request)
    except (ValueError,TypeError,OverflowError):
        return 'MALFORMED'
    return None


def group(request):
    return request['payload']['channel'] if request['kind']=='cancel' else GROUPS[request['kind']]


def fingerprint(packet,request):
    value={'match_id':packet['match_id'],'player_id':packet['player_id'],
           'decision_round_id':packet['decision_round_id'],'observed_tick':packet['observed_tick'],
           'life_index':packet['life_index'],'request':request}
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=True)


def _decode_request_fingerprint(encoded):
    """Validate the immutable encoding and extract its context-free bindings."""
    try:
        raw=json.loads(encoded)
        if json.dumps(raw,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=True)!=encoded:
            raise ValueError('Noncanonical fingerprint')
        bindings=(raw['player_id'],raw['match_id'],raw['decision_round_id'],raw['request']['request_id'])
        if any(type(value) is not str for value in bindings):
            raise ValueError('Invalid fingerprint bindings')
        observed=integer(raw['observed_tick'],'observed_tick')
        life=integer(raw['life_index'],'life_index',1)
        return (*bindings,observed,life)
    except (ValueError,TypeError,KeyError) as error:
        raise ValueError('Invalid request fingerprint') from error


def _inspect_request_fingerprint(encoded):
    """Cache bounded immutable metadata, never the mutable request object."""
    if type(encoded) is not str or len(encoded)>_FINGERPRINT_CACHE_MAX_CHARS:
        return _decode_request_fingerprint(encoded)
    cached=_fingerprint_cache.get(encoded)
    if cached is not None: return cached[0]
    result=_decode_request_fingerprint(encoded)
    with _fingerprint_cache_lock:
        if len(_fingerprint_cache)<_FINGERPRINT_CACHE_MAX_ENTRIES:
            _fingerprint_cache.setdefault(encoded,(result,None,None,None))
    return result


def _remember_checked_request(encoded, bindings, request, check):
    if len(encoded)>_FINGERPRINT_CACHE_MAX_CHARS:
        return
    proof = (bindings,check,request['kind'],tuple(request['payload'].items()))
    with _fingerprint_cache_lock:
        if len(_fingerprint_cache)<_FINGERPRINT_CACHE_MAX_ENTRIES or encoded in _fingerprint_cache:
            _fingerprint_cache[encoded] = proof


def _checked_pending(encoded, item, check):
    """Borrow syntax only when exact scalar types agree with the original."""
    proof = _fingerprint_cache.get(encoded) if type(encoded) is str else None
    payload = item['payload']
    if (proof is None or proof[1] is not check or type(item['kind']) is not str or
            item['kind'] != proof[2] or type(payload) is not dict or len(payload) != len(proof[3]) or
            any(type(key) is not str for key in payload)):
        return None
    for key,expected in proof[3]:
        if key not in payload:
            return None
        value = payload[key]
        if type(value) is not type(expected) or value != expected:
            return None
    return proof[0]


def result(request_id,round_id,status,reason,*,tick=None,action_id=None):
    return {'request_id':request_id,'decision_round_id':round_id,'status':status,'reason':reason,
            'processed_tick':tick,'action_id':action_id}


def packet_error(reason,round_id=None):
    return {'reason':reason,'decision_round_id':round_id}


def _definitely_oversized_json(value,max_bytes):
    """Prove a JSON encoding exceeds a limit without building the encoding.

    Every exact built-in container contributes at least its two delimiters;
    an exact string contributes at least one UTF-8 byte per character and two
    quotes. Other values contribute one byte. Punctuation and escaping are
    deliberately omitted, so an inconclusive result requires exact encoding.
    Iterators make the traversal bounded by the byte limit even for cycles.
    """
    remaining=max_bytes
    stack=[iter((value,))]
    while stack:
        try: item=next(stack[-1])
        except StopIteration:
            stack.pop()
            continue
        kind=type(item)
        if kind is str:
            remaining-=len(item)+2
        elif kind is dict:
            remaining-=2
            stack.append(chain.from_iterable(item.items()))
        elif kind in (list,tuple):
            remaining-=2
            stack.append(iter(item))
        else:
            remaining-=1
        if remaining<0: return True
    return False


def validate_envelope(packet, *, match_id, players, max_bytes, max_requests=None):
    if not isinstance(packet,dict) or set(packet) != FIELDS:
        return 'MALFORMED'
    if max_requests is not None and isinstance(packet.get('requests'),list) and len(packet['requests'])>max_requests:
        return 'MALFORMED'
    preflight = json_preflight(packet,max_bytes) if max_requests is not None else JsonPreflight.FALLBACK
    if preflight is JsonPreflight.OVERSIZE:
        return 'MALFORMED'
    size = json_utf8_size(packet) if preflight is JsonPreflight.ENCODE else None
    if size is None:
        if preflight is JsonPreflight.FALLBACK and _definitely_oversized_json(packet,max_bytes):
            return 'MALFORMED'
        try:
            size=len(json.dumps(packet,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=True).encode('utf-8'))
        except (TypeError,ValueError,UnicodeError,OverflowError,RecursionError):
            return 'MALFORMED'
    if size > max_bytes:
        return 'MALFORMED'
    if type(packet['protocol_version']) is not int or packet['protocol_version'] != 1:
        return 'UNSUPPORTED_PROTOCOL'
    try:
        identifier(packet['match_id'],'match_id')
        identifier(packet['player_id'],'player_id')
        identifier(packet['decision_round_id'],'decision_round_id')
        integer(packet['observed_tick'],'observed_tick')
        integer(packet['life_index'],'life_index',1)
    except ValueError:
        return 'MALFORMED'
    if packet['match_id'] != match_id or packet['player_id'] not in players:
        return 'INVALID_BINDING'
    if not isinstance(packet['requests'],list):
        return 'MALFORMED'
    return None


def _validate_round_history(history, previous):
    if history is previous:
        charge_visits('request_round_history_checks',len(history),since=3)
        return
    if previous is not None and len(history) >= 32:
        compare = owned_json_object_changes()
        changes = None if compare is None else compare(history, previous)
        if changes is not None:
            try:
                for round_id,tick in changes.items():
                    identifier(round_id,'round id')
                    integer(tick,'round tick')
            except ValueError:
                # Walk in the original order to report the first invalid or
                # over-budget row and its exact work on a failed candidate.
                pass
            else:
                charge_visits('request_round_history_checks',len(history),since=3)
                return
    for round_id,tick in counted(history.items(),'request_round_history_checks',since=3):
        identifier(round_id,'round id')
        integer(tick,'round tick')


_EXECUTION_REQUEST_FIELDS = ('round','round_history','request_records','pending_requests',
                             'action_outcomes','packet_errors')


def _reuse_request_checks(execution, tick, budget, previous):
    old, accepted = previous
    for key in _EXECUTION_REQUEST_FIELDS:
        if execution[key] is not old[key]:
            return None
    current = execution['round']
    if current is not None and current['observed_tick'] > tick:
        return None

    # Geometry accounting and checks whose inputs can change independently
    # of these ledgers still run in their original order.
    charge_visits('request_round_history_checks',len(execution['round_history']),since=3)
    total = sum(map(len, execution['request_records'].values()))
    charge_visits('request_record_checks',total,since=3)
    if len(execution['seen_messages']) + total > budget['seen_messages_and_requests']:
        raise ValueError('Message/request ledger budget exceeded')
    pending = execution['pending_requests']
    if pending:
        cursor = execution['cursor']
        target = cursor['tick'],cursor['phase']
        for visits,item in enumerate(pending,1):
            if (item['tick'],item['phase']) < target:
                charge_visits('pending_request_checks',visits,since=3)
                raise ValueError('Pending request is behind phase cursor')
        charge_visits('pending_request_checks',len(pending),since=3)
    charge_visits('accepted_request_checks',total,since=3)
    return accepted


def _validate_request_record(rid, entry, pid, match, shape, action_spec):
    identifier(rid,'request id')
    if not isinstance(entry,dict) or set(entry) != {'fingerprint','result'} or not isinstance(entry['fingerprint'],str):
        raise ValueError('Invalid request record')
    value=entry['result']
    if not isinstance(value,dict) or set(value) != {'request_id','decision_round_id','status','reason','processed_tick','action_id'}:
        raise ValueError('Invalid request result')
    if value['request_id'] != rid or value['status'] not in ('accepted','rejected','applied','failed'):
        raise ValueError('Request identity/status mismatch')
    identifier(value['decision_round_id'],'round id');identifier(value['reason'],'reason')
    if value['processed_tick'] is not None:
        integer(value['processed_tick'],'processed_tick')
    if value['action_id'] is not None:
        identifier(value['action_id'],'action_id')
    if value['status'] in ('accepted','rejected') and value['processed_tick'] is not None:
        raise ValueError('Unprocessed request has a tick')
    if value['status'] in ('applied','failed') and value['processed_tick'] is None:
        raise ValueError('Processed request is missing its tick')
    player_id,match_id,round_id,request_id,_,_=_inspect_request_fingerprint(entry['fingerprint'])
    if (player_id != pid or match_id != match or request_id != rid or
            round_id != value['decision_round_id']):
        raise ValueError('Invalid request fingerprint')
    if shape is not None and value['status']!='rejected' and (
            action_spec is None or action_spec.accepted_shape_error(entry['fingerprint'],shape)):
        raise ValueError('Accepted request exceeds L2 input shape limits')
    return value['status']=='accepted'


def _changed_request_records(by_id, old_rows, old_ready, pid, match, shape, action_spec):
    compare = owned_json_object_changes()
    if compare is None:
        return None
    changes = compare(by_id, old_rows)
    if changes is None:
        return None
    # Prior accepted IDs with replaced rows must be proved again. Membership
    # in this tuple is private to the pending consistency verification.
    ready = [rid for rid in old_ready if rid not in changes]
    try:
        for rid,entry in changes.items():
            if _validate_request_record(rid,entry,pid,match,shape,action_spec):
                ready.append(rid)
    except (ValueError, TypeError, KeyError):
        return None
    return tuple(ready)


def validate_execution_requests(execution, state, profile, *, action_spec=None, budget=None, _previous=None):
    """Check the recoverable external ledger and pending input, not policy visibility."""
    budget = profile['budget'] if budget is None else budget
    if _previous is not None:
        reused = _reuse_request_checks(execution,state['tick'],budget,_previous)
        if reused is not None:
            return reused
    request_check = request_error if action_spec is None else action_spec.request_error
    request_group = group if action_spec is None else action_spec.group
    phases = PHASE if action_spec is None else action_spec.PHASE
    players=state['players']
    records=execution['request_records']
    pending=execution['pending_requests']
    outcomes=execution['action_outcomes']
    errors=execution['packet_errors']
    history=execution['round_history']
    if not all(isinstance(x,dict) for x in (records,outcomes,errors,history)):
        raise ValueError('Invalid request ledgers')
    if any(k not in players for k in records.keys() | outcomes.keys() | errors.keys()):
        raise ValueError('Unknown player in request ledgers')
    old,old_accepted=({}, {}) if _previous is None else _previous
    _validate_round_history(history, old.get('round_history'))
    current=execution['round']
    if current is not None:
        if not isinstance(current,dict) or set(current) != {'id','observed_tick','sealed','submitted'}:
            raise ValueError('Invalid decision round')
        identifier(current['id'],'round id');integer(current['observed_tick'],'observed_tick')
        if type(current['sealed']) is not bool or not isinstance(current['submitted'],list):
            raise ValueError('Invalid round state')
        if history.get(current['id']) != current['observed_tick'] or current['observed_tick'] > state['tick']:
            raise ValueError('Round history mismatch')
        if len(set(current['submitted'])) != len(current['submitted']) or any(p not in players for p in current['submitted']):
            raise ValueError('Invalid round participants')
    total=0; accepted={}
    shape=budget.get('input_shape_limits')
    old_records=old.get('request_records',{})
    for pid,by_id in records.items():
        if not isinstance(by_id,dict):
            raise ValueError('Invalid request records')
        old_rows=old_records.get(pid,{})
        total+=len(by_id)
        if by_id is old_rows:
            charge_visits('request_record_checks',len(by_id),since=3)
            accepted[pid]=old_accepted[pid]
            continue
        if len(old_rows) >= 16 and len(by_id) >= len(old_rows) and geometry_budget_allows(len(by_id),since=3):
            changed = _changed_request_records(by_id,old_rows,old_accepted[pid],pid,state['match_id'],shape,action_spec)
            if changed is not None:
                charge_visits('request_record_checks',len(by_id),since=3)
                accepted[pid]=changed
                continue
        ready=[]
        for rid,entry in counted(by_id.items(),'request_record_checks',since=3):
            if rid in old_rows and entry is old_rows[rid]:
                if entry['result']['status']=='accepted':ready.append(rid)
                continue
            if _validate_request_record(rid,entry,pid,state['match_id'],shape,action_spec):
                ready.append(rid)
        accepted[pid]=tuple(ready)
    if len(execution['seen_messages']) + total > budget['seen_messages_and_requests']:
        raise ValueError('Message/request ledger budget exceeded')
    pending_keys=set()
    prior_pending = pending is old.get('pending_requests')
    cursor = execution['cursor'] if pending else None
    for item in counted(pending,'pending_request_checks',since=3):
        if prior_pending:
            pid,rid = item['player_id'],item['request_id']
            if records.get(pid,{}).get(rid) is old_records[pid][rid]:
                if (item['tick'],item['phase']) < (cursor['tick'],cursor['phase']):
                    raise ValueError('Pending request is behind phase cursor')
                pending_keys.add((pid,rid))
                continue
        if not isinstance(item,dict) or set(item) != {'player_id','request_id','kind','payload','group','phase','tick','life_index','decision_round_id'}:
            raise ValueError('Invalid pending request')
        pid,rid=item['player_id'],item['request_id']
        key=(pid,rid)
        if key in pending_keys or pid not in records or rid not in records[pid]:
            raise ValueError('Pending request identity invalid')
        pending_keys.add(key)
        entry = records[pid][rid]
        if entry['result']['status'] != 'accepted':
            raise ValueError('Pending request not accepted/valid')
        checked = _checked_pending(entry['fingerprint'],item,request_check)
        if checked is None:
            request = {'request_id':rid,'kind':item['kind'],'payload':item['payload']}
            if request_check(request) is not None:
                raise ValueError('Pending request not accepted/valid')
            raw = json.loads(entry['fingerprint'])
            if raw['request'] != request:
                raise ValueError('Pending request differs from accepted content')
            round_id,observed,life = raw['decision_round_id'],raw['observed_tick'],raw['life_index']
        else:
            _,_,round_id,_,observed,life = checked
        if life != item['life_index'] or observed+1 != item['tick'] or round_id != item['decision_round_id']:
            raise ValueError('Pending request differs from accepted content')
        if item['group'] != request_group({'kind':item['kind'],'payload':item['payload']}) or item['phase'] != phases[item['group']]:
            raise ValueError('Pending request phase/group mismatch')
        integer(item['tick'],'request tick',1);integer(item['life_index'],'life_index',1)
        if (item['tick'],item['phase']) < (cursor['tick'],cursor['phase']):
            raise ValueError('Pending request is behind phase cursor')
    for pid,by_id in records.items():
        if _previous is not None and all((pid,rid) in pending_keys for rid in accepted[pid]):
            charge_visits('accepted_request_checks',len(by_id),since=3)
            continue
        for rid,entry in counted(by_id.items(),'accepted_request_checks',since=3):
            if entry['result']['status']=='accepted' and (pid,rid) not in pending_keys:
                raise ValueError('Accepted request is missing from pending queue')
    for mapping in (outcomes,errors):
        if any(not isinstance(v,list) for v in mapping.values()):
            raise ValueError('Invalid feedback arrays')
    return accepted
