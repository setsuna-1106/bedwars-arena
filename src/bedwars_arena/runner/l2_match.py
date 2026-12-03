"""Four-team L2 episode orchestration over authorized match boundaries.

External policies receive detached player projections. Soft timeouts are
measured after a callback returns; in-process policies share the interpreter.
"""
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from bedwars_arena.agents.l2_scripts import _stock_observation_reader
from bedwars_arena.core._l2_data_native import (JsonPreflight, copy_l2_json, copy_l2_projection,
                                              encode_projection_cells, json_preflight,
                                              owned_json_object_changes, owned_projection_batch_encoder,
                                              owned_snapshot_encoder,
                                              owned_visible_object_encoder)
from bedwars_arena.core.time import MAX_SAFE_INTEGER, identifier, integer
from bedwars_arena.core.l2_capacity import _captured_json_size, _chunked_json_size, _json_exceeds_limit
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world import WorldFault
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.interfaces.actions import _definitely_oversized_json, validate_envelope
from bedwars_arena.replay.record import canonical, encode_packet
from .match import _json_safe
from .l2_input_quota import L2InputQuota


def _hash(value):
    return sha256(canonical(value)).hexdigest()


@lru_cache(maxsize=64)
def _object_key(name):
    return canonical(name)+b':'


_encode_json_text = json.JSONEncoder(ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode


def _encoded_field(value):
    return _encode_json_text(value).encode('utf-8')


_FRAME_FIELDS = frozenset(('definitions', 'static_map', 'rules', 'visible_cells'))
_PROJECTION_HEAD = ('accessible_chests','action_mask','action_required','decision_round_id','definitions',
                    'feedback','match_id','observed_tick','own_team','protocol_version','rules',
                    'self_player_id','static_map')
_PROJECTION_TAIL = ('team_id','teammates','teams','visible_cells','visible_enemies','visible_objects','world_result')
_PROJECTION_FIELDS = frozenset(_PROJECTION_HEAD + _PROJECTION_TAIL)
_EMPTY_FEEDBACK = {'action_outcomes': [], 'hit_events': [], 'packet_errors': [],
                   'request_results': [], 'trap_alarms': []}
_EMPTY_FEEDBACK_BYTES = canonical(_EMPTY_FEEDBACK)


class _VisibleCellEncoding:
    """Keep the encoded bytes of the map's immutable projected cell rows."""

    def __init__(self):
        self._rows = {}

    def record(self, cells):
        try:
            parts = [self._rows[id(row)][1] for row in cells]
        except KeyError:
            if len(self._rows) + len(cells) > 14_400:
                self._rows.clear()
            parts = []
            for row in cells:
                identity = id(row)
                proof = self._rows.get(identity)
                if proof is None:
                    proof = row, _encoded_field(row)
                    self._rows[identity] = proof
                parts.append(proof[1])
        return b'[' + b','.join(parts) + b']'


def _projection_hashes(projections, previous_fields=None, *, cells_encoding=None, encode_objects=None):
    """Hash canonical objects, sharing encodings of the frame's immutable fields."""
    encoded={}
    hashes={}
    current_fields={}
    tails={}

    def field(name,value,pid):
        identity=id(value)
        data=encoded.get(identity)
        if data is None:
            previous=None if previous_fields is None else previous_fields.get(identity)
            if previous is not None:
                data=previous[1]
            elif name=='visible_cells':
                data=(encode_projection_cells(value) if cells_encoding is None else
                      cells_encoding.record(value))
            elif cells_encoding is not None:
                if name=='action_mask' and previous_fields is not None:
                    # The built-in mask contains only strings, booleans, integers,
                    # and null, so exact field equality also preserves its bytes.
                    prior_mask=previous_fields.get((pid,name))
                    if prior_mask is not None and value==prior_mask[0]:
                        data=prior_mask[1]
                elif name=='feedback' and value==_EMPTY_FEEDBACK:
                    data=_EMPTY_FEEDBACK_BYTES
                elif type(value) is list and not value:
                    data=b'[]'
                elif value is None:
                    data=b'null'
                elif name=='visible_objects' and encode_objects is not None:
                    data=encode_objects(value)
            data=encoded[identity]=_encoded_field(value) if data is None else data
        if previous_fields is not None and name in _FRAME_FIELDS:
            current_fields[identity]=value,data
        if previous_fields is not None and cells_encoding is not None and name=='action_mask':
            current_fields[(pid,name)]=value,data
        return data

    for pid,observation in projections.items():
        if cells_encoding is not None and type(observation) is dict and observation.keys()==_PROJECTION_FIELDS:
            parts=[b'{']
            for name in _PROJECTION_HEAD:
                parts.extend((_object_key(name),field(name,observation[name],pid),b','))
            digest=sha256(b''.join(parts))
            # These final fields are shared by every member of a team. Keep
            # their bytes in one chunk for all three independent SHA digests.
            tail_key=tuple(id(observation[name]) for name in _PROJECTION_TAIL)
            tail=tails.get(tail_key)
            if tail is None:
                parts=[]
                for name in _PROJECTION_TAIL:
                    parts.extend((_object_key(name),field(name,observation[name],pid),b','))
                parts[-1]=b'}'
                tail=tails[tail_key]=b''.join(parts)
            digest.update(tail)
            hashes[pid]=digest.hexdigest()
            continue
        parts=[b'{']
        for name,value in sorted(observation.items()):
            parts.extend((_object_key(name),field(name,value,pid),b','))
        if len(parts)>1:
            parts[-1]=b'}'
        else:
            parts.append(b'}')
        hashes[pid]=sha256(b''.join(parts)).hexdigest()
    if previous_fields is not None:
        previous_fields.clear()
        previous_fields.update(current_fields)
    return hashes


_SNAPSHOT_ENCODING_LIMIT = 4 * 1024 * 1024


class _LedgerEncoding:
    """Keep canonical field bytes for exact immutable entries of one ledger."""

    def __init__(self, source, order, parts, encoded):
        self.source = source
        self.order = order
        self.parts = parts
        self.encoded = encoded

    @classmethod
    def record(cls, source, previous, compare):
        changed = None if previous is None else compare(source, previous.source)
        if changed is None:
            parts = {}
            changed = source
            size = 2 + max(0, len(source) - 1)
        else:
            parts = previous.parts.copy()
            size = len(previous.encoded) + len(source) - len(previous.source)
        replaced = False
        for key, entry in changed.items():
            old = parts.get(key)
            if old is not None:
                replaced = True
                size -= len(old)
            if changed is source and previous is not None and previous.source.get(key) is entry:
                part = previous.parts.get(key)
            else:
                part = None
            if part is None:
                # Preserve the bounded encoding fallback for unusual or large data.
                if type(entry) is str and len(entry) > 32768:
                    return None
                if type(entry) is dict and json_preflight(entry, 2**63-1) is not JsonPreflight.ENCODE:
                    return None
                part = _object_key(key) + _encoded_field(entry)
            size += len(part)
            if size > _SNAPSHOT_ENCODING_LIMIT:
                return None
            parts[key] = part
        if previous is not None and changed is not source and not replaced:
            added = sorted(changed)
            if not added:
                return cls(source, previous.order, parts, previous.encoded)
            if added[0] > previous.order[-1]:
                tail = b','.join(parts[key] for key in added)
                prefix = memoryview(previous.encoded)[:-1]
                return cls(source, previous.order + added, parts, b''.join((prefix, b',', tail, b'}')))
        order = previous.order if previous is not None and changed is not source and len(source) == len(previous.source) else sorted(source)
        return cls(source, order, parts, b'{' + b','.join(parts[key] for key in order) + b'}')


class _QueueEncoding:
    """Cache exact encodings of immutable rows through insertion and removal."""

    def __init__(self, source, rows, encoded):
        self.source = source
        self.rows = rows
        self.encoded = encoded

    @classmethod
    def record(cls, source, previous):
        rows = {}
        parts = [b'[']
        size = 2 + max(0, len(source)-1)
        old = {} if previous is None else previous.rows
        for row in source:
            identity = id(row)
            part = old.get(identity)
            if part is None:
                if json_preflight(row, 2**63-1) is not JsonPreflight.ENCODE:
                    return None
                part = _encoded_field(row)
            size += len(part)
            if size > _SNAPSHOT_ENCODING_LIMIT:
                return None
            rows[identity] = part
            parts.extend((part, b','))
        if len(parts)>1:
            parts[-1]=b']'
        else:
            parts.append(b']')
        return cls(source, rows, b''.join(parts))


class _SnapshotEncoding:
    """Share canonical field bytes with the preceding immutable boundary."""

    _EXPAND={(),('world',),('world','state'),('world','state','execution'),
             ('world','state','execution','request_records'),('public_references',),('public_references','teams')}
    _CACHE=_EXPAND-{(),('world',),('public_references',)}
    _EXECUTION=('world','state','execution')
    _STATE=('world','state')
    _LEDGERS={_EXECUTION+('seen_messages',),_EXECUTION+('round_history',)}
    _COLLECTIONS={_STATE+('entities',),_STATE+('terrain',),_STATE+('players',)}
    _REQUESTS=_EXECUTION+('request_records',)
    _OUTCOMES=_EXECUTION+('action_outcomes',)
    _TASKS=_EXECUTION+('pending_tasks',)

    def __init__(self):
        self._fields={}
        self._ledgers={}
        self._queues={}
        self._native=owned_snapshot_encoder()
        self.size=None

    def record(self,match):
        self.size=None
        view=match._borrow_snapshot()
        if view is not None:
            validation=getattr(match._world,'_validation_cache',None)
            plain=validation is not None and validation.json_state is view['world']['state']
            raw=self._native(view,_SNAPSHOT_ENCODING_LIMIT) if plain and self._native is not None else None
            result=((len(raw),sha256(raw).hexdigest()) if raw is not None else
                    self._encode(view,owned_json_object_changes() if plain else None))
            if result is not None:
                size,digest=result
                limit=view['world']['state']['execution_limits'].get('match_snapshot_utf8_bytes')
                if limit is not None and size>limit:match._snapshot_size_fault()
                self.size=size
                return view,digest
        snapshot=match.snapshot()
        return snapshot,_hash(snapshot)

    def _encode(self,view,compare=None):
        fields={};ledgers={};queues={};parts=[]

        def object_parts(value,path):
            parts.append(b'{')
            for index,key in enumerate(sorted(value)):
                if index:parts.append(b',')
                parts.append(_object_key(key))
                leaf=value[key]; field=(*path,key)
                if field in self._EXPAND or (compare is not None and field==self._OUTCOMES and type(leaf) is dict):
                    if not object_parts(leaf,field):return False
                elif path in self._CACHE or path==self._OUTCOMES:
                    old=self._fields.get(field)
                    ledger=self._ledgers.get(field)
                    queue=self._queues.get(field)
                    if old is None or old[0] is not leaf:
                        if (compare is not None and type(leaf) is dict and
                                ((len(leaf)>=32 and (field in self._LEDGERS or path==self._REQUESTS)) or
                                 (len(leaf)>=8 and field in self._COLLECTIONS))):
                            try:
                                ledger=_LedgerEncoding.record(leaf,ledger,compare)
                            except UnicodeError:
                                # The canonical encoder reports the full field's position.
                                ledger=None
                        else:
                            ledger=None
                        if (compare is not None and type(leaf) is list and len(leaf)>=16 and
                                (path==self._OUTCOMES or field==self._TASKS)):
                            try:
                                queue=_QueueEncoding.record(leaf,queue)
                            except UnicodeError:
                                queue=None
                        else:
                            queue=None
                        if ledger is not None:
                            old=leaf,ledger.encoded
                        elif queue is not None:
                            old=leaf,queue.encoded
                        else:
                            # Large or unusual values stay on the bounded path.
                            if isinstance(leaf,(list,dict)) and json_preflight(leaf,2**63-1) is not JsonPreflight.ENCODE:
                                return False
                            old=leaf,_encoded_field(leaf)
                    fields[field]=old
                    if ledger is not None:ledgers[field]=ledger
                    if queue is not None:queues[field]=queue
                    parts.append(old[1])
                else:
                    parts.append(_encoded_field(leaf))
            parts.append(b'}')
            return True

        if not object_parts(view,()):return None
        size=sum(map(len,parts))
        if size>_SNAPSHOT_ENCODING_LIMIT:return None
        self._fields=fields
        self._ledgers=ledgers
        self._queues=queues
        digest=sha256()
        for part in parts:digest.update(part)
        return size,digest.hexdigest()


def _stream_hash(value):
    """Hash canonical JSON incrementally without building the complete encoding."""
    digest=sha256()
    encoder=json.JSONEncoder(ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    for chunk in encoder.iterencode(value):digest.update(chunk.encode('utf-8'))
    return digest.hexdigest()


def _index_size_after(entry,count,current_bytes,limits,*,_snapshot_size=None):
    """Check and account for one snapshot index entry before retaining it."""
    if limits is None: return 0
    if count>=limits['count']:
        raise ValueError('L2 snapshot index count budget exceeded')
    remaining=limits['utf8_bytes']-current_bytes
    if _snapshot_size is None:
        size=_captured_json_size(entry,remaining)
    else:
        fields={key:value for key,value in entry.items() if key!='snapshot'}
        size=len(canonical(fields))+len(b',"snapshot":')+_snapshot_size
    if size>remaining:
        raise ValueError('L2 snapshot index utf8_bytes budget exceeded')
    return current_bytes+size


def _frame_size_after(frame,count,current_bytes,limits):
    """Check and account for a complete frame before retaining it."""
    if limits is None: return 0
    if count>=limits['count']:
        raise ValueError('L2 frame record count budget exceeded')
    remaining=limits['utf8_bytes']-current_bytes
    size=_captured_json_size(frame,remaining)
    if size>remaining:
        raise ValueError('L2 frame record utf8_bytes budget exceeded')
    return current_bytes+size


def _reserve_input_record(name,count,limits):
    """Fail before receiving input if its record slot cannot be retained."""
    if limits is not None and count>=limits[name]:
        raise ValueError(f'L2 {name} record count budget exceeded')


def _round_record_reservation(limits,roster_size):
    """Conservatively reserve room for packets, feedback and policy diagnostics."""
    if 'round_record_utf8_bytes' not in limits:return None
    capture=limits['input_capture_utf8_bytes'];requests=limits['input_shape_limits']['requests_per_packet']
    # Per seat: initial/fallback packets, original/fault detail (4 captures),
    # at most 2*requests+6 bounded receipt entries, plus fixed metadata.
    return 65536+roster_size*(4*capture+(2*requests+8)*4096+16384)


def _reserve_round_record(current_bytes,limits,roster_size):
    reserve=_round_record_reservation(limits,roster_size)
    if reserve is not None and current_bytes+reserve>limits['round_record_utf8_bytes']:
        raise ValueError('L2 rounds record reservation utf8_bytes budget exceeded')
    return reserve


def _external_record_reservation(limits):
    if 'external_record_utf8_bytes' not in limits:return None
    capture=limits['input_capture_utf8_bytes'];requests=limits['input_shape_limits']['requests_per_packet']
    return 65536+2*capture+(2*requests+8)*4096


def _reserve_external_record(current_bytes,limits):
    reserve=_external_record_reservation(limits)
    if reserve is not None and current_bytes+reserve>limits['external_record_utf8_bytes']:
        raise ValueError('L2 external_inputs record reservation utf8_bytes budget exceeded')
    return reserve


def _external_issue(error,limit):
    issue={'type':type(error).__name__,'message':str(error)}
    if limit is None:return issue
    issue={key:value.encode('utf-8','backslashreplace').decode('utf-8') for key,value in issue.items()}
    if _json_exceeds_limit(issue,limit):
        return {'type':'ExternalErrorDigest','message':'sha256:'+_stream_hash(issue)}
    return issue


class InputCaptureLimit(ValueError):
    """The input could not be retained, so it was not submitted to the engine."""


_CAPTURE_ERROR='L2 input capture utf8_bytes budget exceeded; input not admitted or recorded'


class PolicySessionLimit(ValueError):
    """A policy session cannot fit in a recoverable checkpoint."""


_SESSION_ERROR='L2 policy session utf8_bytes budget exceeded; session not retained'


def _policy_error_detail(error,limit):
    if limit is None:return f'{type(error).__name__}: {error}'
    issue=_external_issue(error,limit)
    detail=f"{issue['type']}: {issue['message']}"
    return 'sha256:'+_stream_hash(issue) if _json_exceeds_limit(detail,limit) else detail


def _validate_policy_diagnostics(startup,end,roster,limit):
    """Check bounded Runner diagnostics without treating them as gameplay."""
    if limit is None:return
    if not isinstance(startup,dict) or not set(startup).issubset(roster) or not isinstance(end,list):
        raise ValueError('Invalid L2 policy diagnostics')
    for entry in startup.values():
        if (not isinstance(entry,dict) or set(entry)!={'reason','detail'} or
                entry['reason'] not in ('startup_error','startup_soft_timeout') or
                not isinstance(entry['detail'],str) or _json_exceeds_limit(entry['detail'],limit)):
            raise ValueError('Invalid L2 startup diagnostic')
    seen=set()
    for entry in end:
        if (not isinstance(entry,dict) or set(entry)!={'player_id','error'} or
                entry['player_id'] not in roster or entry['player_id'] in seen or
                not isinstance(entry['error'],str) or _json_exceeds_limit(entry['error'],limit)):
            raise ValueError('Invalid L2 end diagnostic')
        seen.add(entry['player_id'])


def _cancel_requests(pid,round_id):
    return [{'request_id':f'{round_id}-{pid}-fallback-m','kind':'cancel','payload':{'channel':'movement'}},
            {'request_id':f'{round_id}-{pid}-fallback-i','kind':'cancel','payload':{'channel':'interaction'}}]

_CANCEL_CAPTURE_FIXED_BYTES=len(canonical(encode_packet({
    'protocol_version':1,'match_id':'','player_id':'','decision_round_id':'',
    'observed_tick':MAX_SAFE_INTEGER,'life_index':MAX_SAFE_INTEGER,'requests':_cancel_requests('',''),
})))


def _cancel_capture_bound(packet):
    # An astral character becomes two six-byte escapes in the packet. Each
    # backslash is escaped again in the outer JSON string, for 14 bytes total.
    match_id=packet['match_id']
    player_id=packet['player_id']
    round_id=packet['decision_round_id']
    if not all(type(value) is str for value in (match_id,player_id,round_id)):
        return None
    return _CANCEL_CAPTURE_FIXED_BYTES+14*(len(match_id)+3*len(player_id)+3*len(round_id))


def _capture_packet(packet,limit):
    if limit is not None:
        preflight = json_preflight(packet,limit)
        if (preflight is JsonPreflight.OVERSIZE or
                preflight is JsonPreflight.FALLBACK and _definitely_oversized_json(packet,limit)):
            raise InputCaptureLimit(_CAPTURE_ERROR)
    encoded=encode_packet(packet)
    if limit is not None:
        inner = encoded.get('json')
        if inner is None:
            too_large = _json_exceeds_limit(encoded,limit)
        else:
            # encode_packet emits compact ASCII JSON with control characters
            # already escaped. Only quotes and backslashes expand again.
            size = len('{"json":""}') + len(inner) + inner.count('"') + inner.count('\\')
            too_large = size > limit
        if too_large:
            raise InputCaptureLimit(_CAPTURE_ERROR)
    return encoded


@lru_cache(maxsize=128)
def _capture_name(value):
    return json.dumps(value,ensure_ascii=True)


def _capture_round_packets(packets,limit):
    """Encode the Runner's own envelopes, sharing ASCII quotes for empty packets."""
    encoded=[]
    for packet in packets:
        requests=packet['requests']
        if type(requests) is list and not requests:
            match,round_id,pid=(packet['match_id'],packet['decision_round_id'],packet['player_id'])
            tick,life=packet['observed_tick'],packet['life_index']
            if (type(match) is str and type(round_id) is str and type(pid) is str
                    and max(len(match),len(round_id),len(pid))<=512 and type(tick) is int and type(life) is int):
                inner=(f'{{"decision_round_id":{_capture_name(round_id)},"life_index":{life},'
                       f'"match_id":{_capture_name(match)},"observed_tick":{tick},"player_id":{_capture_name(pid)},'
                       '"protocol_version":1,"requests":[]}')
                if (limit is not None and
                        len('{"json":""}')+len(inner)+inner.count('"')+inner.count('\\')>limit):
                    raise InputCaptureLimit(_CAPTURE_ERROR)
                encoded.append({'json':inner})
                continue
        encoded.append(_capture_packet(packet,limit))
    return encoded


def _capture_fault_original(value,limit):
    if type(value) is list and not value:
        if limit is not None and limit < 2:
            raise InputCaptureLimit(_CAPTURE_ERROR)
        return []
    if limit is not None and _definitely_oversized_json(value,limit):
        raise InputCaptureLimit(_CAPTURE_ERROR)
    safe=_json_safe(value)
    if limit is not None and _json_exceeds_limit(safe,limit):
        raise InputCaptureLimit(_CAPTURE_ERROR)
    return safe


def _validate_external_round(state,round_id,observed_tick):
    if (type(round_id) is not str or type(observed_tick) is not int or
            state['execution']['round_history'].get(round_id)!=observed_tick):
        raise ValueError('A known trusted external decision binding is required')


def _receive_bound_input(match,packet,player_id,round_id=None,observed_tick=None):
    """Apply an adapter-bound packet without trusting its claimed player."""
    if match._ended() or getattr(match._world,'fault',None) is not None:
        return match.receive_actions(packet)
    if player_id is not None:
        state=match._published_state();limits=state['execution_limits']
        issue=validate_envelope(packet,match_id=state['match_id'],players=state['players'],
            max_bytes=limits['input_bytes_per_player_per_round'],
            max_requests=limits['input_shape_limits']['requests_per_packet'])
        if issue is None:
            wrong=(packet['player_id']!=player_id or round_id is not None and
                   (packet['decision_round_id']!=round_id or packet['observed_tick']!=observed_tick))
            if wrong:return {'request_results':[],'packet_errors':[{'reason':'INVALID_BINDING','decision_round_id':None}]}
    return match.receive_actions(packet)


class L2MatchRunner:
    """Run one explicitly bounded episode; this is not the formal L2 CLI."""
    def __init__(self,match,policies,*,soft_timeout_ms,snapshot_interval_ticks=None,_start_callbacks=True):
        if not isinstance(match,L2MatchBoundary): raise ValueError('Expected L2 match boundary')
        self.match=match; self.world=match._world; state=match._published_state()
        if type(self.world) is not L2MatchEngine: raise ValueError('Runner requires the L2 match engine')
        if self.world.fault is not None or state['result'] is not None:
            raise ValueError('An episode requires a healthy unfinished world')
        initial=match.snapshot(); episode=initial['episode']
        if state['tick']-episode['start_tick']>=episode['limit_ticks']:
            raise ValueError('An episode cannot resume after its external limit')
        self.roster=[row['player_id'] for row in self.world.definitions.scenario.data['players']]
        if not isinstance(policies,dict) or set(policies)!=set(self.roster):
            raise ValueError('Exactly one policy session per fixed player is required')
        if len({id(policies[pid]) for pid in self.roster})!=len(self.roster):
            raise ValueError('Policy sessions must be independent for every player')
        self.policies=dict(policies); self.identities={}
        self.timeout_ms=integer(soft_timeout_ms,'soft_timeout_ms',1)
        self.snapshot_interval=(None if snapshot_interval_ticks is None else
                                integer(snapshot_interval_ticks,'snapshot_interval_ticks',1))
        for pid in self.roster:
            policy=policies[pid]; name=identifier(getattr(policy,'name',None),'policy name')
            version=identifier(getattr(policy,'version',None),'policy version')
            if not callable(getattr(policy,'act',None)): raise ValueError('Policy must implement act')
            self.identities[pid]={'name':name,'version':version}
        self.initial_snapshot=deepcopy(initial); self.episode=deepcopy(episode)
        self._last_complete_snapshot=deepcopy(initial); self._failure_snapshot=None
        self._snapshot_encoding=_SnapshotEncoding()
        self._stock_topologies={}
        self._observation_encodings={}
        self._visible_cell_encoding=_VisibleCellEncoding()
        self._encode_objects=owned_visible_object_encoder()
        self._projection_batch=owned_projection_batch_encoder()
        self.initial_events=sorted((event for value in state['execution']['seen_messages'].values()
                                    if (event:=json.loads(value))['category']=='fact'),key=lambda event:event['id'])
        self.frames=[]; self.rounds=[]; self.external_inputs=[]; self.snapshots=[]; self.failure=None
        self._failed_round=None
        self._snapshot_index_bytes=0;self._frame_record_bytes=0;self._round_record_bytes=0;self._external_record_bytes=0
        self._input_quota=(L2InputQuota(state['execution_limits'],self.roster)
                           if 'input_aggregate_limits' in state['execution_limits'] else None)
        self.terminated=False; self.truncated=False; self._closed=False
        self._startup_errors={}; self._end_errors=[]
        self._index_snapshot(initial)
        for pid in self.roster:
            callback=getattr(self.policies[pid],'on_start',None)
            if _start_callbacks and callable(callback):
                start=time.perf_counter()
                try:
                    callback({'match_id':state['match_id'],'player_id':pid,'team_id':state['players'][pid]['team_id'],
                              'definitions':deepcopy(state['definition_ref'])})
                    elapsed=(time.perf_counter()-start)*1000
                    if elapsed>self.timeout_ms:
                        self._startup_errors[pid]={'reason':'startup_soft_timeout','detail':f'{elapsed:.3f} ms'}
                except Exception as error:
                    limit=state['execution_limits'].get('policy_diagnostic_utf8_bytes_per_player')
                    self._startup_errors[pid]={'reason':'startup_error','detail':_policy_error_detail(error,limit)}

    def _index_snapshot(self,snapshot,*,_size=None):
        entry={'tick':snapshot['world']['state']['tick'],'round_cursor':len(self.rounds),
               'frame_cursor':len(self.frames),'external_cursor':len(self.external_inputs),'snapshot':snapshot}
        limits=self.match._published_state()['execution_limits'].get('snapshot_index_limits')
        size=_index_size_after(entry,len(self.snapshots),self._snapshot_index_bytes,limits,_snapshot_size=_size)
        self.snapshots.append(copy_l2_json(entry));self._snapshot_index_bytes=size

    def _append_external_record(self,entry):
        self.external_inputs.append(entry)
        reserve=_external_record_reservation(self.match._published_state()['execution_limits'])
        if reserve is not None:
            size=_chunked_json_size(entry,reserve)
            if size>reserve:raise ValueError('L2 external record exceeded its internal reservation')
            self._external_record_bytes+=size

    _fallback=staticmethod(_cancel_requests)

    def _close(self):
        if self._closed: return
        self._closed=True; result=self.match._published_state()['result']; rewards=self.rewards()
        for pid in self.roster:
            callback=getattr(self.policies[pid],'on_end',None)
            if callable(callback):
                start=time.perf_counter()
                try:
                    callback({'player_id':pid,'reward':rewards[pid],'result':deepcopy(result),
                              'terminated':self.terminated,'truncated':self.truncated})
                    elapsed=(time.perf_counter()-start)*1000
                    if elapsed>self.timeout_ms:
                        self._end_errors.append({'player_id':pid,'error':f'soft_timeout: {elapsed:.3f} ms'})
                except Exception as error:
                    limit=self.match._published_state()['execution_limits'].get('policy_diagnostic_utf8_bytes_per_player')
                    self._end_errors.append({'player_id':pid,'error':_policy_error_detail(error,limit)})

    def rewards(self):
        state=self.match._published_state(); result=state['result']
        return {pid:(0 if result is None or result['kind']=='draw' else
                     1 if state['players'][pid]['team_id']==result['winner_team_id'] else -1)
                for pid in self.roster}

    def receive_recorded(self,packet,*,bound_player_id=None,bound_round_id=None,bound_observed_tick=None):
        """Record a retry or late input at the current published boundary."""
        if self.terminated or self.truncated or self.failure is not None:
            raise ValueError('Episode is already finished')
        state=self.match._published_state(); current=state['execution']['round']
        if current is not None and current['observed_tick']==state['tick'] and not current['sealed']:
            raise ValueError('Runner cannot record external input during an unsealed round')
        bound=state['execution_limits'].get('external_input_binding') is not None
        if bound:
            if type(bound_player_id) is not str or bound_player_id not in self.roster:
                raise ValueError('A known trusted external player binding is required')
        elif bound_player_id is not None:
            raise ValueError('External player binding is not enabled by these limits')
        round_bound=state['execution_limits'].get('external_round_binding') is not None
        if round_bound:_validate_external_round(state,bound_round_id,bound_observed_tick)
        elif bound_round_id is not None or bound_observed_tick is not None:
            raise ValueError('External decision binding is not enabled by these limits')
        try:
            _reserve_input_record('external_inputs',len(self.external_inputs),
                                  state['execution_limits'].get('input_record_counts'))
            _reserve_external_record(self._external_record_bytes,state['execution_limits'])
        except ValueError as error:
            self.failure={'type':type(error).__name__,'message':str(error),'tick':state['tick'],
                          'stage':'external_record_reservation'}
            self._failure_snapshot=deepcopy(self._last_complete_snapshot);self._close()
            raise
        tick=state['tick']
        try:
            encoded=_capture_packet(packet,state['execution_limits'].get('input_capture_utf8_bytes'))
        except InputCaptureLimit as error:
            self.failure={'type':type(error).__name__,'message':str(error),'tick':tick,'stage':'external_capture'}
            self._failure_snapshot=deepcopy(self._last_complete_snapshot);self._close()
            raise
        binding={'bound_player_id':bound_player_id} if bound else {}
        if round_bound:binding.update({'bound_round_id':bound_round_id,'bound_observed_tick':bound_observed_tick})
        try:
            if self._input_quota is not None:
                self._input_quota.charge(bound_player_id,bound_round_id,encoded)
            receipt=_receive_bound_input(self.match,packet,bound_player_id,bound_round_id,bound_observed_tick)
        except Exception as error:
            issue=_external_issue(error,state['execution_limits'].get('input_capture_utf8_bytes')
                                  if 'external_record_utf8_bytes' in state['execution_limits'] else None)
            try:
                self._append_external_record({'boundary_tick':tick,'packet':encoded,'receipt':None,'error':issue,**binding})
            except Exception as record_error:
                self.failure={'type':type(record_error).__name__,'message':str(record_error),'tick':tick,'stage':'external_recording'}
                self._failure_snapshot=deepcopy(self._last_complete_snapshot);self._close()
                raise
            self.failure={**issue,'tick':tick,'stage':'external_input'}
            self._failure_snapshot=deepcopy(self._last_complete_snapshot); self._close()
            raise
        try:
            self._append_external_record({'boundary_tick':tick,'packet':encoded,'receipt':deepcopy(receipt),'error':None,**binding})
            snapshot=self.match.snapshot()
        except Exception as error:
            self.failure={'type':type(error).__name__,'message':str(error),'tick':tick,'stage':'external_recording'}
            self._failure_snapshot=deepcopy(self._last_complete_snapshot);self._close()
            raise
        # snapshot() already returns a detached tree owned only by this runner.
        self._last_complete_snapshot=snapshot
        return deepcopy(receipt)

    def _retain_failed_round(self,entry,failed_at,limits):
        """Retain only a bounded already-captured attempt, never a partial round."""
        attempt={**entry,'failed_at':failed_at}
        try:
            reserve=_round_record_reservation(limits,len(self.roster))
            size=_chunked_json_size(attempt,reserve)
            if reserve is None or size<=reserve:
                self._failed_round=attempt
        except Exception:
            # Keep the original engine failure if diagnostics cannot be encoded.
            self._failed_round=None

    def _collect_round(self,state,observations,*,_borrowed=False):
        tick=state['tick']; round_id=f'round-{tick}'
        capture_limit=state['execution_limits'].get('input_capture_utf8_bytes')
        detach=copy_l2_projection if _borrowed else copy_l2_json
        frame=self.match._frame if _borrowed else None
        stock_inputs=None if frame is None else frame._stock_inputs
        decisions={}; faults={}
        for pid in self.roster:
            observation=observations[pid]
            if not observation['action_required']: continue
            policy=self.policies[pid]
            if (getattr(policy,'name',None)!=self.identities[pid]['name'] or
                    getattr(policy,'version',None)!=self.identities[pid]['version']):
                raise ValueError(f'Policy identity changed during episode: {pid}')
            reason=None; detail=None; raw=None
            if pid in self._startup_errors:
                reason=self._startup_errors[pid]['reason']; detail=self._startup_errors[pid]['detail']
            else:
                start=time.perf_counter()
                try:
                    reader=(_stock_observation_reader(policy)
                            if stock_inputs is not None and stock_inputs.get(pid) is observation else None)
                    raw=(policy.act(detach(observation)) if reader is None else
                         reader(policy,observation,self._stock_topologies))
                    elapsed=(time.perf_counter()-start)*1000
                    if elapsed>self.timeout_ms:
                        reason='soft_timeout'; detail=f'{elapsed:.3f} ms'
                    elif not isinstance(raw,list):
                        reason='missing_or_malformed_packet'; detail=type(raw).__name__
                except Exception as error:
                    reason='policy_exception'; detail=f'{type(error).__name__}: {error}'
            requests=self._fallback(pid,round_id) if reason else raw
            decisions[pid]=requests
            if reason:
                if capture_limit is not None and _json_exceeds_limit(detail,capture_limit):
                    raise InputCaptureLimit(_CAPTURE_ERROR)
                faults[pid]={'reason':reason,'detail':detail,'original':_capture_fault_original(raw,capture_limit)}
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                  'decision_round_id':round_id,'observed_tick':tick,
                  'life_index':state['players'][pid]['life_index'],'requests':decisions[pid]}
                 for pid in self.roster if pid in decisions]
        encoded=_capture_round_packets(packets,capture_limit)
        # Reserve capture for every possible fallback before submitting any
        # packet, so an oversized fallback cannot leave a partially logged batch.
        prepared={}
        if capture_limit is not None:
            for packet in packets:
                pid=packet['player_id']
                bound=_cancel_capture_bound(packet) if self._fallback is _cancel_requests else None
                fallback=None
                if bound is None or bound>capture_limit:
                    fallback=_capture_packet({**packet,'requests':self._fallback(pid,round_id)},capture_limit)
                prepared[pid]=fallback,_capture_fault_original(packet['requests'],capture_limit)
        cells_encoding=(self._visible_cell_encoding if frame is not None and frame._cell_templates is not None else None)
        native_projections = (self._projection_batch(observations,_SNAPSHOT_ENCODING_LIMIT)
                              if cells_encoding is not None and self._projection_batch is not None else None)
        if native_projections is not None:
            hashes = {pid:sha256(data).hexdigest() for pid,data in zip(observations,native_projections)}
        elif _borrowed:
            hashes = _projection_hashes(observations,self._observation_encodings,cells_encoding=cells_encoding,
                                        encode_objects=self._encode_objects)
        else:
            hashes = {pid:_hash(observations[pid]) for pid in self.roster}
        entry={'observed_tick':tick,'round_id':round_id,'observation_sha256':hashes,
               'batch':encoded,'receipts':None,'replacements':[],'faults':faults}
        try:
            receipts=self.match.receive_actions_batch(packets)
        except WorldFault:
            self._retain_failed_round(entry,'batch',state['execution_limits'])
            raise
        entry['receipts']=copy_l2_json(receipts)
        submitted=set(self.match._published_state()['execution']['round']['submitted'])
        for packet,receipt in zip(packets,receipts):
            pid=packet['player_id']
            if receipt['packet_errors'] and pid not in submitted:
                faults[pid]={'reason':'malformed_packet',
                             'detail':(str(receipt['packet_errors']) if capture_limit is None
                                       else 'packet rejected; see recorded receipt'),
                             'original':(_capture_fault_original(packet['requests'],None) if capture_limit is None
                                         else prepared[pid][1])}
                replacement={**packet,'requests':self._fallback(pid,round_id)}
                fallback=None if capture_limit is None else prepared[pid][0]
                if fallback is None:fallback=_capture_packet(replacement,capture_limit)
                attempt={'player_id':pid,'packet':fallback,'receipt':None}
                entry['replacements'].append(attempt)
                try:
                    replacement_receipt=self.match.receive_actions(replacement)
                except WorldFault:
                    self._retain_failed_round(entry,'replacement',state['execution_limits'])
                    raise
                attempt['receipt']=copy_l2_json(replacement_receipt)
        try:
            self.match.seal_round()
        except WorldFault:
            self._retain_failed_round(entry,'seal',state['execution_limits'])
            raise
        reserve=_round_record_reservation(state['execution_limits'],len(self.roster))
        if reserve is not None:
            size=_captured_json_size(entry,reserve)
            if size>reserve:
                # This is an internal reservation invariant failure, not a
                # configured quota rejection; retain inputs for diagnosis.
                self.rounds.append(entry)
                raise ValueError('L2 round record exceeded its internal reservation')
            self._round_record_bytes+=size
        self.rounds.append(entry)
        if self._input_quota is not None:self._input_quota.add_round(entry)

    def _round_observations(self):
        projections=self.match._eager_projections()
        if projections is None:return {pid:self.match.observe(pid) for pid in self.roster},False
        return {pid:projections[pid] for pid in self.roster},True

    def decision_step(self):
        if self.terminated or self.truncated or self.failure is not None:
            raise ValueError('Episode is already finished')
        stage='policy_validation'
        try:
            state=self.match._published_state(); current=state['execution']['round']
            for pid in self.roster:
                policy=self.policies[pid]
                if (getattr(policy,'name',None)!=self.identities[pid]['name'] or
                        getattr(policy,'version',None)!=self.identities[pid]['version']):
                    raise ValueError(f'Policy identity changed during episode: {pid}')
            sealed=(current is not None and current['observed_tick']==state['tick'] and current['sealed'])
            if current is not None and current['observed_tick']==state['tick'] and not current['sealed']:
                raise ValueError('Cannot resume an unsealed round')
            if not sealed:
                stage='round_record_reservation'
                _reserve_input_record('rounds',len(self.rounds),state['execution_limits'].get('input_record_counts'))
                _reserve_round_record(self._round_record_bytes,state['execution_limits'],len(self.roster))
                stage='round_open'
                self.match.open_round(f"round-{state['tick']}")
                stage='round_observation'
                observations,borrowed=self._round_observations()
                stage='round_collection'
                self._collect_round(state,observations,_borrowed=borrowed)
            for _ in range(self.episode['decision_interval']):
                stage='advance'
                result=self.match.advance()
                self.terminated=result['terminated']; self.truncated=result['truncated']
                stage='recording'
                snapshot,digest=self._snapshot_encoding.record(self.match)
                frame={'tick':result['tick'],'terminated':result['terminated'],
                    'truncated':result['truncated'],'match_sha256':digest,
                    'events':list(self.world.last_facts),'round_cursor':len(self.rounds),
                    'external_cursor':len(self.external_inputs)}
                stage='frame_recording'
                size=_frame_size_after(frame,len(self.frames),self._frame_record_bytes,
                    self.match._published_state()['execution_limits'].get('frame_record_limits'))
                self.frames.append(frame);self._frame_record_bytes=size
                # The private view is immutable. The index detaches its public copy.
                self._last_complete_snapshot=snapshot
                if self.snapshot_interval is not None and result['tick']%self.snapshot_interval==0:
                    stage='snapshot_index'
                    self._index_snapshot(snapshot,_size=self._snapshot_encoding.size)
                if self.terminated or self.truncated:
                    self._close(); break
        except Exception as error:
            self.failure={'type':type(error).__name__,'message':str(error),'tick':self.match._published_state()['tick'],
                          'stage':stage}
            if stage=='frame_recording' and str(error) in (
                    'L2 frame record count budget exceeded','L2 frame record utf8_bytes budget exceeded'):
                self.failure['frame_sha256']=_stream_hash(frame)
            if stage in ('policy_validation','round_record_reservation','round_open','round_observation','round_collection','recording',
                         'frame_recording','snapshot_index'):
                self._failure_snapshot=deepcopy(self._last_complete_snapshot)
            else:
                try: self._failure_snapshot=self.match.snapshot()
                except ValueError: self._failure_snapshot=deepcopy(self._last_complete_snapshot)
            self._close()
            raise
        return self.summary()

    def run(self):
        while not (self.terminated or self.truncated or self.failure is not None): self.decision_step()
        return self.summary()

    def summary(self):
        state=self.match._published_state()
        return {'match_id':state['match_id'],'start_tick':self.episode['start_tick'],'tick':state['tick'],
                'terminated':self.terminated,'truncated':self.truncated,'result':deepcopy(state['result']),
                'rewards':self.rewards(),'failure':deepcopy(self.failure)}

    def _trace_record(self,*,detached):
        """Build a private write view, or a fully detached public record."""
        if not (self.terminated or self.truncated or self.failure is not None):
            raise ValueError('Only a finished or faulted episode has a complete trace')
        copy_value=deepcopy if detached else lambda value:value
        final=copy_value(self._failure_snapshot) if self.failure is not None else self.match.snapshot()
        version=(3 if self._failed_round is not None else
                 2 if self.initial_snapshot['world']['state']['execution_limits']['schema_version']>=9 else 1)
        record={'kind':'bedwars-l2-run-trace','schema_version':version,'runtime':runtime_info(),
                'definition_ref':copy_value(self.initial_snapshot['world']['definition_ref']),
                'definitions':{name:getattr(self.world.definitions,name).data for name in ('profile','map','scenario')},
                'policies':copy_value(self.identities),'soft_timeout_ms':self.timeout_ms,
                'initial_snapshot':copy_value(self.initial_snapshot),'final_snapshot':final,
                'initial_events':copy_value(self.initial_events),
                'rounds':copy_value(self.rounds),'frames':copy_value(self.frames),
                'external_inputs':copy_value(self.external_inputs),'snapshots':copy_value(self.snapshots),
                'startup_errors':copy_value(self._startup_errors),'end_errors':copy_value(self._end_errors),
                'summary':self.summary()}
        if version>=2:record['snapshot_interval_ticks']=self.snapshot_interval
        if version==3:record['failed_round']=copy_value(self._failed_round)
        return record

    def trace(self):
        """Return internal evidence; it contains full snapshots and is not policy input."""
        return self._trace_record(detached=True)

    def checkpoint(self):
        """Capture a live episode only when every policy serializes its session."""
        if self.terminated or self.truncated or self.failure is not None:
            raise ValueError('Only an active healthy episode can be checkpointed')
        snapshot=self.match.snapshot()
        if snapshot!=self._last_complete_snapshot:
            raise ValueError('Runner must own all changes since the last complete boundary')
        sessions={}
        for pid in self.roster:
            policy=self.policies[pid]
            if (getattr(policy,'name',None)!=self.identities[pid]['name'] or
                    getattr(policy,'version',None)!=self.identities[pid]['version']):
                raise ValueError(f'Policy identity changed during episode: {pid}')
            save=getattr(policy,'save_session',None); restore=getattr(policy,'restore_session',None)
            if not callable(save) or not callable(restore):
                raise ValueError(f'Policy session is not serializable: {pid}')
            try:
                session_value=save()
                limit=self.match._published_state()['execution_limits'].get('policy_session_utf8_bytes_per_player')
                if limit is not None and _json_exceeds_limit(session_value,limit):
                    raise PolicySessionLimit(_SESSION_ERROR)
                session=json.loads(canonical(session_value))
            except PolicySessionLimit as error:
                tick=self.match._published_state()['tick']
                self.failure={'type':type(error).__name__,'message':str(error),'tick':tick,'stage':'checkpoint_session'}
                self._failure_snapshot=deepcopy(self._last_complete_snapshot);self._close()
                raise
            except Exception as error:
                raise ValueError(f'Invalid policy session: {pid}') from error
            sessions[pid]={'identity':deepcopy(self.identities[pid]),'state':session}
        return {'kind':'bedwars-l2-runner-checkpoint','schema_version':1,'runtime':runtime_info(),
                'match':snapshot,'sessions':sessions,'runner':{
                    'identities':deepcopy(self.identities),'soft_timeout_ms':self.timeout_ms,
                    'snapshot_interval_ticks':self.snapshot_interval,'initial_snapshot':deepcopy(self.initial_snapshot),
                    'initial_events':deepcopy(self.initial_events),'episode':deepcopy(self.episode),
                    'rounds':deepcopy(self.rounds),'frames':deepcopy(self.frames),
                    'external_inputs':deepcopy(self.external_inputs),'snapshots':deepcopy(self.snapshots),
                    'startup_errors':deepcopy(self._startup_errors),'end_errors':deepcopy(self._end_errors)}}

    @classmethod
    def restore_checkpoint(cls,checkpoint,definitions,policies,*,_prefix_verifier=None):
        """Restore policy sessions and the saved input/observation log together.

        An internal observer may additionally inspect observations while the
        saved prefix is replayed, before any session is restored.
        """
        fields={'kind','schema_version','runtime','match','sessions','runner'}
        if (not isinstance(checkpoint,dict) or set(checkpoint)!=fields or
                checkpoint['kind']!='bedwars-l2-runner-checkpoint' or
                type(checkpoint['schema_version']) is not int or checkpoint['schema_version']!=1 or
                checkpoint['runtime']!=runtime_info()):
            raise ValueError('Invalid or incompatible L2 runner checkpoint')
        raw=checkpoint['runner']; expected={'identities','soft_timeout_ms','snapshot_interval_ticks',
            'initial_snapshot','initial_events','episode','rounds','frames','external_inputs','snapshots','startup_errors','end_errors'}
        if not isinstance(raw,dict) or set(raw)!=expected:
            raise ValueError('Invalid L2 runner checkpoint metadata')
        match=L2MatchBoundary.restore(checkpoint['match'],definitions,world_type=L2MatchEngine)
        initial=L2MatchBoundary.restore(raw['initial_snapshot'],definitions,world_type=L2MatchEngine)
        if (checkpoint['match']['episode']!=raw['episode'] or raw['initial_snapshot']['episode']!=raw['episode'] or
                not all(isinstance(raw[key],list) for key in ('initial_events','rounds','frames','external_inputs','snapshots')) or
                not isinstance(raw['startup_errors'],dict) or not isinstance(raw['end_errors'],list)):
            raise ValueError('Invalid L2 runner checkpoint progress')
        state=match._published_state(); start=initial._published_state()['tick']; frames=raw['frames']; rounds=raw['rounds']
        if frames:
            if any(not isinstance(frame,dict) or frame.get('tick')!=start+index+1
                   for index,frame in enumerate(frames)):
                raise ValueError('Invalid L2 checkpoint frame order')
            if frames[-1].get('round_cursor')!=len(rounds) or state['tick']!=start+len(frames):
                raise ValueError('L2 checkpoint is not the last recorded boundary')
        elif rounds:
            raise ValueError('Invalid initial L2 checkpoint boundary')
        roster=[row['player_id'] for row in definitions.scenario.data['players']]
        sessions=checkpoint['sessions']; identities=raw['identities']
        if (not isinstance(sessions,dict) or set(sessions)!=set(roster) or
                not isinstance(identities,dict) or set(identities)!=set(roster)):
            raise ValueError('Invalid L2 checkpoint policy roster')
        for pid in roster:
            entry=sessions[pid]
            if not isinstance(entry,dict) or set(entry)!={'identity','state'} or entry['identity']!=identities[pid]:
                raise ValueError('Invalid L2 checkpoint policy identity')
            limit=state['execution_limits'].get('policy_session_utf8_bytes_per_player')
            if limit is not None and _json_exceeds_limit(entry['state'],limit):
                raise ValueError('L2 checkpoint policy session utf8_bytes budget exceeded')
            try: canonical(entry['state'])
            except (TypeError,ValueError,UnicodeError,OverflowError) as error:
                raise ValueError(f'Invalid L2 checkpoint session: {pid}') from error
        # Check the whole recorded prefix before any policy session is mutated.
        from bedwars_arena.replay.l2_verify import _verify_trace
        version=2 if raw['initial_snapshot']['world']['state']['execution_limits']['schema_version']>=9 else 1
        prefix={'kind':'bedwars-l2-run-trace','schema_version':version,'runtime':runtime_info(),
                'definition_ref':deepcopy(raw['initial_snapshot']['world']['definition_ref']),
                'definitions':{name:getattr(definitions,name).data for name in ('profile','map','scenario')},
                'policies':deepcopy(identities),'soft_timeout_ms':raw['soft_timeout_ms'],
                'initial_snapshot':deepcopy(raw['initial_snapshot']),'final_snapshot':deepcopy(checkpoint['match']),
                'initial_events':deepcopy(raw['initial_events']),'rounds':deepcopy(rounds),
                'frames':deepcopy(frames),'external_inputs':deepcopy(raw['external_inputs']),
                'snapshots':deepcopy(raw['snapshots']),
                'startup_errors':deepcopy(raw['startup_errors']),'end_errors':deepcopy(raw['end_errors']),
                'summary':{'match_id':state['match_id'],'start_tick':raw['episode']['start_tick'],'tick':state['tick'],
                           'terminated':False,'truncated':False,'result':None,
                           'rewards':{pid:0 for pid in roster},'failure':None}}
        if version==2:prefix['snapshot_interval_ticks']=raw['snapshot_interval_ticks']
        if _prefix_verifier is None:
            _verify_trace(prefix,definitions,allow_active=True)
        else:
            _verify_trace(prefix,definitions,allow_active=True,observer=_prefix_verifier)
            _prefix_verifier.verify_sessions()
        # Restore into detached sessions; a failed callback cannot leave the
        # caller's live policy objects partially restored.
        try: isolated_policies=deepcopy(policies)
        except Exception as error: raise ValueError('Policy sessions cannot be isolated for restore') from error
        if (not isinstance(policies,dict) or not isinstance(isolated_policies,dict) or
                set(policies)!=set(roster) or set(isolated_policies)!=set(roster) or
                any(isolated_policies[pid] is policies[pid] for pid in roster)):
            raise ValueError('Policy sessions cannot be isolated for restore')
        runner=cls(match,isolated_policies,soft_timeout_ms=raw['soft_timeout_ms'],
                   snapshot_interval_ticks=raw['snapshot_interval_ticks'],_start_callbacks=False)
        if runner.identities!=identities: raise ValueError('L2 checkpoint policy identity mismatch')
        for pid in roster:
            restore=getattr(runner.policies[pid],'restore_session',None)
            if not callable(restore) or not callable(getattr(runner.policies[pid],'save_session',None)):
                raise ValueError(f'Policy session is not restorable: {pid}')
        for pid in roster:
            try: runner.policies[pid].restore_session(deepcopy(sessions[pid]['state']))
            except Exception as error: raise ValueError(f'Policy session restore failed: {pid}') from error
        runner.initial_snapshot=deepcopy(raw['initial_snapshot']); runner.initial_events=deepcopy(raw['initial_events'])
        runner.episode=deepcopy(raw['episode']); runner.rounds=deepcopy(rounds); runner.frames=deepcopy(frames)
        runner.external_inputs=deepcopy(raw['external_inputs'])
        runner.snapshots=deepcopy(raw['snapshots']); runner._startup_errors=deepcopy(raw['startup_errors'])
        runner._snapshot_index_bytes=0
        limits=state['execution_limits'].get('snapshot_index_limits')
        for number,entry in enumerate(runner.snapshots):
            runner._snapshot_index_bytes=_index_size_after(entry,number,runner._snapshot_index_bytes,limits)
        runner._frame_record_bytes=0;limits=state['execution_limits'].get('frame_record_limits')
        for number,frame in enumerate(runner.frames):
            runner._frame_record_bytes=_frame_size_after(frame,number,runner._frame_record_bytes,limits)
        runner._round_record_bytes=0;limits=state['execution_limits']
        reserve=_round_record_reservation(limits,len(runner.roster))
        if reserve is not None:
            for entry in runner.rounds:runner._round_record_bytes+=_chunked_json_size(entry)
        runner._external_record_bytes=0
        if _external_record_reservation(limits) is not None:
            for entry in runner.external_inputs:runner._external_record_bytes+=_chunked_json_size(entry)
        if runner._input_quota is not None:
            for row in runner.rounds:runner._input_quota.add_round(row)
            for entry in runner.external_inputs:
                runner._input_quota.charge(entry['bound_player_id'],entry['bound_round_id'],entry['packet'])
        runner._end_errors=deepcopy(raw['end_errors']); runner._last_complete_snapshot=deepcopy(checkpoint['match'])
        return runner

    def write_trace(self,directory):
        """Atomically publish the internal trace; never overwrite an existing run."""
        record=self._trace_record(detached=False); target=Path(directory); target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists(): raise FileExistsError(f'Run directory already exists: {target}')
        staging=Path(tempfile.mkdtemp(prefix=f'.{target.name}-',dir=target.parent))
        try:
            with (staging/'trace.json').open('w',encoding='utf-8') as output:
                json.dump(record,output,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
                output.write('\n')
            if target.exists(): raise FileExistsError(f'Run directory already exists: {target}')
            os.rename(staging,target)
        except Exception:
            shutil.rmtree(staging,ignore_errors=True)
            raise
        return target
