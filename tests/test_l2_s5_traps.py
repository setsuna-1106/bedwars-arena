"""S5 ordered trap transactions in the real L2 phase loop."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_s4_engine import L2S4Engine
from bedwars_arena.core.l2_s5_engine import L2S5Engine
from bedwars_arena.core.l2_upgrades import mining_work_rate
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world import WorldFault
from test_l2_life import LIMITS
from test_l2_s3_engine import send, req


class L2S5TrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,preset=None):
        return L2S5Engine.create(self.defs,seed=71,limits=LIMITS,match_id='s5-traps',preset=preset)

    def shopper(self):
        player={'x':5,'z':46,'inventory':{'wooden_sword':1,'shears':1,'diamond':8}}
        return self.world({'players':{'red_1':player,'red_2':deepcopy(player)}})

    def buy(self,world,round_id,rid,kind,max_cost=4):
        send(world,round_id,{'red_1':[req(rid,'buy_trap',{'trap_type':kind,'max_cost':max_cost})]})
        world.step()

    def test_queue_prices_capacity_and_same_tick_max_cost(self):
        world=self.shopper()
        send(world,'r0',{'red_1':[req('one','buy_trap',{'trap_type':'mining_fatigue','max_cost':1})],
                         'red_2':[req('two','buy_trap',{'trap_type':'reveal','max_cost':1})]})
        world.step()
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['diamond'],7)
        self.assertEqual(world.state['players']['red_2']['life']['inventory']['diamond'],8)
        self.assertEqual(world.state['execution']['request_records']['red_2']['two']['result']['reason'],'PRICE_LIMIT')
        self.buy(world,'r1','three','reveal',2)
        self.buy(world,'r2','four','mining_fatigue',4)
        queue=world.state['teams']['red']['trap_queue']
        self.assertEqual([t['trap_type'] for t in queue],['miner_fatigue','reveal','miner_fatigue'])
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['diamond'],1)
        self.buy(world,'r3','full','reveal',4)
        self.assertEqual(world.state['execution']['request_records']['red_1']['full']['result']['reason'],'QUEUE_FULL')
        self.assertEqual(len(world.state['teams']['red']['trap_queue']),3)
        with self.assertRaisesRegex(WorldFault,'S5 traps'):
            L2S4Engine(self.defs,world.state).step()

    def test_fixed_order_bed_loss_and_shared_200_tick_cooldown(self):
        world=self.shopper()
        self.buy(world,'r0','one','mining_fatigue',1)
        self.buy(world,'r1','two','mining_fatigue',2)
        plan=ChangeSet.from_state(world.state); team=deepcopy(world.state['teams']['red'])
        team['bed_state']={'status':'destroyed','destroyed_at':world.state['tick']}; plan.teams['red']=team
        for pid,x in (('blue_1',0),('blue_2',1)):
            player=deepcopy(world.state['players'][pid])
            player['life']['spatial'].update(x=x,z=44,facing_x=0,facing_z=-1)
            plan.players[pid]=player
        world.commit(plan); world.step(); first_tick=world.state['tick']
        blue1=world.state['players']['blue_1']['life']; blue2=world.state['players']['blue_2']['life']
        self.assertTrue(any(e['effect_type']=='mining_fatigue' for e in blue1['effects']))
        self.assertFalse(any(e['effect_type']=='mining_fatigue' for e in blue2['effects']))
        player=world.state['players']['blue_1']; team=deepcopy(world.state['teams']['blue'])
        for level in range(3):
            team['upgrades']['maniac_miner']=level
            self.assertEqual(mining_work_rate(self.defs,player,team),
                             self.defs.profile.data['building']['fatigue_work_rates'][level])
        self.assertEqual(world.state['teams']['red']['trap_ready_at'],first_tick+200)
        self.assertEqual(len(world.state['teams']['red']['trap_queue']),1)
        trigger=next(f['payload'] for f in world.last_facts if f['kind']=='trap_triggered')
        self.assertEqual(trigger['triggered_by'],'blue_1')
        snapshot=world.snapshot(); restored=L2S5Engine.restore(snapshot,self.defs)
        for _ in range(199): world.step(); restored.step()
        self.assertEqual(world.state,restored.state)
        self.assertEqual(len(world.state['teams']['red']['trap_queue']),1)
        world.step(); restored.step()
        self.assertEqual(world.state,restored.state)
        self.assertEqual(len(world.state['teams']['red']['trap_queue']),0)
        effects=[e for e in world.state['players']['blue_1']['life']['effects'] if e['effect_type']=='mining_fatigue']
        self.assertEqual(len(effects),1)
        self.assertEqual(effects[0]['expires_at'],first_tick+400)
        self.assertEqual(world.state['teams']['red']['trap_ready_at'],first_tick+400)

    def test_failed_purchase_keeps_inventory_and_queue_unchanged(self):
        world=self.world({'players':{'red_1':{'x':5,'z':46,
                         'inventory':{'wooden_sword':1,'shears':1}}}})
        before=deepcopy(world.state['players']['red_1']['life']['inventory'])
        self.buy(world,'r0','missing','reveal',4)
        self.assertEqual(world.state['execution']['request_records']['red_1']['missing']['result']['reason'],
                         'INSUFFICIENT_RESOURCES')
        self.assertEqual(world.state['players']['red_1']['life']['inventory'],before)
        self.assertEqual(world.state['teams']['red']['trap_queue'],[])

    def test_half_open_region_and_eliminated_team_does_not_trigger(self):
        world=self.shopper(); self.buy(world,'r0','one','reveal',1)
        plan=ChangeSet.from_state(world.state)
        player=deepcopy(world.state['players']['blue_1'])
        player['life']['spatial'].update(x=9,z=44,facing_x=-1,facing_z=0)
        # x=9 is the exclusive boundary; add one adjacent bridge for support.
        plan.terrain['9,-1,44']={'instance_id':plan.allocate(),'kind':'wool'}
        plan.players['blue_1']=player; world.commit(plan); world.step()
        self.assertEqual(len(world.state['teams']['red']['trap_queue']),1)
        plan=ChangeSet.from_state(world.state)
        player=deepcopy(world.state['players']['blue_1'])
        player['life']['spatial']['x']=8.9; plan.players['blue_1']=player
        for pid in ('red_1','red_2','red_3'):
            eliminated=deepcopy(world.state['players'][pid])
            eliminated['life']={'kind':'eliminated','eliminated_at':world.state['tick'],'reason':'final_death'}
            plan.players[pid]=eliminated
        world.commit(plan); world.step()
        self.assertEqual(len(world.state['teams']['red']['trap_queue']),1)
        self.assertNotIn('trap_triggered',[f['kind'] for f in world.last_facts])


if __name__=='__main__': unittest.main()
