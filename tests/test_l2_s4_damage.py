"""S4 phase-60 class order and independent-entity attribution."""
import unittest
from copy import deepcopy

from bedwars_arena.core.l2_combat import resolve_melee_and_deaths
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_life import reset_regeneration
from bedwars_arena.core.l2_state import L2Boundary, validate_l2_state
from bedwars_arena.core.messages import Intent
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.core.world_state import _id
from test_l2_life import LIMITS, enter_phase


def commit(state,defs,plan):
    return apply_plan(state,plan,budget=state['execution_limits'],
                      validate=lambda candidate:validate_l2_state(candidate,defs))


def candidate(state,plan,entity,target,mechanism,amount=4,kx=0.2,kz=0):
    source=entity['source']; player=state['players'][target]
    payload={'source':{**source,'entity_id':entity['entity_id'],'entity_created_at':entity['created_at']},
             'target':{'player_id':target,'life_index':player['life_index']},'mechanism':mechanism,
             'amount':amount,'knockback_x':kx,'knockback_z':kz}
    plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='damage_candidate',created_at=1,
                                          target_phase=60,payload=payload))


class L2S4DamageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,extra=None):
        preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':0},
                           'blue_1':{'x':1,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0}},
                'entities':[{'kind':'arrow','player_id':'green_1','x':0,'z':8,'direction_x':1,'direction_z':0},
                            {'kind':'tnt','player_id':'yellow_1','x':2,'z':2}]}
        if extra: preset.update(extra)
        return L2Boundary.create(self.defs,seed=2,limits=LIMITS,match_id='s4-damage',preset=preset).state

    def test_damage_order_melee_then_arrow_then_tnt(self):
        state=self.world(); action_id=_id(state['execution'])
        state['players']['red_1']['life']['interaction']={'action_id':action_id,'kind':'attack','target':{},
            'params':{},'started_at':0,'progress':0,'phase':'active'}
        state=enter_phase(state,1,30); entities={e['kind']:e for e in state['entities'].values()}
        plan=ChangeSet.from_state(state)
        candidate(state,plan,entities['tnt'],'blue_1','tnt',6)
        candidate(state,plan,entities['arrow'],'blue_1','arrow',4)
        state,_=commit(state,self.defs,plan); state['execution']['cursor']['phase']=60
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        self.assertEqual([f.kind for f in facts],['melee_hit','arrow_blocked','tnt_blocked'])
        self.assertEqual(state['players']['blue_1']['life']['vitality']['health'],16)
        self.assertEqual(state['players']['blue_1']['life']['last_attacker']['player_id'],'red_1')

    def test_self_tnt_ignores_spawn_protection_but_keeps_enemy_attribution(self):
        preset={'players':{'red_1':{'x':0,'z':0},'blue_1':{'x':2,'z':0,'protection_ticks':0}},
                'entities':[{'kind':'tnt','player_id':'red_1','x':2,'z':2}]}
        state=self.world(preset); state['players']['red_1']['life']['last_attacker']={'player_id':'blue_1','attacked_at':0}
        state=enter_phase(state,1,45); entity=next(iter(state['entities'].values()))
        plan=ChangeSet.from_state(state); candidate(state,plan,entity,'red_1','tnt',6,kx=0.45)
        state,_=commit(state,self.defs,plan); state['execution']['cursor']['phase']=60
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        red=state['players']['red_1']
        self.assertEqual(red['life']['vitality']['health'],14)
        self.assertEqual(red['life']['last_attacker'],{'player_id':'blue_1','attacked_at':0})
        self.assertEqual(red['life']['regeneration']['next_trigger_at'],81)
        self.assertTrue(any(e['effect_type']=='spawn_protection' for e in red['life']['effects']))
        self.assertEqual(facts[0].kind,'tnt_hit')

    def test_dead_source_keeps_credit_but_cannot_receive_resources(self):
        preset={'players':{'blue_1':{'x':1,'z':0,'health':3,'protection_ticks':0,
                                   'inventory':{'wooden_sword':1,'shears':1,'diamond':3}}},
                'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':8,'direction_x':1,'direction_z':0}]}
        state=self.world(preset); state['teams']['red']['bed_state']={'status':'destroyed','destroyed_at':0}
        red=state['players']['red_1']; red['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
        state=enter_phase(state,1,30); entity=next(iter(state['entities'].values()))
        plan=ChangeSet.from_state(state); plan.entities[entity['entity_id']]=None
        candidate(state,plan,entity,'blue_1','arrow',4)
        state,_=commit(state,self.defs,plan); state['execution']['cursor']['phase']=60
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        self.assertEqual(state['players']['red_1']['stats']['kills'],1)
        death=next(f.to_dict()['payload'] for f in facts if f.kind=='player_died')
        self.assertEqual(death['killer_id'],'red_1')
        self.assertEqual(death['resources']['diamond']['destroyed'],3)
        self.assertFalse(any(e['kind']=='ground_item' for e in state['entities'].values()))

    def test_stale_target_life_is_not_hit(self):
        state=self.world(); state=enter_phase(state,1,30)
        arrow=next(e for e in state['entities'].values() if e['kind']=='arrow')
        plan=ChangeSet.from_state(state); candidate(state,plan,arrow,'blue_1','arrow',4)
        state,_=commit(state,self.defs,plan)
        state['execution']['cursor']['phase']=45
        plan=ChangeSet.from_state(state); player=deepcopy(state['players']['blue_1'])
        player['life_index']=2; player['life']['born_at']=1
        reset_regeneration(plan,self.defs,player,1); plan.players['blue_1']=player
        state,_=commit(state,self.defs,plan); state['execution']['cursor']['phase']=60
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        self.assertEqual(state['players']['blue_1']['life']['vitality']['health'],20)
        self.assertEqual(facts,())
        self.assertEqual(state['execution']['pending_intents'],[])

    def test_self_tnt_lethal_uses_recent_enemy_attribution(self):
        preset={'players':{'red_1':{'x':0,'z':0,'health':3,'protection_ticks':0,
                                   'inventory':{'wooden_sword':1,'shears':1,'iron':7}},
                           'blue_1':{'x':2,'z':0,'protection_ticks':0}},
                'entities':[{'kind':'tnt','player_id':'red_1','x':4,'z':0}]}
        state=self.world(preset); state['players']['red_1']['life']['last_attacker']={'player_id':'blue_1','attacked_at':0}
        state=enter_phase(state,1,45); entity=next(iter(state['entities'].values()))
        plan=ChangeSet.from_state(state); candidate(state,plan,entity,'red_1','tnt',6)
        state,_=commit(state,self.defs,plan); state['execution']['cursor']['phase']=60
        state,facts=commit(state,self.defs,resolve_melee_and_deaths(state,self.defs,1))
        death=next(f.to_dict()['payload'] for f in facts if f.kind=='player_died')
        self.assertEqual(death['killer_id'],'blue_1')
        self.assertEqual(state['players']['blue_1']['life']['inventory']['iron'],7)
        self.assertEqual(state['players']['red_1']['stats']['kills'],0)


if __name__=='__main__': unittest.main()
