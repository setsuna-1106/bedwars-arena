"""L2 phase-60 damage and one atomic death/resource batch."""
from copy import deepcopy
import math

from ._l2_data_native import copy_l2_json
from .geometry import AABB, Vec2, distance_to_aabb
from .geometry_work import counted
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


def melee_target(state, definitions, player_id, *, excluded=(), _borrow_state=False):
    """Nearest true enemy AABB in aim and line of sight; hidden enemies count."""
    attacker=state['players'][player_id]
    if attacker['life']['kind']!='alive': return None
    profile=definitions.profile._data_view(); combat=profile['combat']; held=attacker['life']['held_item']
    if held is not None and profile['inventory']['items'][held]['melee_damage'] is None: return None
    terrain=Terrain.from_world(state,definitions.map._data_view()); source=_center(attacker)
    spatial=attacker['life']['spatial']; candidates=[]; excluded=set(excluded)
    threshold=math.cos(math.radians(combat['facing_half_angle_degrees']))
    width=profile['physics']['player_width']
    depth=profile['physics']['player_depth']
    radius=combat['range_blocks']
    # Body positions on the fixed L2 map are bounded. Keep the Vec2/AABB
    # constructors for tiny or unusual dimensions and caller-supplied states.
    scalar_boxes=_borrow_state and 0.01<=width<=10 and 0.01<=depth<=10
    if scalar_boxes:
        half_x,half_z=width/2,depth/2
    for order,row in enumerate(counted(definitions.scenario._data_view()['players'],'melee_target_checks',since=3)):
        target=state['players'][row['player_id']]
        if (target['team_id']==attacker['team_id'] or target['life']['kind']!='alive' or
                (target['player_id'],target['life_index']) in excluded):
            continue
        if scalar_boxes:
            position=target['life']['spatial']
            x,z=float(position['x']),float(position['z'])
            dx=max(x-half_x-source.x,0.0,source.x-(x+half_x))
            dz=max(z-half_z-source.z,0.0,source.z-(z+half_z))
            if dx>radius or dz>radius:
                continue
            delta_x,delta_z=x-source.x,z-source.z
            length=math.hypot(delta_x,delta_z)
            if length and (delta_x*spatial['facing_x']+delta_z*spatial['facing_z'])/length < threshold-1e-12:
                continue
            distance=math.hypot(dx,dz)
            if distance>radius:
                continue
            point=Vec2(x,z)
        else:
            point=_center(target); delta=point-source; length=delta.length()
            if length and (delta.x*spatial['facing_x']+delta.z*spatial['facing_z'])/length < threshold-1e-12:
                continue
            distance=distance_to_aabb(source,AABB.centered(point,width,depth))
            if distance>radius:
                continue
        if not terrain.line_of_sight(source,point): continue
        candidates.append((distance,order,target['player_id']))
    return min(candidates)[2] if candidates else None


def _killer(state, victim, tick, window):
    last=victim['life']['last_attacker']
    if last is None or not 0<=tick-last['attacked_at']<=window: return None
    killer=state['players'].get(last['player_id'])
    return last['player_id'] if killer is not None and killer['team_id']!=victim['team_id'] else None


def _phase_intents(state, tick):
    due=[]; voids=[]; damage=[]
    for raw in counted(state['execution']['pending_intents'],'combat_intent_checks',since=3):
        if raw['target_phase']!=60: continue
        if raw['created_at']!=tick: raise ValueError('Invalid void candidate time')
        due.append(raw)
        payload=raw['payload']
        if raw['kind']=='void_death_candidate':
            player=state['players'].get(payload['player_id'])
            if player is not None and player['life']['kind']=='alive' and player['life_index']==payload['life_index']:
                voids.append(raw)
        elif raw['kind']=='damage_candidate':
            from .l2_state import live_damage_target
            if payload['mechanism'] not in ('arrow','tnt'):
                raise ValueError('Only independent-entity damage may be queued')
            if live_damage_target(payload,state) is not None: damage.append(raw)
        else:
            raise ValueError('Unsupported L2 phase-60 intent')
    return due, voids, damage


def resolve_melee_and_deaths(state, definitions, tick, *, _borrow_state=False):
    """Freeze eligibility; settle melee, arrow, TNT, then all deaths together."""
    _require_phase(state,tick,60)
    profile=definitions.profile._data_view(); combat=profile['combat']; order=[r['player_id'] for r in definitions.scenario._data_view()['players']]
    due_intents,intents,damage_intents=_phase_intents(state,tick)
    voids={(i['payload']['player_id'],i['payload']['life_index']):i for i in intents}
    eligible=[]
    for pid in counted(order,'combat_attacker_checks',since=3):
        player=state['players'][pid]
        if player['life']['kind']!='alive' or (pid,player['life_index']) in voids: continue
        action=player['life']['interaction']
        if action is None or action['kind']!='attack' or tick<player['cooldowns'].get('attack',0): continue
        target=melee_target(state,definitions,pid,excluded=voids,_borrow_state=_borrow_state)
        if target is not None: eligible.append((pid,target))
    if not eligible and not due_intents: return None
    plan=ChangeSet.from_state(state); plan.consume_intents=[i['id'] for i in due_intents]
    old_players=state['players']; old_outcomes=state['execution']['action_outcomes']
    players=old_players.copy() if _borrow_state else deepcopy(old_players)
    outcomes=old_outcomes.copy() if _borrow_state else deepcopy(old_outcomes)
    lethal={}

    def edit_player(pid):
        if players[pid] is old_players[pid]:
            players[pid]=copy_l2_json(players[pid])
        return players[pid]

    def edit_outcomes(pid):
        bucket=outcomes.get(pid)
        if bucket is not None and bucket is old_outcomes.get(pid):
            outcomes[pid]=bucket.copy()
        return outcomes

    attacks=[]
    for attacker_id,target_id in counted(eligible,'combat_melee_candidates',since=3):
        attacker=state['players'][attacker_id]; target=state['players'][target_id]
        held=attacker['life']['held_item']
        item=None if held is None else profile['inventory']['items'][held]
        base=combat['unarmed_damage'] if item is None else item['melee_damage']
        if item is not None and item['category']=='sword':
            level=state['teams'][attacker['team_id']]['upgrades'].get('sharpened_swords',0)
            base+=profile['upgrades']['attack_sword_damage_bonus'][level]
        delta=_center(target)-_center(attacker)
        if delta.length()==0:
            spatial=attacker['life']['spatial']; delta=Vec2(spatial['facing_x'],spatial['facing_z'])
        impulse=delta.normalized()*combat['knockback_per_hit']
        attacks.append({'mechanism':'melee','player_id':attacker_id,'target_id':target_id,
                        'target_life':target['life_index'],'amount':base,'impulse':impulse,'cause':None})
    ranks={'arrow':0,'tnt':1}; roster_order={pid:i for i,pid in enumerate(order)}
    damage_intents.sort(key=lambda raw:(ranks[raw['payload']['mechanism']],
        raw['payload']['source']['entity_created_at'],raw['payload']['source']['entity_id'],
        roster_order[raw['payload']['target']['player_id']],raw['id']))
    for raw in counted(damage_intents,'combat_damage_candidates',since=3):
        payload=raw['payload']; source=payload['source']; target=payload['target']
        if (target['player_id'],target['life_index']) in voids: continue
        target_player=state['players'][target['player_id']]
        if target_player['team_id']==source['team_id'] and not (
                payload['mechanism']=='tnt' and source['player_id']==target['player_id']):
            continue
        attacks.append({'mechanism':payload['mechanism'],'player_id':source['player_id'],
                        'target_id':target['player_id'],'target_life':target['life_index'],
                        'amount':payload['amount'],'impulse':Vec2(payload['knockback_x'],payload['knockback_z']),
                        'cause':{'category':'intent','id':raw['id']}})
    for hit in counted(attacks,'combat_hit_checks',since=3):
        attacker_id,target_id,mechanism=hit['player_id'],hit['target_id'],hit['mechanism']
        attacker=edit_player(attacker_id) if mechanism=='melee' else players[attacker_id]
        target=players[target_id]
        if mechanism=='melee': attacker['cooldowns']['attack']=tick+combat['attack_interval_ticks']
        if target['life']['kind']!='alive' or target['life_index']!=hit['target_life']: continue
        life=target['life']
        is_self=mechanism=='tnt' and attacker_id==target_id
        protected=not is_self and any(e['effect_type']=='spawn_protection' and tick<e['expires_at']
            for e in counted(life['effects'],'combat_effect_checks',since=3))
        if protected or tick<target['cooldowns'].get('hurt',0) or life['vitality']['health']<=0:
            plan.emit(kind=f'{mechanism}_blocked',tick=tick,phase=60,caused_by=hit['cause'],
                      payload={'player_id':attacker_id,'target_player_id':target_id,
                               'reason':'protection' if protected else 'hurt_interval'})
            continue
        armor=state['teams'][target['team_id']]['upgrades'].get('reinforced_armor',0)
        reduction=min(combat['armor_reduction_cap'],combat['armor_reduction'][target['progression']['armor_tier']]
                      +profile['upgrades']['armor_reduction_bonus'][armor])
        damage=hit['amount']*(1-reduction); vitality=life['vitality']
        absorbed=min(vitality['absorption'],damage)
        health=min(vitality['health'],max(0,damage-absorbed))
        if absorbed+health<=0: continue
        target=edit_player(target_id); life=target['life']; vitality=life['vitality']
        vitality['absorption']-=absorbed; vitality['health']-=health
        target['cooldowns']['hurt']=tick+combat['hurt_interval_ticks']
        if not is_self: life['last_attacker']={'player_id':attacker_id,'attacked_at':tick}
        remove_effects(target,'invisibility')
        if life['interaction'] is not None and life['interaction']['kind']=='consume':
            interrupt_interaction(state,target,tick,'DAMAGED',edit_outcomes(target_id))
        reset_regeneration(plan,definitions,target,tick)
        spatial=life['spatial']
        knock=add_knockback(Vec2(spatial['knockback_x'],spatial['knockback_z']),hit['impulse'],profile['physics'])
        spatial['knockback_x']=knock.x; spatial['knockback_z']=knock.z
        if vitality['health']<=0:
            killer=_killer({'players':players},target,tick,combat['attribution_window_ticks']) if is_self else attacker_id
            lethal[target_id]=(killer,mechanism)
        plan.emit(kind=f'{mechanism}_hit',tick=tick,phase=60,caused_by=hit['cause'],
                  payload={'player_id':attacker_id,'target_player_id':target_id,
                           'absorption_damage':absorbed,'health_damage':health})
    dead=[]
    for pid in counted(order,'combat_death_checks',since=3):
        before=state['players'][pid]
        if before['life']['kind']!='alive': continue
        void=voids.get((pid,before['life_index']))
        if void is None and pid not in lethal: continue
        killer=_killer(state,before,tick,combat['attribution_window_ticks']) if void else lethal[pid][0]
        pos=void['payload']['position'] if void else before['life']['spatial']
        dead.append({'player_id':pid,'life_index':before['life_index'],'killer':killer,
                     'final':state['teams'][before['team_id']]['bed_state']['status']!='present',
                     'reason':'void' if void else lethal[pid][1],'x':pos['x'],'z':pos['z'],
                     'resources':{key:before['life']['inventory'].get(key,0) for key in RESOURCE_PRIORITY},
                     'tallies':{key:{'received':0,'dropped':0,'destroyed':0} for key in RESOURCE_PRIORITY},
                     'entities':[]})
    dying={entry['player_id'] for entry in dead}
    for entry in counted(dead,'combat_life_transitions',since=3):
        pid=entry['player_id']; player=edit_player(pid)
        interrupt_interaction(state,player,tick,'LIFE_ENDED',edit_outcomes(pid))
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
            edit_player(entry['killer'])['stats'][key]+=1
    # Group by recipient and resource before allocating finite slots; dead players
    # never receive and no resource received in this batch can be transferred again.
    for receiver_id in counted(order,'combat_receiver_checks',since=3):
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
                if accepted:
                    receiver=edit_player(receiver_id); inventory=receiver['life']['inventory']
                    inventory[item]=inventory.get(item,0)+accepted
                tally['received']=accepted; remaining=quantity-accepted
                pos=receiver['life']['spatial']
                if remaining and safe_ground(state,definitions,pos['x'],pos['z']):
                    entry['entities'].extend(create_ground(plan,state,definitions,tick=tick,item=item,quantity=remaining,
                        x=pos['x'],z=pos['z'],delay=profile['ground_items']['death_pickup_delay_ticks'],
                        source={'kind':'death','source_id':entry['player_id']}))
                    tally['dropped']=remaining
                else: tally['destroyed']=remaining
    for entry in counted(dead,'combat_resource_checks',since=3):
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
                           'resources':entry['tallies'],'entity_ids':entry['entities'],
                           'batch_ids':[plan.entities[eid]['source']['batch_id'] for eid in entry['entities']]})
    plan.execution_updates['action_outcomes']=outcomes
    for pid in order:
        if players[pid]!=state['players'][pid]: plan.players[pid]=players[pid]
    return plan
