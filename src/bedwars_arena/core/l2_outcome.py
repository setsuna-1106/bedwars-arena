"""L2 elimination, scheduled bed destruction and Game End transactions.

The score order is the adopted platform experiment (BW-TIME-01), not a claim
that all present-day Hypixel modes use these exact tie rules.
"""
from copy import deepcopy

from .l2_life import _require_phase
from .transactions import ChangeSet


def active_teams(state,definitions):
    return [team['team_id'] for team in definitions.map._data_view()['teams'] if any(
        p['team_id']==team['team_id'] and p['life']['kind']!='eliminated' for p in state['players'].values())]


def scores_for(state,teams):
    return {team:{'remaining_players':sum(p['team_id']==team and p['life']['kind']!='eliminated'
                                           for p in state['players'].values()),
                  'attributed_beds':state['execution']['attributed_beds'][team]} for team in teams}


def score_leaders(scores):
    if not scores: return []
    best=max((score['remaining_players'],score['attributed_beds']) for score in scores.values())
    return [team for team,score in scores.items() if (score['remaining_players'],score['attributed_beds'])==best]


def _result(plan,*,tick,reason,leaders,scores,cause=None):
    winner=leaders[0] if len(leaders)==1 else None
    plan.result={'kind':'win' if winner is not None else 'draw','winner_team_id':winner,
                 'reason':reason,'tick':tick,'leaders':leaders,'scores':scores}
    plan.emit(kind='match_finished',tick=tick,phase=90,payload=deepcopy(plan.result),caused_by=cause)


def natural_outcome(state,definitions,tick):
    _require_phase(state,tick,90)
    if state['result'] is not None: return None
    active=active_teams(state,definitions)
    if len(active)>=2: return None
    plan=ChangeSet.from_state(state)
    _result(plan,tick=tick,reason='elimination' if active else 'mutual_elimination',leaders=active,scores={})
    return plan


def global_beds(state,definitions,task):
    tick=task.execute_at; _require_phase(state,tick,50)
    if task.kind!='global_bed_destruction' or task.payload: raise ValueError('Invalid global bed task')
    plan=ChangeSet.from_state(state); plan.consume_tasks.append(task.task_id)
    if task.task_id in state['execution']['cancelled']:
        plan.diagnostics.append({'tick':tick,'phase':50,'task_id':task.task_id,'reason':'cancelled'})
        return plan
    for definition in definitions.map._data_view()['teams']:
        team_id=definition['team_id']; team=state['teams'][team_id]
        if team['bed_state']['status']!='present': continue
        updated=deepcopy(team); updated['bed_state']={'status':'destroyed','destroyed_at':tick}
        plan.teams[team_id]=updated
        plan.emit(kind='bed_destroyed_globally',tick=tick,phase=50,payload={'team_id':team_id},
                  caused_by={'category':'task','id':task.task_id})
    return plan


def game_end(state,definitions,task):
    tick=task.execute_at; _require_phase(state,tick,90)
    if task.kind!='game_end' or task.payload: raise ValueError('Invalid game-end task')
    plan=ChangeSet.from_state(state); plan.consume_tasks.append(task.task_id)
    if task.task_id in state['execution']['cancelled'] or state['result'] is not None:
        reason='cancelled' if task.task_id in state['execution']['cancelled'] else 'already_decided'
        plan.diagnostics.append({'tick':tick,'phase':90,'task_id':task.task_id,'reason':reason})
        return plan
    active=active_teams(state,definitions)
    if len(active)<2: raise ValueError('Natural outcome must be settled before Game End')
    scores=scores_for(state,active)
    _result(plan,tick=tick,reason='game_end',leaders=score_leaders(scores),scores=scores,
            cause={'category':'task','id':task.task_id})
    return plan
