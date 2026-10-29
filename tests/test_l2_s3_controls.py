"""Request-to-transaction tests for the implemented L2 S3 subset."""
import unittest

from bedwars_arena.core.l2_combat import resolve_melee_and_deaths
from bedwars_arena.core.l2_controls import process_controls
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_life import complete_consumption
from bedwars_arena.core.l2_state import L2Boundary, validate_l2_state
from bedwars_arena.core.messages import Intent
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.interfaces.l2_observations import L2ObservationFrame
from bedwars_arena.interfaces.l2_public_refs import PublicReferenceState
from test_l2_life import LIMITS, enter_phase


class L2S3ControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def start(self,requests):
        apple={'wooden_sword':1,'shears':1,'golden_apple':1}
        preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,'inventory':apple,
                                    'health':12,'protection_ticks':0},
                           'blue_1':{'x':2,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0},
                           'green_1':{'x':4,'z':0,'facing_x':-1,'facing_z':0}}}
        world=L2Boundary.create(self.defs,seed=13,limits=LIMITS,match_id='s3-controls',preset=preset)
        world.open_round('round0')
        packets=[{'protocol_version':1,'match_id':'s3-controls','player_id':pid,'decision_round_id':'round0',
                  'observed_tick':0,'life_index':1,'requests':requests.get(pid,[])}
                 for pid in world.state['players']]
        replies=world.receive_actions_batch(packets)
        self.assertFalse(any(reply['packet_errors'] for reply in replies)); world.seal_round()
        return enter_phase(world.state,1,20)

    @staticmethod
    def req(rid,kind,payload): return {'request_id':rid,'kind':kind,'payload':payload}

    def commit(self,state,plan):
        return apply_plan(state,plan,budget=state['execution_limits'],
                          validate=lambda candidate:validate_l2_state(candidate,self.defs))[0]

    def test_control_order_failed_feature_and_protection(self):
        state=self.start({'green_1':[self.req('turn','turn',{'x':-1,'z':0}),
                                     self.req('attack','attack',{})],
                          'red_1':[self.req('place','place_block',{'x':1,'z':0,'layer':'wall'})]})
        state=self.commit(state,process_controls(state,self.defs,1))
        green=state['players']['green_1']['life']
        self.assertFalse(any(e['effect_type']=='spawn_protection' for e in green['effects']))
        self.assertEqual(green['interaction']['kind'],'attack')
        self.assertEqual(state['execution']['request_records']['red_1']['place']['result']['reason'],'FEATURE_UNAVAILABLE')
        self.assertIsNone(state['players']['red_1']['life']['interaction'])

    def test_damage_interrupts_unfinished_apple_without_consuming(self):
        state=self.start({'red_1':[self.req('select','select_item',{'item':'golden_apple'}),
                                   self.req('eat','consume',{'item':'golden_apple'})],
                          'blue_1':[self.req('attack','attack',{})]})
        state=self.commit(state,process_controls(state,self.defs,1))
        state=enter_phase(state,10,60)
        state=self.commit(state,resolve_melee_and_deaths(state,self.defs,10))
        life=state['players']['red_1']['life']
        self.assertIsNone(life['interaction']); self.assertEqual(life['inventory']['golden_apple'],1)
        outcome=state['execution']['action_outcomes']['red_1'][0]
        self.assertEqual((outcome['request_id'],outcome['status'],outcome['reason']),('eat','interrupted','DAMAGED'))

    def test_completed_use_precedes_same_tick_damage_and_public_feedback(self):
        state=self.start({'red_1':[self.req('select','select_item',{'item':'golden_apple'}),
                                   self.req('eat','consume',{'item':'golden_apple'})],
                          'blue_1':[self.req('attack','attack',{})]})
        state=self.commit(state,process_controls(state,self.defs,1))
        state=enter_phase(state,33,45)
        state=self.commit(state,complete_consumption(state,self.defs,33,'red_1'))
        state['execution']['cursor']['phase']=60
        state=self.commit(state,resolve_melee_and_deaths(state,self.defs,33))
        life=state['players']['red_1']['life']
        self.assertEqual(life['vitality'],{'health':16,'absorption':0})
        self.assertNotIn('golden_apple',life['inventory'])
        self.assertEqual(life['regeneration']['next_trigger_at'],113)
        state['tick']=33; state['execution']['cursor']['phase']=90
        validate_l2_state(state,self.defs,boundary=True)
        frame=L2ObservationFrame(self.defs,state,PublicReferenceState(self.defs,state),'round1')
        feedback=frame.observe('red_1')['feedback']['action_outcomes']
        self.assertEqual(feedback,[{'request_id':'eat','at_tick':33,'status':'completed','reason':'COMPLETED'}])
        self.assertNotIn('action_id',feedback[0])
        world=L2Boundary(self.defs,state)
        self.assertEqual(L2Boundary.restore(world.snapshot(),self.defs).state,state)

    def test_void_candidate_prevents_completing_consumption(self):
        state=self.start({'red_1':[self.req('select','select_item',{'item':'golden_apple'}),
                                   self.req('eat','consume',{'item':'golden_apple'})]})
        state=self.commit(state,process_controls(state,self.defs,1))
        state=enter_phase(state,33,30)
        plan=ChangeSet.from_state(state)
        plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='void_death_candidate',
            created_at=33,target_phase=60,payload={'player_id':'red_1','life_index':1,
                                                  'position':{'x':10,'z':10}}))
        state=self.commit(state,plan)
        state['execution']['cursor']['phase']=45
        self.assertIsNone(complete_consumption(state,self.defs,33,'red_1'))
        self.assertEqual(state['players']['red_1']['life']['inventory']['golden_apple'],1)
        state['execution']['cursor']['phase']=60
        state=self.commit(state,resolve_melee_and_deaths(state,self.defs,33))
        self.assertEqual(state['players']['red_1']['life']['kind'],'respawning')


if __name__=='__main__': unittest.main()
