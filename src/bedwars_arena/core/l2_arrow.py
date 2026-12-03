"""L2 arrow charging, swept collision and lifetime transactions."""
from copy import deepcopy
import math

from ._l2_visibility_native import prepare_projectile_sweep, prepare_projectile_targets
from .controls import _outcome
from .geometry import AABB, Vec2
from .geometry_work import charge, charge_visits, counted, geometry_budget_allows
from .l2_life import _require_phase
from .legality import _pending_void
from .messages import Intent, ScheduledTask
from .terrain import Terrain
from .transactions import ChangeSet


def _end_action(plan,state,player,tick,reason,status):
    updated=deepcopy(player); action=updated['life']['interaction']; updated['life']['interaction']=None
    outcomes=deepcopy(state['execution']['action_outcomes'])
    _outcome({'request_records':state['execution']['request_records'],'action_outcomes':outcomes},
             player['player_id'],action,tick,reason,status=status)
    plan.players[player['player_id']]=updated; plan.execution_updates['action_outcomes']=outcomes
    return updated


def check_shoot(state,definitions,tick,player_id):
    _require_phase(state,tick,35)
    player=state['players'][player_id]
    if player['life']['kind']!='alive': return None
    action=player['life']['interaction']
    if action is None or action['kind']!='shoot': return None
    life=player['life']
    if life['held_item']=='bow' and life['inventory'].get('arrow',0)>0 and not _pending_void(state,player): return None
    plan=ChangeSet.from_state(state)
    _end_action(plan,state,player,tick,'TARGET_INVALIDATED','interrupted')
    return plan


def complete_shoot(state,definitions,tick,player_id):
    """Recheck the live bow/arrow and create an independent arrow atomically."""
    _require_phase(state,tick,45)
    player=state['players'][player_id]
    if player['life']['kind']!='alive' or _pending_void(state,player): return None
    action=player['life']['interaction']
    if action is None or action['kind']!='shoot': return None
    profile=definitions.profile._data_view(); rules=profile['arrow']
    if tick<action['started_at']+rules['charge_ticks']: return None
    life=player['life']; pos=life['spatial']; start=Vec2(pos['x'],pos['z'])
    facing=Vec2(pos['facing_x'],pos['facing_z']); origin=start+facing*rules['spawn_offset']
    terrain=Terrain.from_world(state,definitions.map._data_view())
    if (life['held_item']!='bow' or life['inventory'].get('arrow',0)<1 or
            not terrain.contains(origin) or not terrain.line_of_sight(start,origin) or
            any(box.min_x<origin.x<box.max_x and box.min_z<origin.z<box.max_z for _,box in terrain.iter_obstacles())):
        plan=ChangeSet.from_state(state); _end_action(plan,state,player,tick,'TARGET_INVALIDATED','interrupted')
        return plan
    plan=ChangeSet.from_state(state); updated=_end_action(plan,state,player,tick,'COMPLETED','completed')
    bag=updated['life']['inventory']; bag['arrow']-=1
    if not bag['arrow']: del bag['arrow']
    eid=plan.allocate(); expires=tick+rules['expires_after_ticks']; velocity=facing*rules['speed_per_tick']
    plan.entities[eid]={'entity_id':eid,'kind':'arrow','created_at':tick,'expires_at':expires,
        'source':{'player_id':player_id,'life_index':player['life_index'],'team_id':player['team_id']},
        'spatial':{'x':origin.x,'z':origin.z,'velocity_x':velocity.x,'velocity_z':velocity.z}}
    plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='expire_arrow',created_at=tick,
        execute_at=expires,phase=0,source_order=0,payload={'entity_id':eid}))
    plan.emit(kind='arrow_fired',tick=tick,phase=45,
              payload={'player_id':player_id,'life_index':player['life_index'],'entity_id':eid})
    return plan


def _point_entry(start,delta,box):
    """Closed swept point/AABB entry time; exact ties are resolved by caller."""
    lo,hi=0.0,1.0
    for value,step,low,high in ((start.x,delta.x,box.min_x,box.max_x),
                                (start.z,delta.z,box.min_z,box.max_z)):
        if step==0:
            if value<low or value>high: return None
            continue
        first,last=sorted(((low-value)/step,(high-value)/step))
        lo=max(lo,first); hi=min(hi,last)
        if lo>hi: return None
    return lo if 0<=lo<=1 and hi>0 else None


def _exit_time(start,delta,bounds):
    x0,x1,z0,z1=bounds; end=start+delta; times=[]
    for value,step,finish,low,high in ((start.x,delta.x,end.x,x0,x1),(start.z,delta.z,end.z,z0,z1)):
        if step>0 and finish>=high: times.append((high-value)/step)
        elif step<0 and finish<low: times.append((low-value)/step)
    return min(times) if times else None


class _ArrowTerrain:
    """Prepare one terrain view for the arrows in phase 30."""
    def __init__(self,map_data):
        self._map=map_data
        self._terrain=None
        self._sweep=None
        self._players=None
        self._targets={}

    def hit(self,state,start,delta):
        terrain=Terrain.from_world(state,self._map,_reuse=self._terrain)
        obstacles=terrain.obstacles()
        if terrain is self._terrain:
            charge_visits('obstacle_build',len(obstacles))
            charge('obstacle_sort',len(obstacles))
        else:
            self._sweep=prepare_projectile_sweep(obstacles)
            self._terrain=terrain
        if self._sweep is not None and geometry_budget_allows(len(obstacles)):
            at=self._sweep(start,delta)
            if not math.isnan(at):
                charge_visits('obstacle_candidates',len(obstacles))
                return (None if math.isinf(at) else at),terrain.bounds
        at=min((time for _,box in counted(obstacles,'obstacle_candidates')
                if (time:=_point_entry(start,delta,box)) is not None),default=None)
        return at,terrain.bounds

    def player_hit(self,state,start,delta,team,roster,physics):
        if self._sweep is None or not geometry_budget_allows(len(roster)):
            return None
        players=state['players']
        if players is not self._players:
            self._players=players
            self._targets={}
        execution=state['execution']
        excluded={(row['player_id'],row['life_index']) for row in execution['pending_deaths']}
        excluded.update((row['payload'].get('player_id'),row['payload'].get('life_index'))
                        for row in execution['pending_intents'] if row['kind']=='void_death_candidate')
        key=team,frozenset(excluded)
        targets=self._targets.get(key)
        if targets is None:
            ids=[]; boxes=[]
            for index,row in enumerate(roster):
                pid=row['player_id']; player=players[pid]; life=player['life']
                if life['kind']!='alive' or player['team_id']==team or (pid,player['life_index']) in excluded:
                    continue
                pos=life['spatial']
                box=AABB.centered(Vec2(pos['x'],pos['z']),physics['player_width'],physics['player_depth'])
                ids.append((index,pid))
                boxes.append((box.min_x,box.max_x,box.min_z,box.max_z))
            targets=self._targets[key]=ids,prepare_projectile_targets(boxes) if boxes else None
        ids,scan=targets
        if scan is None and ids:
            return None
        charge_visits('projectile_player_candidates',len(roster))
        hit=scan(start,delta) if scan is not None else None
        if hit is None:
            return ()
        index,at=hit
        roster_index,pid=ids[index]
        return ((at,1,roster_index,pid),)


def move_arrow(state,definitions,tick,entity_id,*,_terrain=None,_profile=None,_roster=None):
    """Sweep after player motion; walls/beds win ties over player AABBs."""
    _require_phase(state,tick,30)
    entity=state['entities'].get(entity_id)
    if entity is None or entity['kind']!='arrow' or entity['created_at']>=tick: return None
    profile=definitions.profile._data_view() if _profile is None else _profile
    roster=definitions.scenario._data_view()['players'] if _roster is None else _roster
    spatial=entity['spatial']; start=Vec2(spatial['x'],spatial['z'])
    delta=Vec2(spatial['velocity_x'],spatial['velocity_z'])
    if _terrain is None:
        _terrain=_ArrowTerrain(definitions.map._data_view())
    terrain_hit,bounds=_terrain.hit(state,start,delta)
    hits=[] if terrain_hit is None else [(terrain_hit,0,0,None)]
    target_hits=(_terrain.player_hit(state,start,delta,entity['source']['team_id'],roster,profile['physics'])
                 if _roster is not None else None)
    if target_hits is None:
        for index,row in enumerate(counted(roster,'projectile_player_candidates')):
            player=state['players'][row['player_id']]
            if (player['life']['kind']!='alive' or player['team_id']==entity['source']['team_id'] or
                    _pending_void(state,player)):
                continue
            pos=player['life']['spatial']; box=AABB.centered(Vec2(pos['x'],pos['z']),
                profile['physics']['player_width'],profile['physics']['player_depth'])
            at=_point_entry(start,delta,box)
            if at is not None: hits.append((at,1,index,player['player_id']))
    else:
        hits.extend(target_hits)
    outside=_exit_time(start,delta,bounds)
    if outside is not None: hits.append((outside,2,0,None))
    plan=ChangeSet.from_state(state)
    if not hits:
        end=start+delta
        updated=deepcopy(entity) if _roster is None else {**entity,'spatial':spatial.copy()}
        updated['spatial']['x']=end.x; updated['spatial']['z']=end.z; plan.entities[entity_id]=updated
        return plan
    at,kind,_,target_id=min(hits)
    plan.entities[entity_id]=None
    if kind==1:
        target=state['players'][target_id]; source=entity['source']; impulse=delta.normalized()*profile['arrow']['knockback']
        payload={'source':{**source,'entity_id':entity_id,'entity_created_at':entity['created_at']},
            'target':{'player_id':target_id,'life_index':target['life_index']},'mechanism':'arrow',
            'amount':profile['arrow']['damage'],'knockback_x':impulse.x,'knockback_z':impulse.z}
        plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='damage_candidate',created_at=tick,
                                             target_phase=60,payload=payload))
        event='arrow_collided_player'
    else:
        event='arrow_collided_terrain' if kind==0 else 'arrow_left_map'
    plan.emit(kind=event,tick=tick,phase=30,
              payload={'entity_id':entity_id,'fraction':at,'target_player_id':target_id})
    return plan


def expire_arrow(state,task):
    _require_phase(state,task.execute_at,0)
    if task.kind!='expire_arrow' or set(task.payload)!={'entity_id'}: raise ValueError('Invalid arrow expiry task')
    plan=ChangeSet.from_state(state); plan.consume_tasks.append(task.task_id)
    entity=state['entities'].get(task.payload['entity_id'])
    if (task.task_id in state['execution']['cancelled'] or entity is None or entity['kind']!='arrow' or
            entity['expires_at']!=task.execute_at):
        plan.diagnostics.append({'tick':task.execute_at,'phase':0,'task_id':task.task_id,'reason':'stale_instance'})
        return plan
    plan.entities[entity['entity_id']]=None
    plan.emit(kind='arrow_expired',tick=task.execute_at,phase=0,
              payload={'entity_id':entity['entity_id']},caused_by={'category':'task','id':task.task_id})
    return plan
