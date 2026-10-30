"""Pending feedback limits must not count retained history as undelivered."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from test_l2_life import LIMITS


class L2FeedbackCapacityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def match(self,limit):
        limits=deepcopy(LIMITS);limits['pending_feedback_per_player']=limit
        world=L2MatchEngine.create(self.definitions,seed=71,limits=limits,match_id='feedback-capacity')
        return L2MatchBoundary(world,episode_limit_ticks=20)

    def submit(self,match,index,kind):
        round_id=f'r{index}';match.open_round(round_id);observation=match.observe('red_1')
        state=match.state
        request={'request_id':f'action-{index}','kind':kind,
                 'payload':{'x':1,'z':0} if kind=='move' else {'channel':'movement'}}
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                  'decision_round_id':round_id,'observed_tick':state['tick'],
                  'life_index':player['life_index'],'requests':[request] if pid=='red_1' else []}
                 for pid,player in state['players'].items()]
        match.receive_actions_batch(packets);match.seal_round()
        return observation

    def test_already_delivered_outcomes_do_not_exhaust_pending_limit(self):
        match=self.match(2)
        for index in range(6):
            self.submit(match,index,'move' if index%2==0 else 'cancel')
            match.advance()
        restored=L2MatchBoundary.restore(match.snapshot(),self.definitions,world_type=L2MatchEngine)
        match.open_round('r6');restored.open_round('r6')
        feedback=match.observe('red_1')['feedback']
        self.assertEqual(restored.observe('red_1')['feedback'],feedback)
        self.assertEqual(len(match.state['execution']['action_outcomes']['red_1']),3)
        self.assertEqual(len(feedback['action_outcomes']),1)
        self.assertEqual(len(feedback['request_results']),1)

    def test_request_result_and_action_outcome_both_consume_pending_capacity(self):
        match=self.match(1)
        self.submit(match,0,'move');match.advance()
        self.submit(match,1,'cancel');before=match.snapshot()
        with self.assertRaisesRegex(WorldFault,'feedback budget'):
            match.advance()
        self.assertEqual(match.snapshot(),before)
        self.assertIsNone(match.state['result'])

    def test_result_and_anonymous_trap_alarm_share_capacity(self):
        limits=deepcopy(LIMITS);limits['pending_feedback_per_player']=1
        preset={'players':{'red_1':{'x':5,'z':46,'inventory':{'wooden_sword':1,'shears':1,'diamond':2}},
                           'blue_1':{'x':-8,'z':37,'protection_ticks':0}}}
        world=L2MatchEngine.create(self.definitions,seed=72,limits=limits,match_id='trap-capacity',preset=preset)
        match=L2MatchBoundary(world,episode_limit_ticks=4);match.open_round('r0');state=match.state
        request={'request_id':'trap','kind':'buy_trap','payload':{'trap_type':'reveal','max_cost':1}}
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':player['life_index'],
                  'requests':[request] if pid=='red_1' else []} for pid,player in state['players'].items()]
        match.receive_actions_batch(packets);match.seal_round();before=match.snapshot()
        with self.assertRaisesRegex(WorldFault,'feedback budget'):
            match.advance()
        self.assertEqual(match.snapshot(),before)

    def test_packet_error_and_later_result_share_capacity(self):
        match=self.match(1);match.open_round('r0');state=match.state
        requests=[{'invalid':'request'}, {'request_id':'turn','kind':'turn','payload':{'x':1,'z':0}}]
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':player['life_index'],
                  'requests':requests if pid=='red_1' else []} for pid,player in state['players'].items()]
        receipts=match.receive_actions_batch(packets)
        self.assertEqual(len(receipts[0]['packet_errors']),1)
        match.seal_round();before=match.snapshot()
        with self.assertRaisesRegex(WorldFault,'feedback budget'):
            match.advance()
        self.assertEqual(match.snapshot(),before)

    def test_events_accumulate_until_the_next_decision_boundary(self):
        match=self.match(2);world=match._world;match.open_round('r0');state=match.state
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':player['life_index'],'requests':[]}
                 for pid,player in state['players'].items()]
        match.receive_actions_batch(packets);match.seal_round()
        def hit():
            state=world.state;plan=ChangeSet.from_state(state)
            plan.emit(kind='melee_hit',tick=state['tick'],phase=90,
                      payload={'player_id':'red_1','target_player_id':'blue_1'})
            return plan
        match.advance();world.commit(hit())
        match.advance();world.commit(hit())
        match.advance();before=world.snapshot()
        with self.assertRaisesRegex(ValueError,'feedback budget'):
            world.commit(hit())
        self.assertEqual(world.snapshot(),before)
        match.open_round('r3')
        self.assertEqual(match.observe('red_1')['feedback']['hit_events'],
                         [{'kind':'hit','tick':1},{'kind':'hit','tick':2}])


if __name__=='__main__': unittest.main()
