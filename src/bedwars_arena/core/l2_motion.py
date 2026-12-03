"""L2 phase-30 movement, speed effects, map boundaries and void candidates."""
from copy import deepcopy

from ._l2_visibility_native import prepare_path_support
from .geometry import AABB, Vec2
from .geometry_work import charge
from .l2_life import _require_phase, effective_physics
from .messages import Intent
from .physics import move_player
from .terrain import Terrain
from .transactions import ChangeSet


class _BoundedTerrain(Terrain):
    """Add the four map edges to the shared swept collision solver."""

    _bounded_obstacles=None

    def obstacles(self):
        if self._bounded_obstacles is not None:
            charge('boundary_obstacle_sort',len(self._bounded_obstacles))
            return self._bounded_obstacles
        x0,x1,z0,z1=self.bounds
        edges=(( (x0-1,z0-1,'boundary','west'), AABB(x0-1,x0,z0-1,z1+1)),
               ( (x1,z0-1,'boundary','east'), AABB(x1,x1+1,z0-1,z1+1)),
               ( (x0-1,z0-1,'boundary','north'), AABB(x0-1,x1+1,z0-1,z0)),
               ( (x0-1,z1,'boundary','south'), AABB(x0-1,x1+1,z1,z1+1)))
        values=super().obstacles()+edges
        charge('boundary_obstacle_sort',len(values))
        ordered=tuple(sorted(values,key=lambda pair:pair[0]))
        object.__setattr__(self,'_bounded_obstacles',ordered)
        return ordered


def process_motion(state, definitions, tick):
    """Compute one tick from the shared complete boundary and current actions."""
    _require_phase(state,tick,30)
    source=Terrain.from_world(state,definitions.map._data_view())
    terrain=_BoundedTerrain._from_validated(source)
    path_support=prepare_path_support(terrain)
    plan=ChangeSet.from_state(state)
    profile=definitions.profile._data_view()
    for row in definitions.scenario._data_view()['players']:
        pid=row['player_id']; player=state['players'][pid]
        if player['life']['kind']!='alive': continue
        life=player['life']; spatial=life['spatial']; action=life['movement']
        direction=Vec2(0,0) if action is None else Vec2(action['params']['x'],action['params']['z'])
        if not direction.length() and not spatial['knockback_x'] and not spatial['knockback_z']:
            if spatial['velocity_x'] or spatial['velocity_z']:
                updated=deepcopy(player)
                updated['life']['spatial']['velocity_x']=0.0; updated['life']['spatial']['velocity_z']=0.0
                plan.players[pid]=updated
            continue
        motion=move_player(position=Vec2(spatial['x'],spatial['z']),direction=direction,
            knockback=Vec2(spatial['knockback_x'],spatial['knockback_z']),terrain=terrain,
            physics=effective_physics(profile,player),_path_support=path_support)
        updated=deepcopy(player); dest=updated['life']['spatial']
        dest.update(x=motion.position.x,z=motion.position.z,
                    velocity_x=motion.position.x-spatial['x'],velocity_z=motion.position.z-spatial['z'],
                    knockback_x=motion.knockback.x,knockback_z=motion.knockback.z)
        if updated!=player: plan.players[pid]=updated
        if motion.contacts:
            plan.emit(kind='movement_collision',tick=tick,phase=30,
                payload={'player_id':pid,'life_index':player['life_index'],
                         'contacts':[{'obstacle':list(key),'normal':[nx,nz]} for key,nx,nz in motion.contacts]})
        if motion.iteration_limit_reached:
            plan.diagnostics.append({'tick':tick,'phase':30,'player_id':pid,'reason':'collision_iteration_limit'})
        if motion.void_candidate:
            plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='void_death_candidate',
                created_at=tick,target_phase=60,payload={'player_id':pid,'life_index':player['life_index'],
                    'position':{'x':motion.position.x,'z':motion.position.z}}))
    return plan if plan.players or plan.add_intents or plan.facts or plan.diagnostics else None
