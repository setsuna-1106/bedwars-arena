"""L2's fixed-duration enemy-bed interaction, independent of mining work."""
from copy import deepcopy

from .controls import _outcome
from .geometry import Vec2, distance
from .l2_life import _require_phase
from .legality import _aim
from .terrain import Terrain
from .transactions import ChangeSet


def bed_error(state, definitions, player_id, target_id):
    player=state['players'][player_id]
    if player['life']['kind']!='alive': return 'WRONG_LIFE'
    if (any(intent['kind']=='void_death_candidate' and intent['payload']['player_id']==player_id and
            intent['payload']['life_index']==player['life_index'] for intent in state['execution']['pending_intents']) or
            any(entry['player_id']==player_id and entry['life_index']==player['life_index']
                for entry in state['execution']['pending_deaths'])):
        return 'WRONG_LIFE'
    if target_id not in state['teams'] or state['teams'][target_id]['bed_state']['status']!='present':
        return 'INVALID_TARGET'
    if target_id==player['team_id']: return 'FRIENDLY_TARGET'
    life=player['life']; item=life['held_item']; profile=definitions.profile._data_view()
    if item is not None and not profile['inventory']['items'][item]['break_allowed']:
        return 'ITEM_NOT_HELD'
    definition=next(team for team in definitions.map._data_view()['teams'] if team['team_id']==target_id)
    x,z=definition['bed']['x'],definition['bed']['z']; target=Vec2(x+0.5,z+0.5)
    spatial=life['spatial']; position=Vec2(spatial['x'],spatial['z'])
    if distance(position,target)>profile['building']['range_blocks']: return 'OUT_OF_RANGE'
    if not _aim(player,target,profile['building']['facing_half_angle_degrees']): return 'BAD_FACING'
    if not Terrain.from_world(state,definitions.map._data_view()).line_of_sight(position,target,ignore=(x,z,'bed',target_id)):
        return 'OCCLUDED'
    return None


def check_bed_action(state, definitions, tick, player_id):
    """At phase 35, interrupt immediately when actual qualification is lost."""
    _require_phase(state,tick,35)
    player=state['players'][player_id]
    if player['life']['kind']!='alive': return None
    action=player['life']['interaction']
    if action is None or action['kind']!='break_bed': return None
    reason=bed_error(state,definitions,player_id,action['params']['team_id'])
    progress=tick-action['started_at']
    if reason is None and progress==action['progress']: return None
    plan=ChangeSet.from_state(state); updated=deepcopy(player)
    if reason is None:
        updated['life']['interaction']['progress']=progress
    else:
        outcomes=deepcopy(state['execution']['action_outcomes'])
        _outcome({'request_records':state['execution']['request_records'],'action_outcomes':outcomes},
                 player_id,action,tick,'TARGET_INVALIDATED')
        updated['life']['interaction']=None; plan.execution_updates['action_outcomes']=outcomes
    plan.players[player_id]=updated
    return plan


def complete_bed_break(state, definitions, tick, player_id):
    """First still-legal completion destroys a bed exactly once at phase 50."""
    _require_phase(state,tick,50)
    player=state['players'][player_id]
    if player['life']['kind']!='alive': return None
    action=player['life']['interaction']
    if action is None or action['kind']!='break_bed': return None
    if tick<action['started_at']+definitions.profile._data_view()['building']['bed_break_duration_ticks']: return None
    plan=ChangeSet.from_state(state); updated=deepcopy(player); updated['life']['interaction']=None
    outcomes=deepcopy(state['execution']['action_outcomes'])
    error=bed_error(state,definitions,player_id,action['params']['team_id'])
    _outcome({'request_records':state['execution']['request_records'],'action_outcomes':outcomes},
             player_id,action,tick,'TARGET_INVALIDATED' if error else 'COMPLETED',
             status='interrupted' if error else 'completed')
    plan.players[player_id]=updated; plan.execution_updates['action_outcomes']=outcomes
    if error is None:
        target=action['params']['team_id']; team=deepcopy(state['teams'][target])
        team['bed_state']={'status':'destroyed','destroyed_at':tick}; plan.teams[target]=team
        counters=deepcopy(state['execution']['attributed_beds']); counters[player['team_id']]+=1
        plan.execution_updates['attributed_beds']=counters
        plan.emit(kind='bed_destroyed',tick=tick,phase=50,
                  payload={'player_id':player_id,'team_id':target,'attacker_team_id':player['team_id']})
    return plan
