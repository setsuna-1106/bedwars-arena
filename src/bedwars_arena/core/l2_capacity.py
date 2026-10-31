"""Internal deterministic counts for L2 capacity monitoring and validation."""
from collections import Counter
import json


def pending_feedback_base(state,now):
    """Return the start of the undelivered window and per-player non-event counts."""
    execution=state['execution']; current=execution['round']; history=execution['round_history']
    since=(max((tick for tick in history.values() if tick<now),default=now) if current is None
           else current['observed_tick'])
    previous_ids={name for name,tick in history.items() if tick==since}
    counts={pid:0 for pid in state['players']}
    for pid in counts:
        counts[pid]+=sum(value['result']['processed_tick'] is not None and
                         since<value['result']['processed_tick']<=now
                         for value in execution['request_records'].get(pid,{}).values())
        counts[pid]+=sum(isinstance(error,dict) and error.get('decision_round_id') in previous_ids and
                         isinstance(error.get('reason'),str)
                         for error in execution['packet_errors'].get(pid,[]))
        counts[pid]+=sum(since<outcome['at_tick']<=now
                         for outcome in execution['action_outcomes'].get(pid,[]))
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
    # Trace records can include diagnostic integers outside the engine's safe
    # state range; use the recorder's JSON encoding instead of state validation.
    return len(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),
                          allow_nan=False).encode('utf-8'))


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
    references=snapshot['public_references']['teams']
    result={'schema_version':1,'tick':state['tick'],'snapshot_utf8_bytes':_bytes(snapshot),
            'execution_counts':count,'execution_utf8_bytes':{name:_bytes(value) for name,value in groups.items()},
            'pending_feedback_by_player':pending_feedback_counts(state),
            'feedback_history_by_player':{pid:{'action_outcomes':len(execution['action_outcomes'].get(pid,[])),
                'packet_errors':len(execution['packet_errors'].get(pid,[]))} for pid in state['players']},
            'entities_by_kind':dict(entities),
            'public_references_by_team':{team:{'count':len(value['instances']),'utf8_bytes':_bytes(value)}
                                         for team,value in references.items()}}
    if records is not None:
        keys=('rounds','frames','external_inputs','snapshots')
        if not isinstance(records,dict) or set(records)!=set(keys) or not all(isinstance(records[k],list) for k in keys):
            raise ValueError('Expected four L2 record collections')
        result['record_collections']={key:{'count':len(records[key]),'utf8_bytes':_bytes(records[key])} for key in keys}
    return result
