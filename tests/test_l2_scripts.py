"""Observation-only L2 script behavior in the real twelve-seat phase loop."""
from copy import deepcopy
import math
import time
import unittest

from bedwars_arena.agents.l2_scripts import BedDefender, EconomyBuilder, ToolRaider, make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS
from test_l2_runner import Policy


class L2ScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def match(self,*,limit=5,preset=None):
        world=L2MatchEngine.create(self.defs,seed=53,limits=LIMITS,match_id='scripts',preset=preset)
        return L2MatchBoundary(world,episode_limit_ticks=limit)

    def idle(self): return {row['player_id']:Policy() for row in self.defs.scenario.data['players']}

    def red_bridge_match(self, *, preset, missing=None, limit=5):
        world=L2MatchEngine.create(self.defs,seed=53,limits=LIMITS,match_id='scripts-bridge',preset=preset)
        plan=ChangeSet.from_state(world.state)
        for index in range(27):
            if index != missing:
                plan.terrain[f'3,-1,{35-index}']={'instance_id':plan.allocate(),'kind':'wool'}
        world.commit(plan)
        return L2MatchBoundary(world,episode_limit_ticks=limit)

    def test_factory_creates_independent_rotatable_roles(self):
        policies=make_l2_script_policies(self.defs,roles_by_team={'red':('raider','builder','defender')})
        self.assertEqual(len(policies),12); self.assertEqual(len({id(p) for p in policies.values()}),12)
        self.assertIsInstance(policies['red_1'],ToolRaider); self.assertIsInstance(policies['red_2'],EconomyBuilder)
        self.assertIsInstance(policies['red_3'],BedDefender); self.assertEqual(policies['red_1'].builder_id,'red_2')
        with self.assertRaises(ValueError): make_l2_script_policies(self.defs,roles_by_team={'red':('builder','builder','raider')})

    def test_hidden_world_difference_does_not_change_script_decision(self):
        first=self.match(); second=self.match(); plan=ChangeSet.from_state(second.state)
        plan.terrain['5,0,0']={'instance_id':plan.allocate(),'kind':'wool'}; second._world.commit(plan)
        first.open_round('r0'); second.open_round('r0')
        left=first.observe('red_1'); right=second.observe('red_1')
        self.assertEqual(left,right)
        a=EconomyBuilder(builder_id='red_1'); b=EconomyBuilder(builder_id='red_1')
        self.assertEqual(a.act(left),b.act(right)); self.assertEqual(a.save_session(),b.save_session())

    def test_builder_reaches_generator_and_collects_iron(self):
        match=self.match(limit=25); policies=self.idle(); policies['red_1']=EconomyBuilder(builder_id='red_1')
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000); runner.run()
        player=match.state['players']['red_1']['life']; pos=player['spatial']
        self.assertLessEqual(math.hypot(pos['x'],pos['z']-51),0.9)
        self.assertGreaterEqual(player['inventory'].get('iron',0),1)
        self.assertFalse(any(round_['faults'] for round_ in runner.rounds))

    def test_builder_recovers_when_timed_out_action_is_discarded(self):
        class SlowOnceBuilder(EconomyBuilder):
            def act(self, observation):
                requests=super().act(observation)
                if observation['observed_tick']==0: time.sleep(0.15)
                return requests

        match=self.match(limit=4); policies=self.idle()
        policies['red_1']=SlowOnceBuilder(builder_id='red_1')
        start=match.state['players']['red_1']['life']['spatial']['z']
        runner=L2MatchRunner(match,policies,soft_timeout_ms=50); runner.run()
        self.assertEqual(runner.rounds[0]['faults']['red_1']['reason'],'soft_timeout')
        self.assertNotIn('red_1',runner.rounds[1]['faults'])
        self.assertGreater(match.state['players']['red_1']['life']['spatial']['z'],start)

    def test_builder_retries_discarded_buy_and_place_after_timeout(self):
        class SlowOnceBuilder(EconomyBuilder):
            def act(self, observation):
                requests=super().act(observation)
                if observation['observed_tick']==0: time.sleep(0.15)
                return requests

        cases=(('buy',{'x':5,'z':46,'inventory':{'wooden_sword':1,'shears':1,'iron':8}}),
               ('place',{'x':3.5,'z':36.5,'held_item':'wool',
                         'inventory':{'wooden_sword':1,'shears':1,'wool':32}}))
        for kind,player in cases:
            with self.subTest(kind=kind):
                match=self.match(limit=7,preset={'players':{'red_1':player}}); policies=self.idle()
                policies['red_1']=SlowOnceBuilder(builder_id='red_1')
                runner=L2MatchRunner(match,policies,soft_timeout_ms=50); runner.run()
                self.assertEqual(runner.rounds[0]['faults']['red_1']['reason'],'soft_timeout')
                self.assertNotIn('red_1',runner.rounds[1]['faults'])
                if kind=='buy':
                    self.assertEqual(match.state['players']['red_1']['life']['inventory']['wool'],32)
                else:
                    self.assertEqual(match.state['terrain']['3,-1,35']['kind'],'wool')

    def test_builder_buys_two_wool_batches_without_double_delivery(self):
        bag={'wooden_sword':1,'shears':1,'iron':8}
        match=self.match(limit=2,preset={'players':{'red_1':{'x':5,'z':46,'inventory':bag}}})
        policies=self.idle(); policies['red_1']=EconomyBuilder(builder_id='red_1')
        L2MatchRunner(match,policies,soft_timeout_ms=5000).run()
        bag=match.state['players']['red_1']['life']['inventory']
        self.assertEqual(bag['wool'],32); self.assertNotIn('iron',bag)

    def test_four_rotated_builders_place_the_first_bridge(self):
        starts={'red':(3.5,36.5),'blue':(36.5,-3.5),'green':(-3.5,-36.5),'yellow':(-36.5,3.5)}
        players={f'{team}_1':{'x':x,'z':z,'held_item':'wool',
                  'inventory':{'wooden_sword':1,'shears':1,'wool':32}} for team,(x,z) in starts.items()}
        match=self.match(limit=6,preset={'players':players}); policies=self.idle()
        for team in starts: policies[f'{team}_1']=EconomyBuilder(builder_id=f'{team}_1')
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000); runner.run(); state=match.state
        for team,key in (('red','3,-1,35'),('blue','35,-1,-4'),('green','-4,-1,-36'),('yellow','-36,-1,3')):
            with self.subTest(team=team):
                self.assertEqual(state['terrain'][key]['kind'],'wool')
                self.assertEqual(state['players'][f'{team}_1']['life']['inventory']['wool'],31)
        self.assertFalse(any(round_['faults'] for round_ in runner.rounds))

    def test_builder_walks_forward_and_extends_its_bridge(self):
        bag={'wooden_sword':1,'shears':1,'wool':32}
        preset={'players':{'red_1':{'x':3.5,'z':36.5,'held_item':'wool','inventory':bag}}}
        match=self.match(limit=20,preset=preset); policies=self.idle(); policies['red_1']=EconomyBuilder(builder_id='red_1')
        L2MatchRunner(match,policies,soft_timeout_ms=5000).run()
        self.assertEqual(match.state['terrain']['3,-1,35']['kind'],'wool')
        self.assertEqual(match.state['terrain']['3,-1,34']['kind'],'wool')
        self.assertGreaterEqual(policies['red_1'].bridge_index,1)
        self.assertEqual(match.state['players']['red_1']['life']['kind'],'alive')

    def test_builder_keeps_completed_bridge_progress_after_a_new_life(self):
        bag={'wooden_sword':1,'shears':1,'iron':8}
        preset={'players':{'red_1':{'x':5,'z':46,'inventory':bag}}}
        match=self.red_bridge_match(preset=preset,limit=3); policies=self.idle()
        builder=EconomyBuilder(builder_id='red_1'); builder.life_index=0; builder.bridge_index=27
        policies['red_1']=builder
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000); runner.run()
        self.assertEqual(builder.bridge_index,27)
        self.assertFalse(any(event['kind']=='item_purchased' and event['payload']['player_id']=='red_1'
                             for frame in runner.frames for event in frame['events']))
        self.assertEqual(match.state['players']['red_1']['life']['inventory'].get('wool',0),0)
        self.assertFalse(any(row['faults'] for row in runner.rounds))

    def test_real_death_and_respawn_keep_bridge_progress_and_replay(self):
        bag={'wooden_sword':1,'shears':1,'iron':8}
        preset={'players':{
            'red_1':{'x':5,'z':46,'health':4,'inventory':bag,'protection_ticks':0},
            'blue_1':{'x':5,'z':47,'facing_x':0,'facing_z':-1,'protection_ticks':0}}}
        match=self.red_bridge_match(preset=preset,limit=64); policies=self.idle()
        builder=EconomyBuilder(builder_id='red_1'); builder.life_index=1; builder.bridge_index=27
        policies['red_1']=builder
        policies['blue_1']=Policy(lambda obs,n:[{'request_id':'first-attack','kind':'attack','payload':{}}]
                                  if n==1 else [])
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000); runner.run()
        events=[event for frame in runner.frames for event in frame['events']]
        self.assertTrue(any(event['kind']=='player_died' and event['payload']['player_id']=='red_1'
                            for event in events))
        self.assertTrue(any(event['kind']=='player_respawned' and event['payload']['player_id']=='red_1'
                            for event in events))
        self.assertEqual(builder.life_index,2)
        self.assertEqual(builder.bridge_index,27)
        self.assertFalse(any(event['kind']=='item_purchased' and event['payload']['player_id']=='red_1'
                             for event in events))
        self.assertFalse(any(row['faults'] for row in runner.rounds))
        self.assertEqual(verify_trace(runner.trace(),self.defs)['checked_ticks'],64)

    def test_builder_repairs_a_missing_previously_completed_visible_cell(self):
        bag={'wooden_sword':1,'shears':1,'wool':32}
        cases=(('red',(3.5,36.5),lambda i:(3,35-i)),
               ('blue',(36.5,-3.5),lambda i:(35-i,-4)),
               ('green',(-3.5,-36.5),lambda i:(-4,-36+i)),
               ('yellow',(-36.5,3.5),lambda i:(-36+i,3)))
        for team,(x,z),cell in cases:
            with self.subTest(team=team):
                pid=f'{team}_1';preset={'players':{pid:{'x':x,'z':z,'held_item':'wool','inventory':bag}}}
                world=L2MatchEngine.create(self.defs,seed=53,limits=LIMITS,match_id='repair',preset=preset)
                plan=ChangeSet.from_state(world.state)
                for index in range(1,27):
                    bx,bz=cell(index);plan.terrain[f'{bx},-1,{bz}']={'instance_id':plan.allocate(),'kind':'wool'}
                world.commit(plan);match=L2MatchBoundary(world,episode_limit_ticks=6);policies=self.idle()
                builder=EconomyBuilder(builder_id=pid);builder.life_index=0;builder.bridge_index=27
                policies[pid]=builder
                runner=L2MatchRunner(match,policies,soft_timeout_ms=5000);runner.run()
                bx,bz=cell(0)
                self.assertEqual(match.state['terrain'][f'{bx},-1,{bz}']['kind'],'wool')
                self.assertLess(builder.bridge_index,27)
                self.assertTrue(any(event['kind']=='block_placed' and event['payload']['player_id']==pid
                                    for frame in runner.frames for event in frame['events']))
                self.assertFalse(any(row['faults'] for row in runner.rounds))

    def test_builder_does_not_infer_a_hidden_missing_bridge_cell(self):
        preset={'players':{'red_1':{'x':5,'z':46,'inventory':{'wooden_sword':1,'shears':1,'iron':8}}}}
        intact=self.red_bridge_match(preset=preset); missing=self.red_bridge_match(preset=preset,missing=26)
        intact.open_round('r0'); missing.open_round('r0')
        left=intact.observe('red_1'); right=missing.observe('red_1')
        self.assertEqual(left,right)
        a=EconomyBuilder(builder_id='red_1'); b=EconomyBuilder(builder_id='red_1')
        a.life_index=b.life_index=0; a.bridge_index=b.bridge_index=27
        self.assertEqual(a.act(left),b.act(right))
        self.assertEqual(a.save_session(),b.save_session())

    def test_builder_rewinds_to_a_visible_gap_near_the_bridge_end(self):
        bag={'wooden_sword':1,'shears':1,'wool':32}
        preset={'players':{'red_1':{'x':3.5,'z':8.5,'held_item':'wool','inventory':bag}}}
        match=self.red_bridge_match(preset=preset,missing=26,limit=6);policies=self.idle()
        plan=ChangeSet.from_state(match.state);player=deepcopy(match.state['players']['red_1'])
        player['life']['spatial']['z']=10.5;plan.players['red_1']=player;match._world.commit(plan)
        builder=EconomyBuilder(builder_id='red_1');builder.life_index=0;builder.bridge_index=27
        policies['red_1']=builder
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000);runner.run()
        self.assertEqual(match.state['terrain']['3,-1,9']['kind'],'wool')
        self.assertGreaterEqual(builder.bridge_index,26)
        self.assertFalse(any(row['faults'] for row in runner.rounds))

    def test_defender_attacks_visible_enemy_and_raider_buys_tool(self):
        preset={'players':{'red_2':{'x':0,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':0},
                           'blue_1':{'x':1,'z':0,'protection_ticks':0}}}
        match=self.match(limit=1,preset=preset); policies=self.idle(); policies['red_2']=BedDefender()
        L2MatchRunner(match,policies,soft_timeout_ms=5000).run()
        self.assertLess(match.state['players']['blue_1']['life']['vitality']['health'],20)
        bag={'wooden_sword':1,'shears':1,'iron':10}
        match=self.match(limit=1,preset={'players':{'red_1':{'x':5,'z':46,'inventory':bag}}})
        policies=self.idle(); policies['red_1']=ToolRaider()
        L2MatchRunner(match,policies,soft_timeout_ms=5000).run()
        self.assertEqual(match.state['players']['red_1']['progression']['pickaxe_tier'],1)
        self.assertEqual(match.state['players']['red_1']['life']['inventory']['pickaxe_1'],1)

    def test_raider_breaks_enemy_bed_after_actual_forty_ticks(self):
        bag={'wooden_sword':1,'shears':1,'pickaxe_1':1}
        preset={'players':{'red_1':{'x':38.5,'z':-0.5,'facing_x':1,'facing_z':0,'held_item':'shears',
                                    'inventory':bag,'pickaxe_tier':1,'protection_ticks':0}}}
        match=self.match(limit=41,preset=preset); policies=self.idle(); policies['red_1']=ToolRaider()
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000); runner.run()
        self.assertEqual(match.state['teams']['blue']['bed_state'],{'status':'destroyed','destroyed_at':41})
        self.assertEqual(match.state['execution']['attributed_beds']['red'],1)
        self.assertFalse(any(round_['faults'] for round_ in runner.rounds))

    def test_script_session_checkpoint_continues_identically(self):
        policies=make_l2_script_policies(self.defs)
        runner=L2MatchRunner(self.match(limit=4),policies,soft_timeout_ms=5000,snapshot_interval_ticks=1)
        runner.decision_step(); checkpoint=runner.checkpoint()
        resumed=L2MatchRunner.restore_checkpoint(checkpoint,self.defs,make_l2_script_policies(self.defs))
        runner.run(); resumed.run()
        self.assertEqual(runner.trace(),resumed.trace())


if __name__=='__main__': unittest.main()
