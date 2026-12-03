"""Round intake at an already published tick boundary."""
from collections import Counter, defaultdict
from copy import deepcopy

from . import l2_actions
from .actions import (ORDER, PHASE, _remember_checked_request, fingerprint, group, packet_error,
                      request_error, result, validate_envelope)
from bedwars_arena.core.time import identifier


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
