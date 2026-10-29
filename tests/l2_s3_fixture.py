"""Narrow real-tick fixture for S3 handlers, not a complete L2 engine.

It fails if the scenario requires an unimplemented S2/S4 feature. Timers and
inputs are never postponed, and every transaction goes through the shared engine
plan validator. This lets S3 timing be exercised before the full L2 runner exists.
"""
from copy import deepcopy

from bedwars_arena.core.geometry import AABB, Vec2
from bedwars_arena.core.l2_combat import resolve_melee_and_deaths
from bedwars_arena.core.l2_bed import check_bed_action, complete_bed_break
from bedwars_arena.core.l2_controls import process_controls
from bedwars_arena.core.l2_generators import expire_ground, generator_attempt
from bedwars_arena.core.l2_life import complete_consumption, effective_physics, expire_effect, natural_regeneration, respawn
from bedwars_arena.core.l2_state import L2Boundary, validate_l2_state
from bedwars_arena.core.l2_upgrades import buy_upgrade
from bedwars_arena.core.messages import PHASES, ScheduledTask
from bedwars_arena.core.physics import move_player
from bedwars_arena.core.terrain import Terrain
from bedwars_arena.core.transactions import ChangeSet, apply_plan


def submit(state, definitions, round_id, requests):
    world=L2Boundary(definitions,state); world.open_round(round_id)
    packets=[]
    for pid,player in state['players'].items():
        if player['life']['kind']!='alive': continue
        packets.append({'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                        'decision_round_id':round_id,'observed_tick':state['tick'],
                        'life_index':player['life_index'],'requests':requests.get(pid,[])})
    world.receive_actions_batch(packets); world.seal_round()
    return world.state


def step(initial,definitions):
    state=deepcopy(initial); tick=state['tick']+1; facts=[]; work=0
    current=state['execution']['round']
    if current is not None and current['observed_tick']==state['tick'] and not current['sealed']:
        raise ValueError('Fixture cannot advance an unsealed round')

    def commit(plan):
        nonlocal state,work
        if plan is None: return
        work+=1
        if work>state['execution_limits']['work_items_per_tick']: raise ValueError('Fixture work budget exceeded')
        state,produced=apply_plan(state,plan,budget=state['execution_limits'],
            validate=lambda candidate:validate_l2_state(candidate,definitions))
        facts.extend(item.to_dict() for item in produced)

    for phase in PHASES:
        execution=state['execution']; execution['cursor']={'tick':tick,'phase':phase}; execution['revision']+=1
        if phase==20: commit(process_controls(state,definitions,tick))
        if phase==30:
            terrain=Terrain.from_world(state,definitions.map.data); plan=ChangeSet.from_state(state)
            for pid,player in state['players'].items():
                if player['life']['kind']!='alive': continue
                life=player['life']; spatial=life['spatial']
                if life['movement'] is not None: raise ValueError('Fixture does not implement S2 movement inputs')
                if not spatial['knockback_x'] and not spatial['knockback_z']: continue
                motion=move_player(position=Vec2(spatial['x'],spatial['z']),direction=Vec2(0,0),
                    knockback=Vec2(spatial['knockback_x'],spatial['knockback_z']),terrain=terrain,
                    physics=effective_physics(definitions.profile.data,player))
                if motion.void_candidate: raise ValueError('Fixture does not simulate void motion')
                updated=deepcopy(player); dest=updated['life']['spatial']
                dest.update(x=motion.position.x,z=motion.position.z,
                            velocity_x=motion.position.x-spatial['x'],velocity_z=motion.position.z-spatial['z'],
                            knockback_x=motion.knockback.x,knockback_z=motion.knockback.z)
                plan.players[pid]=updated
            if plan.players: commit(plan)
        if phase==32:
            profile=definitions.profile.data; physics=profile['physics']; ground=profile['ground_items']
            for player in state['players'].values():
                if player['life']['kind']!='alive': continue
                p=player['life']['spatial']; box=AABB.centered(Vec2(p['x'],p['z']),physics['player_width'],
                    physics['player_depth']).expanded(ground['pickup_horizontal_expansion'],ground['pickup_horizontal_expansion'])
                for entity in state['entities'].values():
                    if (entity['kind']=='ground_item' and entity['pickup_ready_at']<=tick<entity['expires_at'] and
                            box.contains_closed(Vec2(entity['spatial']['x'],entity['spatial']['z']))):
                        raise ValueError('Fixture does not implement S2 pickup')
        if phase==35:
            for pid in state['players']:
                commit(check_bed_action(state,definitions,tick,pid))
        if phase==40:
            for request in list(state['execution']['pending_requests']):
                if request['tick']!=tick or request['phase']!=40: continue
                if request['kind']!='buy_upgrade': raise ValueError('Fixture does not implement S2 purchases')
                commit(buy_upgrade(state,definitions,tick,request))
        if phase==45:
            if any(r['tick']==tick and r['phase']==45 for r in state['execution']['pending_requests']):
                raise ValueError('Fixture does not implement S2 item transfers')
            for pid in state['players']:
                commit(complete_consumption(state,definitions,tick,pid))
        if phase==50:
            for pid in state['players']:
                commit(complete_bed_break(state,definitions,tick,pid))
        if phase==60: commit(resolve_melee_and_deaths(state,definitions,tick))
        while state['execution']['pending_tasks']:
            task=ScheduledTask.from_dict(state['execution']['pending_tasks'][0])
            if (task.execute_at,task.phase)!=(tick,phase): break
            if task.kind=='expire_l2_effect': plan=expire_effect(state,definitions,task)
            elif task.kind=='natural_regeneration': plan=natural_regeneration(state,definitions,task)
            elif task.kind=='respawn': plan=respawn(state,definitions,task)
            elif task.kind=='generator_spawn': plan=generator_attempt(state,definitions,task)
            elif task.kind=='expire_ground_item': plan=expire_ground(state,task)
            else: raise ValueError('Fixture cannot process '+task.kind)
            commit(plan)
    state['tick']=tick
    validate_l2_state(state,definitions,boundary=True)
    return state,facts
