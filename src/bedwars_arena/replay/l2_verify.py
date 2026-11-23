"""Re-execute authoritative L2 input and check observations and boundaries."""
from copy import deepcopy
import json
from pathlib import Path

from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_definitions import validate_l2_definitions
from bedwars_arena.core.l2_capacity import _bytes, _json_exceeds_limit
from bedwars_arena.core.l2_state import l2_definition_ref
from bedwars_arena.core.world import WorldFault
from bedwars_arena.core.time import identifier
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.record import decode_packet, first_difference
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import (L2MatchRunner, _CAPTURE_ERROR, _SESSION_ERROR, _external_issue,
                                           _external_record_reservation, _frame_size_after, _hash, _index_size_after,
                                           _receive_bound_input, _reserve_external_record, _reserve_input_record,
                                           _reserve_round_record, _round_record_reservation, _stream_hash,
                                           _validate_external_round, _validate_policy_diagnostics)
from bedwars_arena.runner.l2_input_quota import L2InputQuota


def _compare(expected,actual,tick,path):
    diff=first_difference(expected,actual,path)
    if diff: raise ReplayMismatch(tick,*diff)


def read_trace(directory):
    try:
        with (Path(directory)/'trace.json').open(encoding='utf-8') as source:
            return json.load(source)
    except (OSError,UnicodeError,json.JSONDecodeError) as error:
        raise ValueError(f'Cannot read L2 trace: {error}') from error


def _replay_round(match,record,roster,observed_tick,observer=None):
    if (not isinstance(record,dict) or set(record)!={'observed_tick','round_id','observation_sha256',
                                                     'batch','receipts','replacements','faults'} or
            record['observed_tick']!=observed_tick):
        raise ValueError('L2 round belongs to a different boundary')
    state=match._published_state(); active=[pid for pid in roster if state['players'][pid]['life']['kind']=='alive']
    match.open_round(record['round_id'])
    observations={pid:match.observe(pid) for pid in roster}
    _compare(record['observation_sha256'],{pid:_hash(value) for pid,value in observations.items()},
             observed_tick,'$.observations')
    if observer is not None: observer.observations(observed_tick,observations)
    if (not isinstance(record['batch'],list) or not isinstance(record['receipts'],list) or
            len(record['batch'])!=len(active) or len(record['receipts'])!=len(active)):
        raise ValueError('Invalid L2 batch')
    packets=[decode_packet(item) for item in record['batch']]
    for pid,encoded,packet in zip(active,record['batch'],packets):
        if encoded!={'invalid_envelope':True} and (not isinstance(packet,dict) or packet.get('player_id')!=pid):
            raise ValueError('L2 batch player order mismatch')
    receipts=match.receive_actions_batch(packets)
    _compare(record['receipts'],receipts,observed_tick,'$.receipts')
    if not isinstance(record['replacements'],list): raise ValueError('Invalid L2 replacement list')
    submitted=set(match._published_state()['execution']['round']['submitted']); replacements={}
    for replacement in record['replacements']:
        if not isinstance(replacement,dict) or set(replacement)!={'player_id','packet','receipt'}:
            raise ValueError('Invalid L2 replacement')
        pid=replacement['player_id']
        if pid in replacements or pid not in active: raise ValueError('Duplicate or unknown L2 replacement')
        replacements[pid]=replacement
    for pid,receipt in zip(active,receipts):
        replacement=replacements.get(pid)
        if pid in submitted:
            if replacement is not None: raise ValueError('Replacement for a submitted L2 packet')
            continue
        if not receipt['packet_errors'] or replacement is None:
            raise ValueError('Missing L2 fallback for rejected packet')
        packet=decode_packet(replacement['packet'])
        if not isinstance(packet,dict) or packet.get('player_id')!=pid:
            raise ValueError('L2 replacement player mismatch')
        expected={'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                  'decision_round_id':record['round_id'],'observed_tick':observed_tick,
                  'life_index':state['players'][pid]['life_index'],
                  'requests':L2MatchRunner._fallback(pid,record['round_id'])}
        _compare(expected,packet,observed_tick,'$.replacement.packet')
        _compare(replacement['receipt'],match.receive_actions(packet),observed_tick,'$.replacement.receipt')
    match.seal_round()


def _replay_failed_round(match,record,roster,tick,failure,observer=None):
    """Re-execute an already-captured input attempt without publishing a tick."""
    fields={'observed_tick','round_id','observation_sha256','batch','receipts',
            'replacements','faults','failed_at'}
    if (not isinstance(record,dict) or set(record)!=fields or record['observed_tick']!=tick or
            record['round_id']!=f'round-{tick}' or record['failed_at'] not in ('batch','replacement','seal') or
            not isinstance(record['batch'],list) or not isinstance(record['replacements'],list) or
            not isinstance(record['faults'],dict) or not set(record['faults']).issubset(roster)):
        raise ValueError('Invalid L2 failed round attempt')
    state=match._published_state();active=[pid for pid in roster if state['players'][pid]['life']['kind']=='alive']
    if len(record['batch'])!=len(active):raise ValueError('Invalid failed L2 batch')
    limit=state['execution_limits'].get('input_capture_utf8_bytes')
    if limit is not None and any(_json_exceeds_limit(item,limit) for item in record['batch']):
        raise ValueError('Recorded L2 input exceeds its capture bound')
    packets=[decode_packet(item) for item in record['batch']]
    for pid,encoded,packet in zip(active,record['batch'],packets):
        if encoded!={'invalid_envelope':True} and (not isinstance(packet,dict) or packet.get('player_id')!=pid):
            raise ValueError('L2 batch player order mismatch')
    match.open_round(record['round_id'])
    observations={pid:match.observe(pid) for pid in roster}
    _compare(record['observation_sha256'],{pid:_hash(value) for pid,value in observations.items()},
             tick,'$.observations')
    if observer is not None:observer.observations(tick,observations)

    def reproduce(call):
        try:call()
        except WorldFault as error:
            actual={'type':type(error).__name__,'message':str(error),
                    'tick':match._published_state()['tick'],'stage':'round_collection'}
            _compare(failure,actual,tick,'$.failure')
        else:
            raise ReplayMismatch(tick,'$.failure','recorded input failure','input succeeded')

    if record['failed_at']=='batch':
        if record['receipts'] is not None or record['replacements']:
            raise ValueError('Invalid failed L2 batch receipts')
        reproduce(lambda:match.receive_actions_batch(packets));return
    if not isinstance(record['receipts'],list) or len(record['receipts'])!=len(active):
        raise ValueError('Invalid L2 receipts before a failed replacement')
    receipts=match.receive_actions_batch(packets)
    _compare(record['receipts'],receipts,tick,'$.receipts')
    submitted=set(match._published_state()['execution']['round']['submitted']);index=0
    for pid,receipt in zip(active,receipts):
        if pid in submitted:continue
        if not receipt['packet_errors'] or index>=len(record['replacements']):
            raise ValueError('Missing L2 fallback before collection failure')
        replacement=record['replacements'][index];index+=1
        if (not isinstance(replacement,dict) or set(replacement)!={'player_id','packet','receipt'} or
                replacement['player_id']!=pid or
                limit is not None and _json_exceeds_limit(replacement['packet'],limit)):
            raise ValueError('Invalid failed L2 replacement')
        packet=decode_packet(replacement['packet'])
        expected={'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                  'decision_round_id':record['round_id'],'observed_tick':tick,
                  'life_index':state['players'][pid]['life_index'],
                  'requests':L2MatchRunner._fallback(pid,record['round_id'])}
        _compare(expected,packet,tick,'$.replacement.packet')
        if replacement['receipt'] is None:
            if record['failed_at']!='replacement' or index!=len(record['replacements']):
                raise ValueError('Invalid failed L2 replacement position')
            reproduce(lambda:match.receive_actions(packet));return
        _compare(replacement['receipt'],match.receive_actions(packet),tick,'$.replacement.receipt')
    if index!=len(record['replacements']) or record['failed_at']!='seal':
        raise ValueError('Invalid failed L2 replacement sequence')
    reproduce(match.seal_round)


def _replay_external(match,item,tick,quota=None):
    fields={'boundary_tick','packet','receipt','error'}
    bound=match._published_state()['execution_limits'].get('external_input_binding') is not None
    if bound:fields.add('bound_player_id')
    round_bound=match._published_state()['execution_limits'].get('external_round_binding') is not None
    if round_bound:fields.update({'bound_round_id','bound_observed_tick'})
    if (not isinstance(item,dict) or set(item)!=fields or
            item['boundary_tick']!=tick):
        raise ValueError('L2 external input belongs to a different boundary')
    player_id=item['bound_player_id'] if bound else None
    if bound and (type(player_id) is not str or player_id not in match._published_state()['players']):
        raise ValueError('Invalid recorded L2 external player binding')
    round_id=item['bound_round_id'] if round_bound else None
    observed_tick=item['bound_observed_tick'] if round_bound else None
    if round_bound:_validate_external_round(match._published_state(),round_id,observed_tick)
    try:
        if quota is not None:quota.charge(player_id,round_id,item['packet'])
        receipt=_receive_bound_input(match,decode_packet(item['packet']),player_id,round_id,observed_tick)
    except Exception as error:
        limits=match._published_state()['execution_limits']
        actual=_external_issue(error,limits.get('input_capture_utf8_bytes')
                               if 'external_record_utf8_bytes' in limits else None)
        _compare(item['error'],actual,tick,'$.external.error')
        if item['receipt'] is not None: raise ValueError('Faulted L2 external input has a receipt')
        return actual
    if item['error'] is not None: raise ReplayMismatch(tick,'$.external.error',item['error'],'input succeeded')
    _compare(item['receipt'],receipt,tick,'$.external.receipt')
    return None


def _verify_trace(trace,definitions,*,from_tick=None,allow_active=False,observer=None,on_frame_verified=None):
    """Replay recorded requests, never policies; snapshots must be indexed boundaries.

    Engine failures during opening, observation, external input and advance are reproduced.
    Deterministic snapshot, frame, snapshot-index and input-record count limits are also reproduced.
    Policy callback failures can only verify the saved boundary, not the
    original callback failure. A captured collection engine failure is replayed.
    Starting from a later snapshot verifies only its suffix.
    The optional progress callback runs after each frame's checks, before the
    final boundary and summary checks. It receives the tick and checked count.
    """
    if on_frame_verified is not None and not callable(on_frame_verified):
        raise ValueError('L2 replay progress callback must be callable')
    fields={'kind','schema_version','runtime','definition_ref','definitions','policies','soft_timeout_ms',
            'initial_snapshot','final_snapshot','initial_events','rounds','frames','external_inputs',
            'snapshots','startup_errors','end_errors','summary'}
    if not isinstance(trace,dict) or type(trace.get('schema_version')) is not int:
        raise ValueError('Unsupported L2 trace')
    version=trace['schema_version']
    if version>=2:fields=fields | {'snapshot_interval_ticks'}
    if version==3:fields=fields | {'failed_round'}
    if (set(trace)!=fields or trace['kind']!='bedwars-l2-run-trace' or version not in (1,2,3)):
        raise ValueError('Unsupported L2 trace')
    data=trace['definitions']
    if not isinstance(data,dict) or set(data)!={'profile','map','scenario'}:
        raise ValueError('Invalid L2 trace definitions')
    recorded=validate_l2_definitions(data['profile'],data['map'],data['scenario'])
    if definitions is None: definitions=recorded
    if (trace['runtime']!=runtime_info() or trace['definition_ref']!=l2_definition_ref(definitions) or
            l2_definition_ref(recorded)!=trace['definition_ref']):
        raise ValueError('L2 trace runtime or definitions mismatch')
    if not all(isinstance(trace[key],list) for key in ('rounds','frames','external_inputs','snapshots')):
        raise ValueError('Invalid L2 trace logs')
    if type(trace['soft_timeout_ms']) is not int or trace['soft_timeout_ms']<=0:
        raise ValueError('Invalid L2 soft timeout')
    if not isinstance(trace['summary'],dict): raise ValueError('Invalid L2 trace summary')
    failure=trace['summary'].get('failure')
    failure_fields={'type','message','tick','stage'}
    if isinstance(failure,dict) and failure.get('stage')=='frame_recording':failure_fields.add('frame_sha256')
    if failure is not None and (not isinstance(failure,dict) or set(failure)!=failure_fields or
            not isinstance(failure['type'],str) or not isinstance(failure['message'],str) or
            type(failure['tick']) is not int or failure['tick']<0 or
            failure['stage'] not in ('policy_validation','round_record_reservation','round_open','round_observation',
                                     'round_collection','external_input','external_record_reservation','external_capture',
                                     'external_recording','checkpoint_session',
                                     'advance','recording','frame_recording','snapshot_index')):
        raise ValueError('Invalid L2 failure record')
    if version==3 and (failure is None or failure['stage']!='round_collection'):
        raise ValueError('L2 failed round requires a collection engine failure')
    if failure is not None and failure['stage']=='snapshot_index' and version<2:
        raise ValueError('L2 snapshot index failure requires a versioned trace')
    if failure is not None and failure['stage']=='recording' and (
            failure['type']!='WorldFault' or failure['message']!=
            'World failed while creating match snapshot: L2 match snapshot utf8_bytes budget exceeded'):
        raise ValueError('L2 recording failure cannot yet be replay-verified')
    if failure is not None and failure['stage']=='external_recording' and (
            failure['type']!='WorldFault' or failure['message']!=
            'World failed while creating match snapshot: L2 match snapshot utf8_bytes budget exceeded'):
        raise ValueError('L2 external recording failure cannot yet be replay-verified')
    initial=trace['initial_snapshot']; start=initial['world']['state']['tick'] if from_tick is None else from_tick
    limits=initial['world']['state']['execution_limits']
    if version in (1,2) and (version==2)!=(limits['schema_version']>=9):
        raise ValueError('L2 trace version does not match its execution limits')
    if failure is not None and failure['stage']=='frame_recording' and limits['schema_version']<10:
        raise ValueError('L2 frame recording failure requires frame limits')
    if failure is not None and failure['stage'] in ('round_record_reservation','external_record_reservation') and limits['schema_version']<11:
        raise ValueError('L2 input record reservation failure requires count limits')
    if failure is not None and failure['stage']=='external_capture' and (
            limits['schema_version']<13 or failure['type']!='InputCaptureLimit' or failure['message']!=_CAPTURE_ERROR):
        raise ValueError('Invalid L2 external input capture failure')
    if failure is not None and failure['stage']=='checkpoint_session' and (
            limits['schema_version']<20 or failure['type']!='PolicySessionLimit' or failure['message']!=_SESSION_ERROR):
        raise ValueError('Invalid L2 policy session capacity failure')
    record_counts=limits.get('input_record_counts')
    if record_counts is not None and any(len(trace[name])>record_counts[name] for name in ('rounds','external_inputs')):
        raise ValueError('L2 input record count budget exceeded')
    round_bytes=0;roster_size=len(definitions.scenario.data['players'])
    reserve=_round_record_reservation(limits,roster_size)
    if reserve is not None:
        for row in trace['rounds']:
            _reserve_round_record(round_bytes,limits,roster_size)
            if _json_exceeds_limit(row,reserve):raise ValueError('L2 round record exceeded its internal reservation')
            round_bytes+=_bytes(row)
    if version==3:
        _reserve_input_record('rounds',len(trace['rounds']),record_counts)
        _reserve_round_record(round_bytes,limits,roster_size)
        if reserve is not None and _json_exceeds_limit(trace['failed_round'],reserve):
            raise ValueError('L2 failed round exceeded its internal reservation')
    external_bytes=0;reserve=_external_record_reservation(limits)
    if reserve is not None:
        for row in trace['external_inputs']:
            _reserve_external_record(external_bytes,limits)
            if _json_exceeds_limit(row,reserve):raise ValueError('L2 external record exceeded its internal reservation')
            external_bytes+=_bytes(row)
    interval=trace.get('snapshot_interval_ticks')
    if version>=2 and interval is not None and (type(interval) is not int or interval<1):
        raise ValueError('Invalid L2 snapshot interval')
    initial_events=sorted((event for value in initial['world']['state']['execution']['seen_messages'].values()
                           if (event:=json.loads(value))['category']=='fact'),key=lambda event:event['id'])
    _compare(trace['initial_events'],initial_events,initial['world']['state']['tick'],'$.initial_events')
    if type(start) is not int: raise ValueError('Replay start tick must be an integer')
    frame_bytes=0
    for number,frame in enumerate(trace['frames']):
        if not isinstance(frame,dict):raise ValueError('Invalid L2 frame')
        frame_bytes=_frame_size_after(frame,number,frame_bytes,limits.get('frame_record_limits'))
    previous_tick=-1; previous_frame=-1;index_bytes=0
    for number,item in enumerate(trace['snapshots']):
        if not isinstance(item,dict) or set(item)!={'tick','round_cursor','frame_cursor','external_cursor','snapshot'}:
            raise ValueError('Invalid L2 snapshot index entry')
        tick,cursor,frame_index,external=item['tick'],item['round_cursor'],item['frame_cursor'],item['external_cursor']
        if (type(tick) is not int or type(cursor) is not int or type(frame_index) is not int or type(external) is not int or
                tick<=previous_tick or frame_index<=previous_frame or
                not 0<=cursor<=len(trace['rounds']) or not 0<=frame_index<=len(trace['frames']) or
                not 0<=external<=len(trace['external_inputs']) or
                item['snapshot']['world']['state']['tick']!=tick):
            raise ValueError('Invalid L2 snapshot index order or cursor')
        index_bytes=_index_size_after(item,number,index_bytes,limits.get('snapshot_index_limits'))
        if frame_index==0:
            if item['snapshot']!=initial or cursor!=0 or external!=0: raise ValueError('Invalid initial L2 snapshot index')
        else:
            frame=trace['frames'][frame_index-1]
            if (frame.get('tick')!=tick or frame.get('round_cursor')!=cursor or frame.get('external_cursor')!=external or
                    frame.get('match_sha256')!=_hash(item['snapshot'])):
                raise ValueError('L2 indexed snapshot does not match its frame')
        previous_tick=tick; previous_frame=frame_index
    if not trace['snapshots'] or trace['snapshots'][0]['frame_cursor']!=0:
        raise ValueError('Missing initial L2 snapshot index')
    if version>=2:
        expected_ticks=[initial['world']['state']['tick']]
        for frame in trace['frames']:
            if not isinstance(frame,dict) or type(frame.get('tick')) is not int:
                raise ValueError('Invalid L2 frame in snapshot index schedule')
            tick=frame['tick']
            if interval is not None and tick%interval==0:
                if failure is None or failure['stage']!='snapshot_index' or tick!=failure['tick']:
                    expected_ticks.append(tick)
        if [item['tick'] for item in trace['snapshots']]!=expected_ticks:
            raise ValueError('L2 snapshot index schedule mismatch')
    entries=[entry for entry in trace['snapshots'] if entry['tick']==start]
    if not entries: raise ValueError(f'No indexed L2 snapshot at tick {start}')
    entry=entries[0]
    if set(entry)!={'tick','round_cursor','frame_cursor','external_cursor','snapshot'}:
        raise ValueError('Invalid L2 snapshot index entry')
    round_cursor=entry['round_cursor']; frame_cursor=entry['frame_cursor']; external_cursor=entry['external_cursor']
    if (type(round_cursor) is not int or type(frame_cursor) is not int or
            not 0<=round_cursor<=len(trace['rounds']) or not 0<=frame_cursor<=len(trace['frames'])):
        raise ValueError('Invalid L2 snapshot cursor')
    if frame_cursor==0:
        if entry['snapshot']!=initial or round_cursor!=0 or external_cursor!=0: raise ValueError('Invalid initial L2 snapshot index')
    else:
        previous=trace['frames'][frame_cursor-1]
        if (previous.get('tick')!=start or previous.get('round_cursor')!=round_cursor or
                previous.get('external_cursor')!=external_cursor or
                previous.get('match_sha256')!=_hash(entry['snapshot'])):
            raise ValueError('L2 indexed snapshot does not match its frame')
    match=L2MatchBoundary.restore(entry['snapshot'],definitions,world_type=L2MatchEngine)
    if match._published_state()['tick']!=start: raise ValueError('L2 snapshot tick mismatch')
    roster=[row['player_id'] for row in definitions.scenario.data['players']]
    _validate_policy_diagnostics(trace['startup_errors'],trace['end_errors'],roster,
                                 limits.get('policy_diagnostic_utf8_bytes_per_player'))
    quota=L2InputQuota(limits,roster) if 'input_aggregate_limits' in limits else None
    if quota is not None:
        for row in trace['rounds'][:round_cursor]:quota.add_round(row)
        for item in trace['external_inputs'][:external_cursor]:
            if item.get('error') is not None:raise ValueError('Faulted L2 input precedes an indexed boundary')
            quota.charge(item['bound_player_id'],item['bound_round_id'],item['packet'])
    if not isinstance(trace['policies'],dict) or set(trace['policies'])!=set(roster):
        raise ValueError('Invalid L2 policy roster')
    for identity in trace['policies'].values():
        if not isinstance(identity,dict) or set(identity)!={'name','version'}:
            raise ValueError('Invalid L2 policy identity')
        identifier(identity['name'],'policy name'); identifier(identity['version'],'policy version')
    if observer is not None: observer.initial(match.state)
    checked=0
    for frame in trace['frames'][frame_cursor:]:
        tick=match._published_state()['tick']+1
        if (not isinstance(frame,dict) or set(frame)!={'tick','terminated','truncated','match_sha256','events',
                                                       'round_cursor','external_cursor'} or frame['tick']!=tick):
            raise ValueError('Invalid or nonconsecutive L2 frame')
        target_external=frame['external_cursor']
        if type(target_external) is not int or not external_cursor<=target_external<=len(trace['external_inputs']):
            raise ValueError('Invalid L2 frame external-input cursor')
        while external_cursor<target_external:
            item=trace['external_inputs'][external_cursor]
            if _replay_external(match,item,tick-1,quota) is not None:
                raise ValueError('L2 external input failed before a completed frame')
            match.snapshot()
            external_cursor+=1
        target_cursor=frame['round_cursor']
        if type(target_cursor) is not int or target_cursor not in (round_cursor,round_cursor+1):
            raise ValueError('Invalid L2 frame round cursor')
        if target_cursor>round_cursor:
            if round_cursor>=len(trace['rounds']): raise ValueError('Missing L2 round')
            row=trace['rounds'][round_cursor]
            _replay_round(match,row,roster,tick-1,observer)
            if quota is not None:quota.add_round(row)
            round_cursor+=1
        result=match.advance()
        _compare({key:frame[key] for key in ('tick','terminated','truncated')},result,tick,'$.outcome')
        _compare(frame['events'],list(match._world.last_facts),tick,'$.events')
        _compare(frame['match_sha256'],_hash(match.snapshot()),tick,'$.match_sha256')
        if observer is not None: observer.frame(match.state,frame)
        checked+=1
        if on_frame_verified is not None: on_frame_verified(tick,checked)
    external_failure=None;external_prior=None
    while external_cursor<len(trace['external_inputs']):
        item=trace['external_inputs'][external_cursor]
        failing_snapshot=(failure is not None and failure['stage']=='external_recording' and
                          external_cursor+1==len(trace['external_inputs']))
        if failing_snapshot:external_prior=match.snapshot()
        issue=_replay_external(match,item,match._published_state()['tick'],quota)
        if issue is not None:
            if external_failure is not None or external_cursor+1!=len(trace['external_inputs']):
                raise ValueError('Invalid sequence after failed L2 external input')
            external_failure=issue
        elif not failing_snapshot:
            match.snapshot()
        external_cursor+=1
    reproduced=False;final_checked=False
    if version==3:
        if round_cursor!=len(trace['rounds']) or failure['tick']!=match._published_state()['tick']:
            raise ValueError('Invalid L2 collection failure boundary')
        prior=match.snapshot()
        _replay_failed_round(match,trace['failed_round'],roster,failure['tick'],failure,observer)
        _compare(trace['final_snapshot'],prior,failure['tick'],'$.final_snapshot')
        reproduced=True;final_checked=True
    if external_failure is not None:
        actual={**external_failure,'tick':match._published_state()['tick'],'stage':'external_input'}
        _compare(failure,actual,match._published_state()['tick'],'$.failure'); reproduced=True
    elif failure is not None and failure['stage']=='external_input':
        raise ValueError('Missing failed L2 external input')
    if failure is not None and failure['stage']=='external_recording':
        if external_prior is None or external_failure is not None or round_cursor!=len(trace['rounds']):
            raise ValueError('Missing L2 external input before recording failure')
        tick=match._published_state()['tick']
        try:
            match.snapshot()
        except Exception as error:
            actual={'type':type(error).__name__,'message':str(error),'tick':tick,'stage':'external_recording'}
            _compare(failure,actual,tick,'$.failure');reproduced=True
        else:
            raise ReplayMismatch(tick,'$.failure','recorded external snapshot failure','snapshot succeeded')
        _compare(trace['final_snapshot'],external_prior,tick,'$.final_snapshot');final_checked=True
    if failure is not None and failure['stage']=='external_capture' and (
            round_cursor!=len(trace['rounds']) or failure['tick']!=match._published_state()['tick']):
        raise ValueError('Invalid L2 external input capture failure boundary')
    if failure is not None and failure['stage']=='checkpoint_session' and (
            round_cursor!=len(trace['rounds']) or failure['tick']!=match._published_state()['tick']):
        raise ValueError('Invalid L2 policy session failure boundary')
    if failure is not None and failure['stage'] in ('round_record_reservation','external_record_reservation'):
        if round_cursor!=len(trace['rounds']):raise ValueError('Unconsumed L2 rounds before input reservation failure')
        tick=match._published_state()['tick'];current=match._published_state()['execution']['round']
        if current is not None and current['observed_tick']==tick:
            if not current['sealed'] or failure['stage']=='round_record_reservation':
                raise ValueError('Invalid L2 input reservation boundary')
        name='rounds' if failure['stage']=='round_record_reservation' else 'external_inputs'
        try:
            _reserve_input_record(name,len(trace[name]),record_counts)
            if name=='rounds':_reserve_round_record(round_bytes,limits,roster_size)
            else:_reserve_external_record(external_bytes,limits)
        except ValueError as error:
            actual={'type':type(error).__name__,'message':str(error),'tick':tick,'stage':failure['stage']}
            _compare(failure,actual,tick,'$.failure');reproduced=True
        else:
            raise ReplayMismatch(tick,'$.failure','recorded input reservation failure','reservation succeeded')
    if failure is not None and failure['stage']=='round_open':
        if round_cursor!=len(trace['rounds']): raise ValueError('Unconsumed L2 rounds before opening failure')
        tick=match._published_state()['tick']
        try:
            match.open_round(f'round-{tick}')
        except Exception as error:
            actual={'type':type(error).__name__,'message':str(error),'tick':tick,'stage':'round_open'}
            _compare(failure,actual,tick,'$.failure'); reproduced=True
        else:
            raise ReplayMismatch(tick,'$.failure','recorded opening failure','round opening succeeded')
    if failure is not None and failure['stage']=='round_observation':
        if round_cursor!=len(trace['rounds']): raise ValueError('Unconsumed L2 rounds before observation failure')
        tick=match._published_state()['tick'];prior=match.snapshot()
        match.open_round(f'round-{tick}')
        try:
            for player_id in roster: match.observe(player_id)
        except Exception as error:
            actual={'type':type(error).__name__,'message':str(error),'tick':tick,'stage':'round_observation'}
            _compare(failure,actual,tick,'$.failure'); reproduced=True
        else:
            raise ReplayMismatch(tick,'$.failure','recorded observation failure','observations succeeded')
        _compare(trace['final_snapshot'],prior,tick,'$.final_snapshot');final_checked=True
    if failure is not None and failure['stage']=='advance':
        if round_cursor<len(trace['rounds']):
            if round_cursor+1!=len(trace['rounds']): raise ValueError('Unconsumed L2 rounds before failure')
            row=trace['rounds'][round_cursor]
            _replay_round(match,row,roster,match._published_state()['tick'],observer)
            if quota is not None:quota.add_round(row)
            round_cursor+=1
        try:
            match.advance()
        except Exception as error:
            actual={'type':type(error).__name__,'message':str(error),'tick':match._published_state()['tick'],'stage':'advance'}
            _compare(failure,actual,match._published_state()['tick'],'$.failure'); reproduced=True
        else:
            raise ReplayMismatch(match._published_state()['tick'],'$.failure','recorded engine failure','advance succeeded')
    if failure is not None and failure['stage']=='recording':
        prior=match.snapshot()
        if round_cursor<len(trace['rounds']):
            if round_cursor+1!=len(trace['rounds']):raise ValueError('Unconsumed L2 rounds before recording failure')
            row=trace['rounds'][round_cursor]
            _replay_round(match,row,roster,match._published_state()['tick'],observer)
            if quota is not None:quota.add_round(row)
            round_cursor+=1
        match.advance()
        try:
            match.snapshot()
        except Exception as error:
            actual={'type':type(error).__name__,'message':str(error),'tick':match._published_state()['tick'],
                    'stage':'recording'}
            _compare(failure,actual,match._published_state()['tick'],'$.failure');reproduced=True
        else:
            raise ReplayMismatch(match._published_state()['tick'],'$.failure','recorded snapshot failure','snapshot succeeded')
        _compare(trace['final_snapshot'],prior,prior['world']['state']['tick'],'$.final_snapshot');final_checked=True
    if failure is not None and failure['stage']=='frame_recording':
        prior=match.snapshot()
        if round_cursor<len(trace['rounds']):
            if round_cursor+1!=len(trace['rounds']):raise ValueError('Unconsumed L2 rounds before frame failure')
            row=trace['rounds'][round_cursor]
            _replay_round(match,row,roster,match._published_state()['tick'],observer)
            if quota is not None:quota.add_round(row)
            round_cursor+=1
        result=match.advance();snapshot=match.snapshot()
        frame={'tick':result['tick'],'terminated':result['terminated'],'truncated':result['truncated'],
               'match_sha256':_hash(snapshot),'events':list(match._world.last_facts),
               'round_cursor':round_cursor,'external_cursor':external_cursor}
        try:
            _frame_size_after(frame,len(trace['frames']),frame_bytes,limits['frame_record_limits'])
        except Exception as error:
            actual={'type':type(error).__name__,'message':str(error),'tick':result['tick'],
                    'stage':'frame_recording','frame_sha256':_stream_hash(frame)}
            _compare(failure,actual,result['tick'],'$.failure');reproduced=True
        else:
            raise ReplayMismatch(result['tick'],'$.failure','recorded frame failure','recording succeeded')
        _compare(trace['final_snapshot'],prior,prior['world']['state']['tick'],'$.final_snapshot');final_checked=True
    if failure is not None and failure['stage']=='snapshot_index':
        tick=match._published_state()['tick']
        if (round_cursor!=len(trace['rounds']) or not trace['frames'] or
                trace['frames'][-1]['tick']!=tick or interval is None or tick%interval!=0):
            raise ValueError('Invalid L2 snapshot index failure boundary')
        entry={'tick':tick,'round_cursor':round_cursor,'frame_cursor':len(trace['frames']),
               'external_cursor':external_cursor,'snapshot':match.snapshot()}
        try:
            _index_size_after(entry,len(trace['snapshots']),index_bytes,limits['snapshot_index_limits'])
        except Exception as error:
            actual={'type':type(error).__name__,'message':str(error),'tick':tick,'stage':'snapshot_index'}
            _compare(failure,actual,tick,'$.failure');reproduced=True
        else:
            raise ReplayMismatch(tick,'$.failure','recorded snapshot index failure','indexing succeeded')
    if round_cursor!=len(trace['rounds']): raise ValueError('Unconsumed L2 rounds')
    if not final_checked:
        _compare(trace['final_snapshot'],match.snapshot(),match._published_state()['tick'],'$.final_snapshot')
    state=match._published_state(); episode=trace['initial_snapshot']['episode']; result=state['result']
    terminated=result is not None; truncated=state['tick']-episode['start_tick']>=episode['limit_ticks']
    rewards={pid:(0 if result is None or result['kind']=='draw' else
                  1 if state['players'][pid]['team_id']==result['winner_team_id'] else -1) for pid in roster}
    summary={'match_id':state['match_id'],'start_tick':episode['start_tick'],'tick':state['tick'],
             'terminated':terminated,'truncated':truncated,'result':deepcopy(result),'rewards':rewards,'failure':failure}
    _compare(trace['summary'],summary,state['tick'],'$.summary')
    if not (terminated or truncated or failure is not None or allow_active):
        raise ValueError('L2 trace ends before the episode is finished')
    return {'verified_from_tick':start,'final_tick':state['tick'],'checked_ticks':checked,
            'terminated':terminated,'truncated':truncated,'failure_reproduced':reproduced if failure else None}


def verify_trace(trace,definitions=None,*,from_tick=None,on_frame_verified=None):
    try:
        return _verify_trace(trace,definitions,from_tick=from_tick,on_frame_verified=on_frame_verified)
    except (KeyError,TypeError,IndexError,json.JSONDecodeError) as error:
        raise ValueError(f'Invalid or incomplete L2 trace: {error}') from error
