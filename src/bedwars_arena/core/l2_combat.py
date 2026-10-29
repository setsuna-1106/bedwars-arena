"""L2 directional melee and one atomic phase-60 death/resource batch.

Arrow/TNT handlers are deliberately not fabricated here. Their later phase-60
integration must preserve the fixed qualification and source ordering contract.
"""
from copy import deepcopy
import math

from .geometry import AABB, Vec2, distance_to_aabb
from .l2_items import capacity_for, create_ground, safe_ground
from .l2_life import _require_phase, interrupt_interaction, remove_effects, reset_regeneration
from .messages import ScheduledTask
from .physics import add_knockback
from .terrain import Terrain
from .transactions import ChangeSet

RESOURCE_PRIORITY=('emerald','diamond','gold','iron')


def _center(player):
    spatial=player['life']['spatial']
    return Vec2(spatial['x'],spatial['z'])


def melee_target(state, definitions, player_id, *, excluded=()):
    """Nearest true enemy AABB in aim and line of sight; hidden enemies count."""
    attacker=state['players'][player_id]
    if attacker['life']['kind']!='alive': return None
    profile=definitions.profile.data; combat=profile['combat']; held=attacker['life']['held_item']
    if held is not None and profile['inventory']['items'][held]['melee_damage'] is None: return None
    terrain=Terrain.from_world(state,definitions.map.data); source=_center(attacker)
    spatial=attacker['life']['spatial']; candidates=[]; excluded=set(excluded)
    threshold=math.cos(math.radians(combat['facing_half_angle_degrees']))
    for order,row in enumerate(definitions.scenario.data['players']):
        target=state['players'][row['player_id']]
        if (target['team_id']==attacker['team_id'] or target['life']['kind']!='alive' or
                (target['player_id'],target['life_index']) in excluded):
            continue
        point=_center(target); delta=point-source; length=delta.length()
        if length and (delta.x*spatial['facing_x']+delta.z*spatial['facing_z'])/length < threshold-1e-12:
            continue
        box=AABB.centered(point,profile['physics']['player_width'],profile['physics']['player_depth'])
        distance=distance_to_aabb(source,box)
        if distance>combat['range_blocks'] or not terrain.line_of_sight(source,point): continue
        candidates.append((distance,order,target['player_id']))
    return min(candidates)[2] if candidates else None


def _killer(state, victim, tick, window):
    last=victim['life']['last_attacker']
    if last is None or not 0<=tick-last['attacked_at']<=window: return None
    killer=state['players'].get(last['player_id'])
    return last['player_id'] if killer is not None and killer['team_id']!=victim['team_id'] else None


def _void_intents(state, tick):
    due=[]; active=[]
    for raw in state['execution']['pending_intents']:
        if raw['target_phase']!=60: continue
        if raw['kind']!='void_death_candidate':
            raise ValueError('L2 arrow/TNT damage handlers are not implemented')
        if raw['created_at']!=tick: raise ValueError('Invalid void candidate time')
        due.append(raw)
        payload=raw['payload']; player=state['players'].get(payload['player_id'])
        if player is not None and player['life']['kind']=='alive' and player['life_index']==payload['life_index']:
            active.append(raw)
    return due, active


def resolve_melee_and_deaths(state, definitions, tick):
    """Freeze melee qualification, settle sequential hits, then all deaths together."""
    _require_phase(state,tick,60)
    profile=definitions.profile.data; combat=profile['combat']; order=[r['player_id'] for r in definitions.scenario.data['players']]
    due_intents,intents=_void_intents(state,tick)
    voids={(i['payload']['player_id'],i['payload']['life_index']):i for i in intents}
    eligible=[]
    for pid in order:
        player=state['players'][pid]
        if player['life']['kind']!='alive' or (pid,player['life_index']) in voids: continue
        action=player['life']['interaction']
        if action is None or action['kind']!='attack' or tick<player['cooldowns'].get('attack',0): continue
        target=melee_target(state,definitions,pid,excluded=voids)
        if target is not None: eligible.append((pid,target))
    if not eligible and not due_intents: return None
    plan=ChangeSet.from_state(state); plan.consume_intents=[i['id'] for i in due_intents]
    players=deepcopy(state['players']); lethal={}
    outcomes=deepcopy(state['execution']['action_outcomes'])
    for attacker_id,target_id in eligible:
        attacker=players[attacker_id]; target=players[target_id]
        attacker['cooldowns']['attack']=tick+combat['attack_interval_ticks']
        life=target['life']
        protected=any(e['effect_type']=='spawn_protection' and tick<e['expires_at'] for e in life['effects'])
        if protected or tick<target['cooldowns'].get('hurt',0) or life['vitality']['health']<=0:
            plan.emit(kind='melee_blocked',tick=tick,phase=60,
                      payload={'player_id':attacker_id,'target_player_id':target_id,
                               'reason':'protection' if protected else 'hurt_interval'})
            continue
        held=attacker['life']['held_item']
        item=None if held is None else profile['inventory']['items'][held]
        base=combat['unarmed_damage'] if item is None else item['melee_damage']
        if item is not None and item['category']=='sword':
            level=state['teams'][attacker['team_id']]['upgrades'].get('sharpened_swords',0)
            base+=profile['upgrades']['attack_sword_damage_bonus'][level]
        armor=state['teams'][target['team_id']]['upgrades'].get('reinforced_armor',0)
        reduction=min(combat['armor_reduction_cap'],combat['armor_reduction'][target['progression']['armor_tier']]
                      +profile['upgrades']['armor_reduction_bonus'][armor])
        damage=base*(1-reduction); vitality=life['vitality']
        absorbed=min(vitality['absorption'],damage)
        health=min(vitality['health'],max(0,damage-absorbed))
        if absorbed+health<=0: continue
        vitality['absorption']-=absorbed; vitality['health']-=health
        target['cooldowns']['hurt']=tick+combat['hurt_interval_ticks']
        life['last_attacker']={'player_id':attacker_id,'attacked_at':tick}
        remove_effects(target,'invisibility')
        interrupt_interaction(state,target,tick,'DAMAGED',outcomes)
        reset_regeneration(plan,definitions,target,tick)
        delta=_center(target)-_center(attacker)
        if delta.length()==0:
            a=attacker['life']['spatial']; delta=Vec2(a['facing_x'],a['facing_z'])
        impulse=delta.normalized()*combat['knockback_per_hit']; spatial=life['spatial']
        knock=add_knockback(Vec2(spatial['knockback_x'],spatial['knockback_z']),impulse,profile['physics'])
        spatial['knockback_x']=knock.x; spatial['knockback_z']=knock.z
        if vitality['health']<=0: lethal[target_id]=attacker_id
        plan.emit(kind='melee_hit',tick=tick,phase=60,
                  payload={'player_id':attacker_id,'target_player_id':target_id,
                           'absorption_damage':absorbed,'health_damage':health})
    dead=[]
    for pid in order:
        before=state['players'][pid]
        if before['life']['kind']!='alive': continue
        void=voids.get((pid,before['life_index']))
        if void is None and pid not in lethal: continue
        killer=_killer(state,before,tick,combat['attribution_window_ticks']) if void else lethal[pid]
        pos=void['payload']['position'] if void else before['life']['spatial']
        dead.append({'player_id':pid,'life_index':before['life_index'],'killer':killer,
                     'final':state['teams'][before['team_id']]['bed_state']['status']!='present',
                     'reason':'void' if void else 'melee','x':pos['x'],'z':pos['z'],
                     'resources':{key:before['life']['inventory'].get(key,0) for key in RESOURCE_PRIORITY},
                     'tallies':{key:{'received':0,'dropped':0,'destroyed':0} for key in RESOURCE_PRIORITY},
                     'entities':[]})
    dying={entry['player_id'] for entry in dead}
    for entry in dead:
        pid=entry['player_id']; player=players[pid]
        interrupt_interaction(state,player,tick,'LIFE_ENDED',outcomes)
        action=player['life']['movement']
        if action is not None:
            from .controls import _outcome
            _outcome({'request_records':state['execution']['request_records'],'action_outcomes':outcomes},
                     pid,action,tick,'LIFE_ENDED')
        player['cooldowns']={}
        for tool in ('axe_tier','pickaxe_tier'):
            if player['progression'][tool] is not None: player['progression'][tool]=1
        if entry['final']:
            player['life']={'kind':'eliminated','eliminated_at':tick,'reason':'final_death'}
            player['stats']['final_deaths']+=1
        else:
            due=tick+profile['life']['respawn_delay_ticks']
            player['life']={'kind':'respawning','died_at':tick,'respawn_at':due}
            player['stats']['deaths']+=1
            plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='respawn',created_at=tick,
                execute_at=due,phase=10,source_order=order.index(pid),
                payload={'player_id':pid,'life_index':entry['life_index'],'respawn_at':due}))
        if entry['killer'] is not None:
            key='final_kills' if entry['final'] else 'kills'
            players[entry['killer']]['stats'][key]+=1
    # Group by recipient and resource before allocating finite slots; dead players
    # never receive and no resource received in this batch can be transferred again.
    for receiver_id in order:
        entries=[entry for entry in dead if entry['killer']==receiver_id]
        if not entries: continue
        receiver=players[receiver_id]
        can_receive=receiver_id not in dying and receiver['life']['kind']=='alive'
        for item in RESOURCE_PRIORITY:
            for entry in entries:
                quantity=entry['resources'][item]
                if not quantity: continue
                tally=entry['tallies'][item]
                if not can_receive:
                    tally['destroyed']=quantity; continue
                inventory=receiver['life']['inventory']; accepted=min(quantity,capacity_for(inventory,item,profile))
                if accepted: inventory[item]=inventory.get(item,0)+accepted
                tally['received']=accepted; remaining=quantity-accepted
                pos=receiver['life']['spatial']
                if remaining and safe_ground(state,definitions,pos['x'],pos['z']):
                    entry['entities'].extend(create_ground(plan,state,definitions,tick=tick,item=item,quantity=remaining,
                        x=pos['x'],z=pos['z'],delay=profile['ground_items']['death_pickup_delay_ticks'],
                        source={'kind':'death','source_id':entry['player_id']}))
                    tally['dropped']=remaining
                else: tally['destroyed']=remaining
    for entry in dead:
        if entry['killer'] is None:
            for item in RESOURCE_PRIORITY:
                quantity=entry['resources'][item]
                if not quantity: continue
                tally=entry['tallies'][item]
                if safe_ground(state,definitions,entry['x'],entry['z']):
                    entry['entities'].extend(create_ground(plan,state,definitions,tick=tick,item=item,quantity=quantity,
                        x=entry['x'],z=entry['z'],delay=profile['ground_items']['death_pickup_delay_ticks'],
                        source={'kind':'death','source_id':entry['player_id']}))
                    tally['dropped']=quantity
                else: tally['destroyed']=quantity
        for item in RESOURCE_PRIORITY:
            if sum(entry['tallies'][item].values())!=entry['resources'][item]:
                raise ValueError('Death resource conservation failed')
        plan.emit(kind='player_died',tick=tick,phase=60,
                  payload={'player_id':entry['player_id'],'life_index':entry['life_index'],
                           'reason':entry['reason'],'killer_id':entry['killer'],'final':entry['final'],
                           'resources':entry['tallies'],'entity_ids':entry['entities']})
    plan.execution_updates['action_outcomes']=outcomes
    for pid in order:
        if players[pid]!=state['players'][pid]: plan.players[pid]=players[pid]
    return plan
