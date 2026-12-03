"""Round intake at an already published tick boundary."""
from collections import Counter, defaultdict
from copy import deepcopy
from functools import lru_cache
import json

from . import l2_actions
from .actions import (FIELDS, ORDER, PHASE, _remember_checked_request, fingerprint, group, packet_error,
                      request_error, result, validate_envelope)
from bedwars_arena.core.time import MAX_SAFE_INTEGER, identifier


def _copy_execution_for_player(execution,pid,*,has_requests):
    """Copy fields this receiver can change, for engine-owned L2 staging only."""
    candidate=execution.copy()
    if has_requests or pid not in execution['request_records']:
        candidate['request_records']=execution['request_records'].copy()
        if pid in candidate['request_records']:
            candidate['request_records'][pid]=candidate['request_records'][pid].copy()
    candidate['pending_requests']=list(execution['pending_requests'])
    candidate['round']=deepcopy(execution['round'])
    candidate['packet_errors']=execution['packet_errors'].copy()
    if pid in candidate['packet_errors']:
        candidate['packet_errors'][pid]=list(candidate['packet_errors'][pid])
    return candidate


def _submit_empty_round_packet(state, packet, roster_order):
    """Fill an eligible seat without copying ledgers and queues it cannot edit."""
    execution = state['execution']
    current = execution['round']
    pid = packet['player_id']
    if (type(pid) is not str or type(packet['decision_round_id']) is not str or
            current is None or current['id'] != packet['decision_round_id'] or
            current['sealed'] or pid in current['submitted'] or
            packet['observed_tick'] != current['observed_tick'] or packet['observed_tick'] != state['tick'] or
            execution['pending_deaths']):
        return None
    player = state['players'][pid]
    if player['life']['kind'] != 'alive' or player['life_index'] != packet['life_index']:
        return None
    submitted = sorted([*current['submitted'], pid],key=roster_order.__getitem__)
    candidate = {**execution,'round':{**current,'submitted':submitted}}
    if pid not in execution['request_records']:
        candidate['request_records'] = {**execution['request_records'],pid:{}}
    return {**state,'execution':candidate}


def receive(state,definitions,packet,*,action_spec=None,max_bytes=None,shape_limits=None,
            _share_unmodified=False,_roster_order=None):
    if shape_limits is not None and not callable(getattr(action_spec,'shape_error',None)):
        raise ValueError('Input shape limits require an action shape validator')
    check_request=request_error if action_spec is None else action_spec.request_error
    request_group=group if action_spec is None else action_spec.group
    phases=PHASE if action_spec is None else action_spec.PHASE
    order=ORDER if action_spec is None else action_spec.ORDER
    if max_bytes is None:max_bytes=definitions.profile.data['budget']['input_bytes_per_player_per_round']
    issue=validate_envelope(packet,match_id=state['match_id'],players=state['players'],
                            max_bytes=max_bytes,
                            max_requests=None if shape_limits is None else shape_limits['requests_per_packet'])
    if issue:
        return state, {'request_results':[], 'packet_errors':[packet_error(issue)]}
    if (_share_unmodified and _roster_order is not None and type(packet) is dict and
            type(packet['requests']) is list and not packet['requests']):
        candidate = _submit_empty_round_packet(state,packet,_roster_order)
        if candidate is not None:
            return candidate, {'request_results':[], 'packet_errors':[]}
    pid=packet['player_id']
    candidate=state.copy()
    candidate['execution']=(_copy_execution_for_player(state['execution'],pid,has_requests=bool(packet['requests']))
                            if _share_unmodified
                            else deepcopy(state['execution']))
    execution=candidate['execution']
    round_id=packet['decision_round_id']
    ledger=execution['request_records'].setdefault(pid,{})
    reply=[];errors=[];new=defaultdict(list)
    for request in packet['requests']:
        if not isinstance(request,dict):
            errors.append(packet_error('MALFORMED',round_id));continue
        rid=request.get('request_id')
        try:
            identifier(rid,'request_id')
        except ValueError:
            errors.append(packet_error('MALFORMED',round_id));continue
        try:
            sig=fingerprint(packet,request)
        except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
            errors.append(packet_error('MALFORMED',round_id));continue
        if rid in ledger:
            if ledger[rid]['fingerprint']==sig:
                reply.append(deepcopy(ledger[rid]['result']))
            else:
                reply.append(result(rid,round_id,'rejected','DUPLICATE_ID_CONFLICT'))
        else:
            new[rid].append((sig,request))
    current=execution['round']
    closed=(current is None or current['id']!=round_id or current['sealed'] or
            pid in current['submitted'])
    stale=(current is not None and (packet['observed_tick']!=current['observed_tick'] or
                                   packet['observed_tick']!=state['tick']))
    player=state['players'][pid]
    binding=(player['life']['kind']=='alive' and player['life_index']==packet['life_index'] and
             not any(d['player_id']==pid and d['life_index']==packet['life_index'] for d in execution['pending_deaths']))
    if (new or not packet['requests']) and (closed or stale or not binding):
        reason='STALE_OBSERVATION' if stale and not closed else 'ROUND_CLOSED' if closed else 'INVALID_BINDING'
        errors.append(packet_error(reason,round_id))
        if reason != 'INVALID_BINDING':
            for rid,items in sorted(new.items()):
                sigs=sorted({sig for sig,_ in items})
                item_reason='DUPLICATE_ID_CONFLICT' if len(sigs)>1 else reason
                entry=result(rid,round_id,'rejected',item_reason)
                ledger[rid]={'fingerprint':sigs[0],'result':entry}
                reply.append(deepcopy(entry))
            if new:
                return candidate, {'request_results':sorted(reply,key=lambda x:x['request_id']), 'packet_errors':errors}
        # An invalid common binding rejects the packet as a whole.
        return state, {'request_results':reply,'packet_errors':errors}
    staged=[]
    for rid,items in sorted(new.items()):
        signatures=sorted({sig for sig,_ in items})
        if len(signatures)>1:
            sig=signatures[0]
            entry=result(rid,round_id,'rejected','DUPLICATE_ID_CONFLICT')
            ledger[rid]={'fingerprint':sig,'result':entry}
            reply.append(deepcopy(entry))
            continue
        sig,request=items[0]
        if action_spec is l2_actions and shape_limits is not None and type(packet) is dict:
            checked = l2_actions._check_flat_input(request,sig,shape_limits)
        else:
            checked = None
        if checked is None:
            reason=(None if shape_limits is None else action_spec.shape_error(request,shape_limits)) or check_request(request)
        else:
            reason, metrics, bindings = checked
            if reason is None:
                _remember_checked_request(sig,bindings,request,check_request)
                l2_actions._remember_accepted_shape(sig,(True,metrics))
        if reason:
            entry=result(rid,round_id,'rejected',reason)
            ledger[rid]={'fingerprint':sig,'result':entry}
            reply.append(deepcopy(entry))
        else:
            staged.append((rid,sig,request,request_group(request)))
    counts=Counter(item[3] for item in staged)
    for rid,sig,request,request_group in staged:
        if counts[request_group]>1:
            reason='CHANNEL_CONFLICT' if request_group in ('movement','interaction') else 'GROUP_LIMIT'
            entry=result(rid,round_id,'rejected',reason)
        else:
            entry=result(rid,round_id,'accepted','OK')
            execution['pending_requests'].append({'player_id':pid,'request_id':rid,
                'kind':request['kind'],'payload':deepcopy(request['payload']),'group':request_group,
                'phase':phases[request_group],'tick':packet['observed_tick']+1,
                'life_index':packet['life_index'],'decision_round_id':round_id})
        ledger[rid]={'fingerprint':sig,'result':entry}
        reply.append(deepcopy(entry))
    roster_order=(_roster_order if _roster_order is not None else
                  {p['player_id']:i for i,p in enumerate(definitions.scenario.data['players'])})
    if not closed and not stale and binding and pid not in current['submitted']:
        current['submitted'].append(pid)
        current['submitted'].sort(key=roster_order.__getitem__)
    if errors:
        execution['packet_errors'].setdefault(pid,[]).extend(deepcopy(errors))
    execution['pending_requests'].sort(key=lambda item:(item['tick'],item['phase'],order[item['group']],
                                                       roster_order[item['player_id']],item['request_id']))
    if candidate == state:
        candidate = state
    return candidate, {'request_results':sorted(reply,key=lambda x:x['request_id']), 'packet_errors':errors}


_FLAT_REQUEST_FIELDS = {'request_id', 'kind', 'payload'}
_FLAT_SCALARS = (str, int, float, bool, type(None))
_PACKET_REQUESTS = ',"protocol_version":1,"requests":['
_COMPACT_JSON = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                                 allow_nan=False).encode
_encoded_player_id = lru_cache(maxsize=128)(_COMPACT_JSON)


def _flat_request(request, shape_limits, string_cap, remaining):
    if type(request) is not dict or len(request) != len(_FLAT_REQUEST_FIELDS):
        return None
    request = request.copy()
    if (any(type(key) is not str for key in request) or request.keys() != _FLAT_REQUEST_FIELDS
            or type(request['request_id']) is not str or type(request['kind']) is not str
            or len(request['request_id']) > remaining or len(request['kind']) > remaining):
        return None
    payload = request['payload']
    if type(payload) is not dict or len(payload) > min(shape_limits['container_items'], remaining // 4):
        return None
    payload = payload.copy()
    request['payload'] = payload
    max_string = 0
    string_cap = min(string_cap, remaining)
    for key, value in payload.items():
        if (type(key) is not str or len(key) > string_cap
                or type(value) not in _FLAT_SCALARS):
            return None
        if type(value) is int and not -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
            return None
        max_string = max(max_string, len(key.encode('utf-8')))
        if type(value) is str:
            if len(value) > string_cap:
                return None
            max_string = max(max_string, len(value.encode('utf-8')))
    if l2_actions.request_error(request, _checked_json=True) is not None:
        return None
    encoded = _COMPACT_JSON(request)
    size = len(encoded.encode('utf-8'))
    metrics = (1, len(payload), max_string, size)
    if size > remaining or l2_actions._shape_exceeds(metrics, shape_limits):
        return None
    return request, encoded, size, metrics


def receive_flat_batch(state, packets, *, max_bytes, shape_limits, roster_order):
    """Stage a batch of fresh flat L2 requests, deferring all unusual input."""
    if (type(packets) is not list or not packets or shape_limits is None
            or l2_actions.request_error is not l2_actions._REQUEST_CHECK
            or l2_actions.shape_error is not l2_actions._SHAPE_CHECK):
        return None
    execution = state['execution']
    current = execution['round']
    if (current is None or current['sealed'] or execution['pending_deaths']
            or current['observed_tick'] != state['tick']):
        return None
    records = execution['request_records']
    observed = state['tick']
    round_id = current['id']
    match_id = state['match_id']
    if type(round_id) is not str or type(match_id) is not str:
        return None
    submitted = set(current['submitted'])
    prepared = []
    max_requests = shape_limits['requests_per_packet']
    string_cap = min(max_bytes, shape_limits['string_utf8_bytes'])
    try:
        prefix_round = f'{{"decision_round_id":{_COMPACT_JSON(round_id)},"life_index":'
        prefix_match = f',"match_id":{_COMPACT_JSON(match_id)},"observed_tick":{observed},"player_id":'
        for packet in packets:
            if type(packet) is not dict or len(packet) != len(FIELDS):
                return None
            packet = packet.copy()
            if any(type(key) is not str for key in packet) or packet.keys() != FIELDS:
                return None
            pid = packet['player_id']
            if (type(pid) is not str or pid in submitted or pid not in state['players']
                    or type(packet['match_id']) is not str or packet['match_id'] != match_id
                    or type(packet['decision_round_id']) is not str or packet['decision_round_id'] != round_id
                    or type(packet['observed_tick']) is not int or packet['observed_tick'] != observed
                    or type(packet['protocol_version']) is not int or packet['protocol_version'] != 1
                    or type(packet['life_index']) is not int):
                return None
            player = state['players'][pid]
            if player['life']['kind'] != 'alive' or packet['life_index'] != player['life_index']:
                return None
            requests = packet['requests']
            if type(requests) is not list or len(requests) > max_requests:
                return None
            requests = requests.copy()
            if len(requests) > max_requests:
                return None
            prefix = f'{prefix_round}{packet["life_index"]}{prefix_match}{_encoded_player_id(pid)}'
            size = len(prefix.encode('utf-8')) + len(_PACKET_REQUESTS) + 2
            if size > max_bytes:
                return None
            rows = {}
            groups = set()
            previous = records.get(pid)
            for request in requests:
                # Include the comma before each request after the first so
                # even the speculative encoding is bounded by the envelope.
                size += bool(rows)
                checked = _flat_request(request,shape_limits,string_cap,max_bytes-size)
                if checked is None:
                    return None
                detached, encoded, request_size, metrics = checked
                rid = detached['request_id']
                channel = l2_actions.group(detached)
                if rid in rows or (previous is not None and rid in previous) or channel in groups:
                    return None
                rows[rid] = detached, encoded, metrics, channel
                groups.add(channel)
                size += request_size
            submitted.add(pid)
            prepared.append((pid, packet['life_index'], prefix, rows))
    except (RuntimeError, KeyError, TypeError, ValueError, OverflowError):
        return None

    updates = None
    pending = None
    replies = []
    for pid, life, prefix, rows in prepared:
        old = records.get(pid)
        if rows or old is None:
            if updates is None:
                updates = records.copy()
            updates[pid] = ledger = {} if old is None else old.copy()
        accepted = []
        for rid, (request, encoded, metrics, channel) in sorted(rows.items()):
            signature = f'{prefix},"request":{encoded}}}'
            bindings = (pid, match_id, round_id, rid, observed, life)
            _remember_checked_request(signature, bindings, request, l2_actions.request_error)
            l2_actions._remember_accepted_shape(signature, (True, metrics))
            entry = result(rid, round_id, 'accepted', 'OK')
            ledger[rid] = {'fingerprint': signature, 'result': entry}
            accepted.append(entry.copy())
            if pending is None:
                pending = execution['pending_requests'].copy()
            pending.append({'player_id': pid, 'request_id': rid, 'kind': request['kind'],
                            'payload': request['payload'], 'group': channel, 'phase': l2_actions.PHASE[channel],
                            'tick': observed + 1, 'life_index': life, 'decision_round_id': round_id})
        replies.append({'request_results': accepted, 'packet_errors': []})

    candidate = {**execution, 'round': {**current, 'submitted': sorted(submitted, key=roster_order.__getitem__)}}
    if updates is not None:
        candidate['request_records'] = updates
    if pending is not None:
        pending.sort(key=lambda row: (row['tick'], row['phase'], l2_actions.ORDER[row['group']],
                                      roster_order[row['player_id']], row['request_id']))
        candidate['pending_requests'] = pending
    return {**state, 'execution': candidate}, replies
