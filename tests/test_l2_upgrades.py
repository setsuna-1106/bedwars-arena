"""L2 upgrade purchases through the real sealed request ledger."""
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_generators import generator_attempt
from bedwars_arena.core.l2_items import create_ground
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.l2_state import L2Boundary, validate_l2_state
from bedwars_arena.core.l2_upgrades import buy_upgrade, generator_period, mining_work_rate
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from test_l2_life import LIMITS, enter_phase


class L2UpgradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def sealed(self,requests,*,inventory=None,position=None):
        inventory=inventory or {'wooden_sword':1,'shears':1,'diamond':8}
        position=position or {'x':5,'z':46}
        preset={'players':{pid:{**position,'inventory':inventory} for pid in ('red_1','red_2')}}
        world=L2Boundary.create(self.defs,seed=8,limits=LIMITS,match_id='s3-upgrade',preset=preset)
        world.open_round('round0')
        packets=[]
        for pid in world.state['players']:
            packets.append({'protocol_version':1,'match_id':'s3-upgrade','player_id':pid,
                'decision_round_id':'round0','observed_tick':0,'life_index':1,
                'requests':requests.get(pid,[])})
        replies=world.receive_actions_batch(packets)
        self.assertFalse(any(reply['packet_errors'] for reply in replies))
        world.seal_round()
        return enter_phase(world.state,1,40)

    def req(self,request_id,upgrade,target):
        return {'request_id':request_id,'kind':'buy_upgrade',
                'payload':{'upgrade':upgrade,'target_level':target}}

    def process(self,state,pid):
        request=next(x for x in state['execution']['pending_requests'] if x['player_id']==pid)
        return apply_plan(state,buy_upgrade(state,self.defs,1,request),budget=state['execution_limits'],
                          validate=lambda candidate:validate_l2_state(candidate,self.defs))

    def test_same_target_does_not_auto_buy_next_tier(self):
        state=self.sealed({'red_1':[self.req('r1','reinforced_armor',1)],
                           'red_2':[self.req('r2','reinforced_armor',1)]})
        state,facts=self.process(state,'red_1')
        state,other_facts=self.process(state,'red_2')
        self.assertEqual(state['teams']['red']['upgrades']['reinforced_armor'],1)
        self.assertEqual(state['players']['red_1']['life']['inventory']['diamond'],6)
        self.assertEqual(state['players']['red_2']['life']['inventory']['diamond'],8)
        self.assertEqual(state['execution']['request_records']['red_2']['r2']['result']['reason'],'TARGET_LEVEL_CHANGED')
        self.assertEqual(len(facts),1); self.assertEqual(other_facts,())

    def test_forge_replans_same_due_and_uses_new_period_after(self):
        state=self.sealed({'red_1':[self.req('r1','forge',1)]})
        old={key:state['generators'][key].copy() for key in ('north_iron','north_gold','east_iron')}
        state,_=self.process(state,'red_1')
        for gid in ('north_iron','north_gold'):
            new=state['generators'][gid]
            self.assertEqual(new['next_spawn_at'],old[gid]['next_spawn_at'])
            self.assertNotEqual(new['schedule_id'],old[gid]['schedule_id'])
            self.assertTrue(any(t['kind']=='generator_spawn' and t['execute_at']==new['next_spawn_at'] and
                t['payload']=={'generator_id':gid,'schedule_id':new['schedule_id']}
                for t in state['execution']['pending_tasks']))
        self.assertEqual(state['generators']['east_iron'],old['east_iron'])
        defs={g['generator_id']:g for g in self.defs.map.data['generators']}
        self.assertEqual(generator_period(self.defs,defs['north_iron'],state['teams']['red']),16)
        self.assertEqual(generator_period(self.defs,defs['north_gold'],state['teams']['red']),80)
        self.assertEqual(generator_period(self.defs,defs['east_iron'],state['teams']['blue']),20)
        state=enter_phase(state,20,25)
        due=[ScheduledTask.from_dict(raw) for raw in state['execution']['pending_tasks']
             if raw['kind']=='generator_spawn' and raw['payload']['generator_id']=='north_iron' and raw['execute_at']==20]
        self.assertEqual(len(due),2)
        for task in due:
            state,_=apply_plan(state,generator_attempt(state,self.defs,task),budget=state['execution_limits'],
                               validate=lambda candidate:validate_l2_state(candidate,self.defs))
        self.assertEqual(state['generators']['north_iron']['next_spawn_at'],36)
        generated=[e for e in state['entities'].values() if e['source']['source_id']=='north_iron']
        self.assertEqual(sum(e['quantity'] for e in generated),1)

    def test_insufficient_resources_or_stale_target_no_debit(self):
        for req,bag in ((self.req('r1','sharpened_swords',1),{'wooden_sword':1,'shears':1,'diamond':3}),
                        (self.req('r1','forge',2),{'wooden_sword':1,'shears':1,'diamond':8})):
            with self.subTest(req=req):
                state=self.sealed({'red_1':[req]},inventory=bag)
                state,facts=self.process(state,'red_1')
                self.assertEqual(state['players']['red_1']['life']['inventory'],bag)
                self.assertEqual(state['teams']['red']['upgrades'],{})
                self.assertEqual(facts,())

    def test_forge_full_generator_keeps_new_cadence_without_backlog(self):
        state=self.sealed({'red_1':[self.req('r1','forge',1)]})
        plan=ChangeSet.from_state(state)
        create_ground(plan,state,self.defs,tick=1,item='iron',quantity=64,x=0,z=51,delay=0,
                      source={'kind':'preset','source_id':'training'})
        state,_=apply_plan(state,plan,budget=state['execution_limits'],
                           validate=lambda candidate:validate_l2_state(candidate,self.defs))
        state,_=self.process(state,'red_1')
        state=enter_phase(state,20,25)
        due=[ScheduledTask.from_dict(raw) for raw in state['execution']['pending_tasks']
             if raw['kind']=='generator_spawn' and raw['payload']['generator_id']=='north_iron' and raw['execute_at']==20]
        for task in due:
            state,facts=apply_plan(state,generator_attempt(state,self.defs,task),budget=state['execution_limits'],
                                   validate=lambda candidate:validate_l2_state(candidate,self.defs))
            self.assertEqual(facts,())
        self.assertEqual(state['generators']['north_iron']['next_spawn_at'],36)
        self.assertEqual(sum(e['quantity'] for e in state['entities'].values() if e['item_key']=='iron'),64)

    def test_mining_rates_and_bed_duration_are_independent(self):
        state=self.sealed({}); player=state['players']['red_1']; team=state['teams']['red']
        for level,expected in enumerate((20,25,30)):
            team['upgrades']['maniac_miner']=level
            self.assertEqual(mining_work_rate(self.defs,player,team),expected)
        player['life']['effects'].append({'effect_type':'mining_fatigue'})
        for level,expected in enumerate((8,10,12)):
            team['upgrades']['maniac_miner']=level
            self.assertEqual(mining_work_rate(self.defs,player,team),expected)
            self.assertEqual(self.defs.profile.data['building']['bed_break_duration_ticks'],40)


if __name__=='__main__': unittest.main()
