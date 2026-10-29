"""Fixed-duration bed actions in the guarded S3 real-tick fixture."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_bed import check_bed_action, complete_bed_break
from bedwars_arena.core.l2_state import L2Boundary, validate_l2_state
from bedwars_arena.core.messages import Intent
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from l2_s3_fixture import step, submit
from test_l2_life import LIMITS, enter_phase


def request(rid,kind,payload): return {'request_id':rid,'kind':kind,'payload':payload}


class L2BedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def initial(self,*,fatigue=False,upgrade=0,two=False):
        player={'x':42.5,'z':-0.5,'facing_x':-1,'facing_z':0}
        if fatigue: player['effects']=[{'kind':'mining_fatigue','duration_ticks':100}]
        players={'red_1':player}
        if two: players['red_2']=deepcopy(player)
        world=L2Boundary.create(self.defs,seed=21,limits=LIMITS,match_id='s3-bed',preset={'players':players})
        if upgrade:
            plan=ChangeSet.from_state(world.state); team=world.state['teams']['red']
            team['upgrades']['maniac_miner']=upgrade; plan.teams['red']=team; world.commit(plan)
        return world.state

    def test_bed_fixed_40_ticks_despite_fatigue_or_upgrade(self):
        for fatigue,upgrade in ((False,0),(True,2)):
            with self.subTest(fatigue=fatigue,upgrade=upgrade):
                state=self.initial(fatigue=fatigue,upgrade=upgrade)
                state=submit(state,self.defs,'r0',{'red_1':[request('bed','break_bed',{'team_id':'blue'})]})
                state,_=step(state,self.defs)
                self.assertFalse(any(e['effect_type']=='spawn_protection' for e in state['players']['red_1']['life']['effects']))
                for _ in range(39): state,_=step(state,self.defs)
                self.assertEqual(state['tick'],40)
                self.assertEqual(state['teams']['blue']['bed_state']['status'],'present')
                state,facts=step(state,self.defs)
                self.assertEqual(state['teams']['blue']['bed_state'],{'status':'destroyed','destroyed_at':41})
                self.assertEqual(state['execution']['attributed_beds']['red'],1)
                self.assertEqual([f['kind'] for f in facts if f['kind']=='bed_destroyed'],['bed_destroyed'])
                self.assertEqual(state['execution']['action_outcomes']['red_1'][0]['status'],'completed')

    def test_competing_breakers_first_success_and_other_interrupted(self):
        state=self.initial(two=True)
        state=submit(state,self.defs,'r0',{
            'red_1':[request('one','break_bed',{'team_id':'blue'})],
            'red_2':[request('two','break_bed',{'team_id':'blue'})]})
        for _ in range(41): state,facts=step(state,self.defs)
        self.assertEqual([f['kind'] for f in facts if f['kind']=='bed_destroyed'],['bed_destroyed'])
        self.assertEqual(state['execution']['attributed_beds']['red'],1)
        self.assertEqual(state['execution']['action_outcomes']['red_1'][0]['status'],'completed')
        self.assertEqual(state['execution']['action_outcomes']['red_2'][0]['status'],'interrupted')

    def test_invalid_start_preserves_protection_and_facing_loss_interrupts(self):
        state=self.initial()
        state=submit(state,self.defs,'r0',{'red_1':[request('own','break_bed',{'team_id':'red'})]})
        state,_=step(state,self.defs)
        self.assertTrue(any(e['effect_type']=='spawn_protection' for e in state['players']['red_1']['life']['effects']))
        self.assertEqual(state['execution']['request_records']['red_1']['own']['result']['status'],'failed')
        state=submit(state,self.defs,'r1',{'red_1':[request('bed','break_bed',{'team_id':'blue'})]})
        state,_=step(state,self.defs)
        state=submit(state,self.defs,'r2',{'red_1':[request('turn','turn',{'x':1,'z':0})]})
        state,_=step(state,self.defs)
        self.assertIsNone(state['players']['red_1']['life']['interaction'])
        self.assertEqual(state['execution']['action_outcomes']['red_1'][0]['reason'],'TARGET_INVALIDATED')
        self.assertEqual(state['teams']['blue']['bed_state']['status'],'present')

    def test_void_candidate_interrupts_bed_before_death_settlement(self):
        state=self.initial()
        state=submit(state,self.defs,'r0',{'red_1':[request('bed','break_bed',{'team_id':'blue'})]})
        state,_=step(state,self.defs)
        state=enter_phase(state,2,30)
        plan=ChangeSet.from_state(state)
        plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='void_death_candidate',
            created_at=2,target_phase=60,payload={'player_id':'red_1','life_index':1,
                                                 'position':{'x':60,'z':0}}))
        validate=lambda candidate:validate_l2_state(candidate,self.defs)
        state,_=apply_plan(state,plan,budget=state['execution_limits'],validate=validate)
        state['execution']['cursor']['phase']=35
        state,_=apply_plan(state,check_bed_action(state,self.defs,2,'red_1'),
                           budget=state['execution_limits'],validate=validate)
        self.assertIsNone(state['players']['red_1']['life']['interaction'])
        state['execution']['cursor']['phase']=50
        self.assertIsNone(complete_bed_break(state,self.defs,2,'red_1'))


if __name__=='__main__': unittest.main()
