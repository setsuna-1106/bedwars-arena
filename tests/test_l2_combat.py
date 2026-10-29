"""L2 phase-60 integration with real plans and synthetic phase fixtures."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_combat import melee_target, resolve_melee_and_deaths
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_life import respawn
from bedwars_arena.core.l2_state import L2Boundary, validate_l2_state
from bedwars_arena.core.messages import Intent, ScheduledTask
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.core.world_state import _id
from test_l2_life import LIMITS, enter_phase, set_consumption, task_for


def commit(state,defs,plan):
    return apply_plan(state,plan,budget=state['execution_limits'],
                      validate=lambda candidate:validate_l2_state(candidate,defs))


def attack(state,pid):
    life=state['players'][pid]['life']
    life['interaction']={'action_id':_id(state['execution']),'kind':'attack','target':{},'params':{},
                         'started_at':0,'progress':0,'phase':'active'}


def location(x,z,fx,fz,**kwargs):
    return {'x':x,'z':z,'facing_x':fx,'facing_z':fz,'protection_ticks':0,**kwargs}


class L2CombatPhaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,red=None,blue=None,extra=None):
        players={'red_1':location(0,0,1,0,**(red or {})),
                 'blue_1':location(2,0,-1,0,**(blue or {}))}
        players.update(extra or {})
        return L2Boundary.create(self.defs,seed=7,limits=LIMITS,match_id='s3-combat',
                                 preset={'players':players}).state

    def test_nearest_hidden_enemy_no_candidate_and_protection(self):
        state=self.world(blue={'effects':[{'kind':'invisibility','duration_ticks':100}]},
                         extra={'green_1':location(1.5,0,-1,0)})
        self.assertEqual(melee_target(state,self.defs,'red_1'),'green_1')
        state['players']['red_1']['life']['spatial']['facing_x']=-1
        attack(state,'red_1'); state=enter_phase(state,1,60)
        self.assertIsNone(resolve_melee_and_deaths(state,self.defs,1))
        self.assertNotIn('attack',state['players']['red_1']['cooldowns'])
        # Apply a legitimate protected preset separately.
        preset={'players':{'red_1':location(0,0,1,0),
                           'blue_1':{'x':2,'z':0,'facing_x':-1,'facing_z':0}}}
        state=L2Boundary.create(self.defs,seed=7,limits=LIMITS,match_id='s3-protected',preset=preset).state
        attack(state,'red_1'); state=enter_phase(state,1,60)
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        self.assertEqual(state['players']['red_1']['cooldowns']['attack'],11)
        self.assertEqual(state['players']['blue_1']['life']['vitality']['health'],20)
        self.assertEqual(state['players']['blue_1']['life']['regeneration']['next_trigger_at'],80)
        self.assertEqual(facts[0].kind,'melee_blocked')

    def test_absorption_damage_interrupts_and_resets_without_health_loss(self):
        inv={'wooden_sword':1,'shears':1,'golden_apple':1}
        state=self.world(blue={'inventory':inv,'absorption':4,
            'effects':[{'kind':'absorption','duration_ticks':500},{'kind':'invisibility','duration_ticks':500}]})
        set_consumption(state,'blue_1','golden_apple',0); attack(state,'red_1')
        state=enter_phase(state,1,60)
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        target=state['players']['blue_1']; life=target['life']
        self.assertEqual(life['vitality'],{'health':20,'absorption':0})
        self.assertEqual(life['last_attacker'],{'player_id':'red_1','attacked_at':1})
        self.assertEqual(life['regeneration']['next_trigger_at'],81)
        self.assertEqual(target['cooldowns']['hurt'],7)
        self.assertIsNone(life['interaction'])
        self.assertEqual(life['inventory']['golden_apple'],1)
        self.assertFalse(any(e['effect_type']=='invisibility' for e in life['effects']))
        self.assertEqual(facts[0].to_dict()['payload']['absorption_damage'],4)

    def test_simultaneous_death_no_resource_cycle_and_respawn_rebuild(self):
        state=self.world(red={'health':4,'armor_tier':2,'axe_tier':2,
                              'inventory':{'wooden_sword':1,'shears':1,'axe_2':1,'iron':9}},
                         blue={'health':4,'inventory':{'wooden_sword':1,'shears':1,'diamond':3}})
        attack(state,'red_1'); attack(state,'blue_1')
        # Armor would make the red player survive; use an iron sword for blue.
        blue=state['players']['blue_1']['life']; blue['inventory'].pop('wooden_sword'); blue['inventory']['diamond_sword']=1
        blue['held_item']='diamond_sword'
        state=enter_phase(state,1,60)
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        for pid in ('red_1','blue_1'):
            self.assertEqual(state['players'][pid]['life']['kind'],'respawning')
            self.assertEqual(state['players'][pid]['stats']['kills'],1)
        deaths=[fact.to_dict()['payload'] for fact in facts if fact.kind=='player_died']
        by_id={value['player_id']:value for value in deaths}
        self.assertEqual(by_id['red_1']['resources']['iron']['destroyed'],9)
        self.assertEqual(by_id['blue_1']['resources']['diamond']['destroyed'],3)
        self.assertFalse(state['entities'])
        self.assertEqual(state['players']['red_1']['progression']['axe_tier'],1)
        state=enter_phase(state,2,50)
        plan=ChangeSet.from_state(state)
        team=deepcopy(state['teams']['red'])
        team['bed_state']={'status':'destroyed','destroyed_at':2}; plan.teams['red']=team
        state,_=commit(state,self.defs,plan)
        state=enter_phase(state,61,10)
        task=task_for(state,'respawn','red_1')
        state,_=commit(state,self.defs,respawn(state,self.defs,task))
        red=state['players']['red_1']; life=red['life']
        self.assertEqual(red['life_index'],2)
        self.assertEqual(red['progression']['armor_tier'],2)
        self.assertEqual(life['inventory'],{'wooden_sword':1,'shears':1,'axe_1':1})
        self.assertEqual(life['regeneration']['next_trigger_at'],141)
        self.assertEqual(life['vitality'],{'health':20,'absorption':0})

    def test_death_resource_priority_and_conservation(self):
        inv={'wooden_sword':1,'shears':1,'wool':64*21}
        state=self.world(red={'inventory':inv},blue={'health':1,
            'inventory':{'wooden_sword':1,'shears':1,'emerald':2,'diamond':3,'gold':4,'iron':5}})
        attack(state,'red_1'); state=enter_phase(state,1,60)
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        bag=state['players']['red_1']['life']['inventory']
        self.assertEqual(bag['emerald'],2)
        self.assertNotIn('diamond',bag)
        death=next(f.to_dict()['payload'] for f in facts if f.kind=='player_died')
        self.assertEqual(death['resources']['emerald']['received'],2)
        for key,amount in (('diamond',3),('gold',4),('iron',5)):
            self.assertEqual(death['resources'][key]['dropped'],amount)
        self.assertEqual(sum(e['quantity'] for e in state['entities'].values()),12)

    def test_sword_bonus_and_combined_armor_cap(self):
        for held,expected in (('iron_sword',17),('shears',19.5)):
            with self.subTest(held=held):
                state=self.world(red={'inventory':{'iron_sword':1,'shears':1},'held_item':held},
                                 blue={'armor_tier':2})
                state['teams']['red']['upgrades']['sharpened_swords']=1
                state['teams']['blue']['upgrades']['reinforced_armor']=2
                attack(state,'red_1'); state=enter_phase(state,1,60)
                state,_=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
                self.assertEqual(state['players']['blue_1']['life']['vitality']['health'],expected)

    def test_void_intent_uses_recent_attacker_and_unsafe_drop(self):
        state=self.world(blue={'inventory':{'wooden_sword':1,'shears':1,'gold':5}})
        state['players']['blue_1']['life']['last_attacker']={'player_id':'red_1','attacked_at':0}
        state=enter_phase(state,1,30)
        plan=ChangeSet.from_state(state)
        plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='void_death_candidate',created_at=1,
             target_phase=60,payload={'player_id':'blue_1','life_index':1,'position':{'x':10,'z':10}}))
        state,_=commit(state,self.defs,plan)
        state['execution']['cursor']['phase']=60
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        death=next(f.to_dict()['payload'] for f in facts if f.kind=='player_died')
        self.assertEqual(death['killer_id'],'red_1')
        self.assertEqual(state['players']['red_1']['life']['inventory']['gold'],5)
        self.assertEqual(state['execution']['pending_intents'],[])


if __name__=='__main__': unittest.main()
