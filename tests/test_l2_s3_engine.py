"""Actual shared phase-loop integration for the restricted L2 S3 engine."""
from copy import deepcopy
import json
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_s3_engine import L2S3Engine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from test_l2_life import LIMITS


def send(world,round_id,requests):
    state=world.state; world.open_round(round_id)
    packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
              'decision_round_id':round_id,'observed_tick':state['tick'],'life_index':p['life_index'],
              'requests':requests.get(pid,[])} for pid,p in state['players'].items() if p['life']['kind']=='alive']
    world.receive_actions_batch(packets); world.seal_round()


def req(rid,kind,payload): return {'request_id':rid,'kind':kind,'payload':payload}


class L2S3EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def create(self,*,preset=None,limits=None):
        return L2S3Engine.create(self.defs,seed=41,limits=limits or LIMITS,match_id='s3-engine',preset=preset)

    def test_match_boundary_hides_state_and_recovers_between_rounds(self):
        preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':0},
                           'blue_1':{'x':2,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0}}}
        world=self.create(preset=preset); match=L2MatchBoundary(world,episode_limit_ticks=3)
        match.open_round('r0'); first=match.observe('red_1')
        packets=[]
        for pid,player in match.state['players'].items():
            requests=[req('move','move',{'x':1,'z':0}),req('attack','attack',{})] if pid=='red_1' else []
            packets.append({'protocol_version':1,'match_id':'s3-engine','player_id':pid,'decision_round_id':'r0',
                            'observed_tick':0,'life_index':player['life_index'],'requests':requests})
        match.receive_actions_batch(packets); match.seal_round()
        self.assertEqual(match.advance(),{'tick':1,'terminated':False,'truncated':False})
        self.assertEqual(match.state['players']['blue_1']['life']['vitality']['health'],16)
        self.assertAlmostEqual(match.state['players']['red_1']['life']['spatial']['x'],0.2)
        with self.assertRaisesRegex(ValueError,'Open a decision round'): match.observe('red_1')
        with self.assertRaisesRegex(ValueError,'authorized'): world.observe('red_1')
        snapshot=match.snapshot()
        restored=L2MatchBoundary.restore(snapshot,self.defs,world_type=L2S3Engine)
        self.assertEqual(restored.snapshot(),snapshot)
        with self.assertRaisesRegex(ValueError,'Open a decision round'): restored.observe('red_1')
        match.open_round('r1'); restored.open_round('r1')
        self.assertEqual(match.observe('red_1'),restored.observe('red_1'))
        self.assertNotEqual(first['observed_tick'],match.observe('red_1')['observed_tick'])

    def test_real_engine_regen_then_damage_and_recovery(self):
        preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':0},
                           'blue_1':{'x':1,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0,'health':14}}}
        world=self.create(preset=preset)
        for _ in range(99): world.step()
        send(world,'r99',{'red_1':[req('attack1','attack',{})]}); world.step()
        self.assertEqual(world.state['players']['blue_1']['life']['vitality']['health'],11)
        self.assertEqual(world.state['players']['blue_1']['life']['regeneration']['next_trigger_at'],180)
        send(world,'r100',{'red_1':[req('cancel','cancel',{'channel':'interaction'})]})
        for _ in range(79): world.step()
        send(world,'r179',{'red_1':[req('attack2','attack',{})]}); world.step()
        self.assertEqual(world.state['players']['blue_1']['life']['vitality']['health'],8)
        self.assertEqual(world.state['players']['blue_1']['life']['regeneration']['next_trigger_at'],260)
        self.assertEqual([f['kind'] for f in world.last_facts if f['kind'] in ('natural_heal','melee_hit')],
                         ['natural_heal','melee_hit'])
        restored=L2S3Engine.restore(world.snapshot(),self.defs)
        self.assertEqual(world.step(),restored.step())
        self.assertEqual(world.last_facts,restored.last_facts)

    def test_unavailable_input_fails_without_charge(self):
        world=self.create(preset={'players':{'red_1':{'x':5,'z':46,
                                   'inventory':{'wooden_sword':1,'shears':1,'iron':10}}}})
        send(world,'r0',{'red_1':[req('buy','buy',{'product':'wool'})]}); world.step()
        self.assertEqual(world.state['execution']['request_records']['red_1']['buy']['result']['reason'],
                         'FEATURE_UNAVAILABLE')
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['iron'],10)

    def test_hidden_enemy_hit_feedback_is_anonymous(self):
        preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':0},
                           'blue_1':{'x':2,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0,
                                     'effects':[{'kind':'invisibility','duration_ticks':100}]}}}
        match=L2MatchBoundary(self.create(preset=preset),episode_limit_ticks=3)
        match.open_round('r0')
        self.assertNotIn('blue_1',[p['player_id'] for p in match.observe('red_1')['visible_enemies']])
        state=match.state
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                  'decision_round_id':'r0','observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('attack','attack',{})] if pid=='red_1' else []}
                 for pid,p in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round(); match.advance()
        match.open_round('r1'); observation=match.observe('red_1')
        hits=observation['feedback']['hit_events']
        self.assertEqual(hits,[{'kind':'hit','tick':1}])
        self.assertNotIn('blue_1',json.dumps(hits))

    def test_fault_preserves_published_boundary_and_stops(self):
        limits=deepcopy(LIMITS); limits['work_items_per_tick']=1
        world=self.create(limits=limits); before=world.snapshot()
        with self.assertRaisesRegex(WorldFault,'budget exceeded'): world.step()
        self.assertEqual(world.snapshot(),before)
        self.assertIsNotNone(world.fault)
        with self.assertRaisesRegex(WorldFault,'Faulted'): world.step()
        self.assertEqual(L2S3Engine.restore(before,self.defs).snapshot(),before)

    def test_trusted_commit_updates_published_snapshot(self):
        world=self.create(); plan=ChangeSet.from_state(world.state)
        plan.containers['red']={'team_id':'red','inventory':{'iron':5}}
        world.commit(plan)
        self.assertEqual(world.state['containers']['red']['inventory'],{'iron':5})
        self.assertEqual(L2S3Engine.restore(world.snapshot(),self.defs).state,world.state)

    def test_independent_entity_and_episode_limit_fail_closed(self):
        world=self.create(preset={'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':10,
                                               'direction_x':1,'direction_z':0}]})
        before=world.snapshot()
        with self.assertRaisesRegex(WorldFault,'S4'): world.step()
        self.assertEqual(world.snapshot(),before)
        match=L2MatchBoundary(self.create(),episode_limit_ticks=1)
        self.assertEqual(match.advance(),{'tick':1,'terminated':False,'truncated':True})
        with self.assertRaisesRegex(ValueError,'limit'): match.advance()


if __name__=='__main__': unittest.main()
