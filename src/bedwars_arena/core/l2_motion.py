"""L2 phase-30 movement, speed effects, map boundaries and void candidates."""
from copy import deepcopy
from functools import lru_cache
import math

from ._l2_visibility_native import prepare_clear_motion, prepare_path_support
from .geometry import AABB, Vec2
from .geometry_work import charge
from .l2_life import _require_phase, effective_physics
from .messages import Intent
from .physics import combined_velocity, move_player
from .terrain import Terrain
from .transactions import ChangeSet


@lru_cache(maxsize=4)
def _boundary_edges(bounds):
    x0,x1,z0,z1=bounds
    return (((x0-1,z0-1,'boundary','west'), AABB(x0-1,x0,z0-1,z1+1)),
            ((x1,z0-1,'boundary','east'), AABB(x1,x1+1,z0-1,z1+1)),
            ((x0-1,z0-1,'boundary','north'), AABB(x0-1,x1+1,z0-1,z0)),
            ((x0-1,z1,'boundary','south'), AABB(x0-1,x1+1,z1,z1+1)))


class _BoundedTerrain(Terrain):
    """Add the four map edges to the shared swept collision solver."""

    _bounded_obstacles=None

    def obstacles(self):
        if self._bounded_obstacles is not None:
            charge('boundary_obstacle_sort',len(self._bounded_obstacles))
            return self._bounded_obstacles
        values=super().obstacles()+_boundary_edges(self.bounds)
        charge('boundary_obstacle_sort',len(values))
        ordered=tuple(sorted(values,key=lambda pair:pair[0]))
        object.__setattr__(self,'_bounded_obstacles',ordered)
        return ordered


_IDLE_DIRECTION = Vec2(0,0)


def _motion_player(player, borrow):
    if borrow:
        life = player['life']
        return {**player, 'life': {**life, 'spatial': life['spatial'].copy()}}
    return deepcopy(player)


def process_motion(state, definitions, tick, *, _borrow_state=False):
    """Compute one tick from the shared complete boundary and current actions."""
    _require_phase(state,tick,30)
    source=Terrain.from_world(state,definitions.map._data_view())
    terrain=_BoundedTerrain._from_validated(source)
    path_support=clear_motion=None
    prepared=False
    plan=ChangeSet.from_state(state)
    profile=definitions.profile._data_view()
    base_physics=profile['physics']
    speed_physics={**base_physics,'speed_blocks_per_tick':
                   base_physics['speed_blocks_per_tick'] * profile['consumables']['speed_multiplier']}
    for row in definitions.scenario._data_view()['players']:
        pid=row['player_id']; player=state['players'][pid]
        if player['life']['kind']!='alive': continue
        life=player['life']; spatial=life['spatial']; action=life['movement']
        direction=_IDLE_DIRECTION if action is None else Vec2(action['params']['x'],action['params']['z'])
        length=0.0 if action is None else direction.length()
        impulse=spatial['knockback_x'] or spatial['knockback_z']
        if not length and not impulse:
            if spatial['velocity_x'] or spatial['velocity_z']:
                updated=_motion_player(player,_borrow_state)
                updated['life']['spatial'].update(velocity_x=0.0,velocity_z=0.0)
                plan.players[pid]=updated
            continue
        if not prepared:
            if _borrow_state:
                clear_motion=prepare_clear_motion(terrain,_boundary_edges(terrain.bounds),base_physics)
            prepared=True
        if _borrow_state:
            physics=speed_physics if any(e['effect_type']=='speed' for e in life['effects']) else base_physics
        else:
            physics=effective_physics(profile,player)
        cleared=None
        knockback=None
        if clear_motion is not None:
            if impulse:
                knockback=Vec2(spatial['knockback_x'],spatial['knockback_z'])
                stop=physics['knockback_stop_below']
                effective=knockback if knockback.length() >= stop else Vec2(0,0)
                try:
                    velocity=combined_velocity(direction,effective,physics)
                except (ArithmeticError,ValueError):
                    # Unusual numeric profiles can fail during normalization.
                    # Let the original solver charge its earlier terrain checks.
                    pass
                else:
                    cleared=clear_motion(spatial['x'],spatial['z'],velocity.x,velocity.z)
            elif 0 < length < math.inf:
                speed=physics['speed_blocks_per_tick']
                cleared=clear_motion(spatial['x'],spatial['z'],direction.x/length*speed,direction.z/length*speed)
        if cleared is None:
            if path_support is None:
                path_support=prepare_path_support(terrain)
            motion=move_player(position=Vec2(spatial['x'],spatial['z']),direction=direction,
                knockback=knockback if knockback is not None else Vec2(spatial['knockback_x'],spatial['knockback_z']),
                terrain=terrain,
                physics=physics,_path_support=path_support)
            x,z=motion.position.x,motion.position.z
            knock_x,knock_z=motion.knockback.x,motion.knockback.z
            contacts,iteration_limit,void=motion.contacts,motion.iteration_limit_reached,motion.void_candidate
        else:
            x,z,void=cleared
            knock_x=knock_z=0.0
            # Resolve impulse normalization and decay with the same CPython
            # float operations as move_player. Rust proves only the sweep.
            if knockback is not None:
                decayed=effective*physics['knockback_decay']
                if decayed.length() >= stop:
                    knock_x,knock_z=decayed.x,decayed.z
            contacts,iteration_limit=(),False
        updated=_motion_player(player,_borrow_state)
        dest=updated['life']['spatial']
        dest.update(x=x,z=z,velocity_x=x-spatial['x'],velocity_z=z-spatial['z'],
                    knockback_x=knock_x,knockback_z=knock_z)
        changed=dest!=spatial if _borrow_state else updated!=player
        if changed: plan.players[pid]=updated
        if contacts:
            plan.emit(kind='movement_collision',tick=tick,phase=30,
                payload={'player_id':pid,'life_index':player['life_index'],
                         'contacts':[{'obstacle':list(key),'normal':[nx,nz]} for key,nx,nz in contacts]})
        if iteration_limit:
            plan.diagnostics.append({'tick':tick,'phase':30,'player_id':pid,'reason':'collision_iteration_limit'})
        if void:
            plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='void_death_candidate',
                created_at=tick,target_phase=60,payload={'player_id':pid,'life_index':player['life_index'],
                    'position':{'x':x,'z':z}}))
    return plan if plan.players or plan.add_intents or plan.facts or plan.diagnostics else None
