"""An observation-only L2 raider that plans its movement during melee."""

from copy import deepcopy
from dataclasses import dataclass
import math

from bedwars_arena.core.geometry import AABB, Vec2, distance_to_aabb
from bedwars_arena.core.physics import add_knockback, move_player
from bedwars_arena.core.terrain import Terrain

from .l2_scripts import ToolRaider


_STOP = Vec2(0, 0)
_STEPS = (_STOP, *(Vec2(x, z) for x, z in (
    (0, -1), (1, 0), (0, 1), (-1, 0), (1, -1), (1, 1), (-1, 1), (-1, -1),
)))
# A standard melee impulse decays below the movement threshold within this window.
_KNOCKBACK_TICKS = 16


@dataclass(frozen=True, slots=True)
class _Opponent:
    player_id: str
    position: Vec2
    facing: Vec2
    body: AABB
    incoming_damage: float
    hits_to_defeat: int


def _visible_terrain(observation):
    ground, walls, beds = set(), set(), []
    for cell in observation['visible_cells']:
        x, z = cell['x'], cell['z']
        if cell['ground'] is not None:
            ground.add((x, z))
        if cell['wall'] is not None:
            walls.add((x, z))
        if cell['bed'] is not None:
            beds.append((cell['bed'], x, z))
    bounds = observation['static_map']['bounds']
    return Terrain(ground, walls, tuple(beds), (
        bounds['min_x'], bounds['max_x'], bounds['min_z'], bounds['max_z'],
    ))


def _melee_impulse(position, opponent, strength):
    away = (position - opponent.position).normalized()
    return (away if away != _STOP else opponent.facing) * strength


def _safe_knockback_ticks(position, direction, knockback, terrain, physics):
    for tick in range(_KNOCKBACK_TICKS):
        if knockback == _STOP:
            break
        motion = move_player(position=position, direction=direction, knockback=knockback,
                             terrain=terrain, physics=physics)
        if motion.void_candidate or not terrain.contains(motion.position):
            return tick
        position, knockback = motion.position, motion.knockback
    return _KNOCKBACK_TICKS


def _possible_hit_room(motion, direction, opponents, impulse, terrain, physics):
    worst_hit = _KNOCKBACK_TICKS
    for _, opponent in opponents:
        hit = _melee_impulse(motion.position, opponent, impulse)
        velocity = add_knockback(motion.knockback, hit, physics)
        room = _safe_knockback_ticks(motion.position, direction, velocity, terrain, physics)
        worst_hit = min(worst_hit, room)
    return worst_hit


class TacticalRaider(ToolRaider):
    """Choose spacing, edge safety and retreat before issuing L2 melee actions."""

    name = 'l2-tactical-raider'
    version = '1.0'

    def __init__(self, *, builder_id=None):
        super().__init__(builder_id=builder_id)
        self._motion_history = None

    def save_session(self):
        return super().save_session() | {'motion_history': deepcopy(self._motion_history)}

    def restore_session(self, state):
        if not isinstance(state, dict) or 'motion_history' not in state:
            raise ValueError('Invalid tactical raider session')
        base = state.copy()
        history = base.pop('motion_history')
        if history is not None:
            if (not isinstance(history, dict) or set(history) != {'tick', 'life_index', 'health', 'knockback'} or
                    type(history['tick']) is not int or history['tick'] < 0 or
                    type(history['life_index']) is not int or history['life_index'] < 1 or
                    type(history['health']) not in (int, float) or
                    not math.isfinite(history['health']) or history['health'] <= 0 or
                    not isinstance(history['knockback'], list) or len(history['knockback']) != 2):
                raise ValueError('Invalid tactical raider motion history')
            Vec2(*history['knockback'])
        super().restore_session(base)
        self._motion_history = deepcopy(history)

    def _combat(self, observation, me, requests):
        rules = observation['rules']
        combat, physics = rules['combat'], rules['physics']
        tick = observation['observed_tick']
        health = me['health'] + me['absorption']
        history = self._motion_history
        knockback = _STOP
        if history is not None and history['life_index'] == me['life_index'] and history['tick'] < tick:
            knockback = Vec2(*history['knockback']) * physics['knockback_decay'] ** (tick - history['tick'])
        else:
            history = None
        self._motion_history = {'tick': tick, 'life_index': me['life_index'], 'health': health, 'knockback': [0, 0]}
        if not observation['visible_enemies'] and knockback.length() < physics['knockback_stop_below']:
            return False

        if any(effect['kind'] == 'speed' for effect in me['effects']):
            physics = dict(physics, speed_blocks_per_tick=(
                physics['speed_blocks_per_tick'] * rules['consumables']['speed_multiplier']
            ))
        speed = physics['speed_blocks_per_tick']
        reach = combat['range_blocks']
        alert = reach + speed * combat['attack_interval_ticks']
        origin = Vec2(**me['position'])
        terrain = _visible_terrain(observation)
        opponents, weapon = self._opponents(observation, me, origin, terrain, alert)
        impulse = combat['knockback_per_hit']
        if history is not None and health < history['health'] and opponents:
            # Incoming hit direction is private. Use the nearest plausible melee source.
            source = min(opponents, key=lambda opponent: (distance_to_aabb(origin, opponent.body), opponent.player_id))
            if distance_to_aabb(origin, source.body) <= reach:
                knockback = add_knockback(knockback, _melee_impulse(origin, source, impulse), physics)
        if knockback.length() < physics['knockback_stop_below']:
            knockback = _STOP
        self._motion_history['knockback'] = [knockback.x, knockback.z]
        if not opponents and knockback == _STOP:
            return False

        incoming = max((opponent.incoming_damage for opponent in opponents), default=0)
        can_finish = (len(opponents) == 1 and opponents[0].hits_to_defeat == 1 and
                      distance_to_aabb(origin, opponents[0].body) <= reach and health > incoming)
        retreat = health <= 2 * incoming and not can_finish
        preferred = max(0.0, reach - 2 * speed)

        best_score = None
        direction, target = _STOP, None
        for step in _STEPS:
            motion = move_player(position=origin, direction=step, knockback=knockback,
                                 terrain=terrain, physics=physics)
            position = motion.position
            if motion.void_candidate or not terrain.contains(position):
                continue
            distances = [(distance_to_aabb(position, opponent.body), opponent) for opponent in opponents]
            nearest = min((distance for distance, _ in distances), default=0)
            # Reserve room for approaching enemies before they enter melee range.
            threats = [(distance, opponent) for distance, opponent in distances if
                       terrain.line_of_sight(position, opponent.position)]
            aim = min(((distance, opponent) for distance, opponent in threats if distance <= reach),
                      key=lambda pair: (pair[1].hits_to_defeat, pair[0], pair[1].player_id), default=None)
            residual_room = _safe_knockback_ticks(position, step, motion.knockback, terrain, physics)
            has_ground = terrain.ground_at(math.floor(position.x), math.floor(position.z))
            hit_room = _possible_hit_room(motion, step, threats, impulse, terrain, physics)
            safety = (residual_room, has_ground, hit_room)
            if retreat:
                score = (*safety, nearest, aim is not None)
            else:
                spacing_error = max(0.0, abs(nearest - preferred) - speed / 2)
                score = (*safety, aim is not None, -spacing_error)
            if best_score is None or score > best_score:
                best_score = score
                direction, target = step, aim[1] if aim is not None else None

        self._movement(observation, requests, (direction.x, direction.z))
        if target is None:
            self._cancel_interaction(observation, requests)
        else:
            self._turn(observation, me, requests, (target.position.x, target.position.z))
            if weapon is None and me['held_item'] is not None:
                requests.append(self._request(observation, 'select_item', {'item': None}))
            else:
                self._select(observation, me, requests, weapon)
            self._interaction(observation, requests, 'attack', {})
        return True

    def _opponents(self, observation, me, origin, terrain, alert):
        rules = observation['rules']
        items, combat = rules['inventory']['items'], rules['combat']
        physics, upgrades = rules['physics'], rules['upgrades']
        own_upgrades = observation['own_team']['upgrades']
        sword_bonus = upgrades['attack_sword_damage_bonus'][own_upgrades.get('sharpened_swords', 0)]

        def damage(item):
            spec = items[item]
            return spec['melee_damage'] + (sword_bonus if spec['category'] == 'sword' else 0)

        weapon = max((item for item in me['inventory'] if items[item]['melee_damage'] is not None),
                     key=lambda item: (damage(item), item == me['held_item'], item), default=None)
        outgoing = damage(weapon) if weapon is not None else combat['unarmed_damage']
        armor = combat['armor_reduction']
        mitigation = min(combat['armor_reduction_cap'], armor[me['armor_tier']] +
                         upgrades['armor_reduction_bonus'][own_upgrades.get('reinforced_armor', 0)])
        opponents = []
        for enemy in observation['visible_enemies']:
            position = Vec2(**enemy['position'])
            body = AABB.centered(position, physics['player_width'], physics['player_depth'])
            if distance_to_aabb(origin, body) > alert or not terrain.line_of_sight(origin, position):
                continue
            held = enemy['held_item']
            shown_damage = items[held]['melee_damage'] if held is not None else None
            # A visible tool or material can be swapped for a sword in the next round.
            incoming = max(shown_damage or 0, items['wooden_sword']['melee_damage']) * (1 - mitigation)
            hits = math.ceil(enemy['health'] / (outgoing * (1 - armor[enemy['armor_tier']])))
            opponents.append(_Opponent(enemy['player_id'], position, Vec2(**enemy['facing']), body,
                                       incoming, hits))
        return opponents, weapon
