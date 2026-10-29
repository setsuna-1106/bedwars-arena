"""Controlled phase-level L2 tests; these do not stand in for an L2 runner."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_life import (complete_consumption, effective_physics, expire_effect,
                                        natural_regeneration, reset_regeneration, respawn)
from bedwars_arena.core.l2_state import L2Boundary, validate_l2_state
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.geometry import Vec2
from bedwars_arena.core.physics import move_player
from bedwars_arena.core.terrain import Terrain
from bedwars_arena.core.scheduler import _json
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.core.world_state import _id

LIMITS={'schema_version':1,'purpose':'temporary_test','active_scheduled_tasks':1024,
        'pending_intents':512,'ground_entities':512,'other_entities':128,
        'seen_messages_and_requests':50000,'work_items_per_tick':4096,
        'input_bytes_per_player_per_round':4096,'public_references_per_team':4096,
        'pending_feedback_per_player':1024}


def enter_phase(state,tick,phase):
    """Isolate a handler: postpone unrelated overdue timers and preserve references.

    This is a synthetic phase fixture, not a simulated match or a replacement for
    future integration tests of the S2 scheduler and complete world.
    """
    state=deepcopy(state)
    for raw in state['execution']['pending_tasks']:
        if (raw['execute_at'],raw['phase']) >= (tick,phase): continue
        previous=raw['execute_at']; raw['execute_at']=tick+10000
        kind=raw['kind']; payload=raw['payload']
        if kind=='natural_regeneration':
            player=state['players'][payload['player_id']]
            if player['life']['kind']=='alive':
                regen=player['life']['regeneration']
                if regen['schedule_id']==payload['schedule_id'] and regen['next_trigger_at']==previous:
                    regen['next_trigger_at']=raw['execute_at']
        elif kind=='expire_l2_effect':
            player=state['players'][payload['player_id']]
            if player['life']['kind']=='alive':
                for effect in player['life']['effects']:
                    if effect['effect_id']==payload['effect_id'] and effect['expires_at']==previous:
                        effect['expires_at']=raw['execute_at']
        elif kind=='generator_spawn':
            gen=state['generators'][payload['generator_id']]
            if gen['schedule_id']==payload['schedule_id'] and gen['next_spawn_at']==previous:
                gen['next_spawn_at']=raw['execute_at']
        elif kind=='respawn':
            player=state['players'][payload['player_id']]
            if player['life']['kind']=='respawning' and player['life']['respawn_at']==previous:
                player['life']['respawn_at']=raw['execute_at']; payload['respawn_at']=raw['execute_at']
        state['execution']['seen_messages'][raw['id']]=_json(raw)
    state['execution']['pending_tasks'].sort(key=lambda raw:ScheduledTask.from_dict(raw).key)
    state['tick']=max(0,tick-1); state['execution']['cursor']={'tick':tick,'phase':phase}
    return state


def commit(state,definitions,plan):
    return apply_plan(state,plan,budget=state['execution_limits'],
                      validate=lambda candidate:validate_l2_state(candidate,definitions))[0]


def task_for(state,kind,pid=None,*,effect_id=None):
    for raw in state['execution']['pending_tasks']:
        if raw['kind']!=kind or pid is not None and raw['payload'].get('player_id')!=pid: continue
        if effect_id is not None and raw['payload'].get('effect_id')!=effect_id: continue
        return ScheduledTask.from_dict(raw)
    raise AssertionError('Task not found')


def set_consumption(state,pid,item,start):
    life=state['players'][pid]['life']; action_id=_id(state['execution'])
    life['held_item']=item
    life['interaction']={'action_id':action_id,'kind':'consume','target':{'item':item},
                         'params':{'item':item},'started_at':start,'progress':0,'phase':'active'}


class L2LifePhaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,preset=None):
        return L2Boundary.create(self.defs,seed=5,limits=LIMITS,match_id='s3-life',preset=preset).state

    def test_regeneration_schedule_and_peers_at_same_phase(self):
        state=self.world({'players':{'red_1':{'health':13}}})
        state=enter_phase(state,80,55)
        task=task_for(state,'natural_regeneration','red_1')
        state=commit(state,self.defs,natural_regeneration(state,self.defs,task))
        self.assertEqual(state['players']['red_1']['life']['vitality']['health'],14)
        self.assertEqual(state['players']['red_1']['life']['regeneration']['next_trigger_at'],160)
        other=task_for(state,'natural_regeneration','red_2')
        state=commit(state,self.defs,natural_regeneration(state,self.defs,other))
        self.assertEqual(state['players']['red_2']['life']['vitality']['health'],20)
        self.assertEqual(state['players']['red_2']['life']['regeneration']['next_trigger_at'],160)
        # A peer still due at phase 55 cannot be silently carried to phase 60.
        state['execution']['cursor']['phase']=60
        with self.assertRaisesRegex(ValueError,'Regeneration schedule has expired'):
            validate_l2_state(state,self.defs)

    def test_damage_reset_then_heal_and_same_tick_reset(self):
        state=self.world({'players':{'red_1':{'health':18}}})
        state=enter_phase(state,100,60)
        plan=ChangeSet.from_state(state); player=deepcopy(state['players']['red_1'])
        reset_regeneration(plan,self.defs,player,100); plan.players['red_1']=player
        state=commit(state,self.defs,plan)
        self.assertEqual(state['players']['red_1']['life']['regeneration']['next_trigger_at'],180)
        state=enter_phase(state,180,55)
        task=next(ScheduledTask.from_dict(x) for x in state['execution']['pending_tasks']
                  if x['kind']=='natural_regeneration' and x['payload'].get('player_id')=='red_1'
                  and x['execute_at']==180)
        state=commit(state,self.defs,natural_regeneration(state,self.defs,task))
        self.assertEqual(state['players']['red_1']['life']['vitality']['health'],19)
        state['execution']['cursor']['phase']=60
        plan=ChangeSet.from_state(state); player=deepcopy(state['players']['red_1'])
        player['life']['vitality']['health']-=1
        reset_regeneration(plan,self.defs,player,180); plan.players['red_1']=player
        state=commit(state,self.defs,plan)
        self.assertEqual(state['players']['red_1']['life']['vitality']['health'],18)
        self.assertEqual(state['players']['red_1']['life']['regeneration']['next_trigger_at'],260)

    def test_apple_completion_and_replaced_expiry(self):
        state=self.world({'players':{'red_1':{'health':8,'inventory':{'wooden_sword':1,'shears':1,'golden_apple':2}}}})
        set_consumption(state,'red_1','golden_apple',1)
        state=enter_phase(state,32,45)
        self.assertIsNone(complete_consumption(state,self.defs,32,'red_1'))
        state=enter_phase(state,33,45)
        state=commit(state,self.defs,complete_consumption(state,self.defs,33,'red_1'))
        life=state['players']['red_1']['life']; self.assertEqual(life['vitality'],{'health':12,'absorption':4})
        first=next(e for e in life['effects'] if e['effect_type']=='absorption')
        set_consumption(state,'red_1','golden_apple',34)
        state=enter_phase(state,66,45)
        state=commit(state,self.defs,complete_consumption(state,self.defs,66,'red_1'))
        life=state['players']['red_1']['life']; second=next(e for e in life['effects'] if e['effect_type']=='absorption')
        self.assertNotEqual(first['effect_id'],second['effect_id'])
        self.assertEqual(life['vitality'],{'health':16,'absorption':4})
        self.assertNotIn('golden_apple',life['inventory'])
        state=enter_phase(state,first['expires_at'],0)
        task=task_for(state,'expire_l2_effect','red_1',effect_id=first['effect_id'])
        state=commit(state,self.defs,expire_effect(state,self.defs,task))
        self.assertEqual(state['players']['red_1']['life']['vitality']['absorption'],4)
        state=enter_phase(state,second['expires_at'],0)
        task=task_for(state,'expire_l2_effect','red_1',effect_id=second['effect_id'])
        state=commit(state,self.defs,expire_effect(state,self.defs,task))
        self.assertEqual(state['players']['red_1']['life']['vitality']['absorption'],0)

    def test_speed_only_affects_active_movement(self):
        state=self.world({'players':{'red_1':{'inventory':{'wooden_sword':1,'shears':1,'speed_potion':1}}}})
        set_consumption(state,'red_1','speed_potion',1)
        state=enter_phase(state,33,45)
        state=commit(state,self.defs,complete_consumption(state,self.defs,33,'red_1'))
        profile=self.defs.profile.data; physics=effective_physics(profile,state['players']['red_1'])
        self.assertAlmostEqual(physics['speed_blocks_per_tick'],0.24)
        self.assertEqual(physics['knockback_decay'],profile['physics']['knockback_decay'])
        self.assertEqual(profile['physics']['speed_blocks_per_tick'],0.2)
        terrain=Terrain.from_world(state,self.defs.map.data)
        origin=Vec2(0,49)
        normal=move_player(position=origin,direction=Vec2(1,0),knockback=Vec2(0,0),
                           terrain=terrain,physics=profile['physics'])
        sped=move_player(position=origin,direction=Vec2(1,0),knockback=Vec2(0,0),
                         terrain=terrain,physics=physics)
        self.assertAlmostEqual(normal.position.x,0.2)
        self.assertAlmostEqual(sped.position.x,0.24)
        normal_kb=move_player(position=origin,direction=Vec2(0,0),knockback=Vec2(0.3,0),
                              terrain=terrain,physics=profile['physics'])
        sped_kb=move_player(position=origin,direction=Vec2(0,0),knockback=Vec2(0.3,0),
                            terrain=terrain,physics=physics)
        self.assertEqual(normal_kb.position,sped_kb.position)
        self.assertEqual(normal_kb.knockback,sped_kb.knockback)


if __name__=='__main__': unittest.main()
