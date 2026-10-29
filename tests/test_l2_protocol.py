"""L2 request syntax, grouping, sealed input and snapshot recovery."""

from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import L2Boundary
from bedwars_arena.interfaces.l2_actions import request_error
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary


LIMITS = {'schema_version':1,'purpose':'temporary_test','active_scheduled_tasks':512,
          'pending_intents':512,'ground_entities':128,'other_entities':128,
          'seen_messages_and_requests':50000,'work_items_per_tick':2048,
          'input_bytes_per_player_per_round':4096,'public_references_per_team':4096,
          'pending_feedback_per_player':1024}


class L2ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def match(self,limits=None):
        world=L2Boundary.create(self.definitions,seed=101,match_id='s1-protocol',limits=limits or LIMITS)
        return L2MatchBoundary(world,episode_limit_ticks=40)

    def packet(self,pid,requests):
        return {'protocol_version':1,'match_id':'s1-protocol','player_id':pid,'decision_round_id':'r0',
                'observed_tick':0,'life_index':1,'requests':requests}

    def request(self,kind,payload,request_id='one'):
        return {'request_id':request_id,'kind':kind,'payload':payload}

    def test_catalog_and_invalid_shapes(self):
        examples = [('turn',{'x':1,'z':0}),('select_item',{'item':None}),('move',{'x':1,'z':0}),
                    ('attack',{}),('break_block',{'reference':'red-r0000000000000001'}),
                    ('break_bed',{'team_id':'blue'}),('place_block',{'x':0,'z':1,'layer':'wall'}),
                    ('buy',{'product':'diamond_sword'}),('buy_upgrade',{'upgrade':'forge','target_level':1}),
                    ('buy_trap',{'trap_type':'reveal','max_cost':4}),
                    ('drop_resource',{'resource':'emerald','quantity':1}),
                    ('chest_transfer',{'team_id':'red','direction':'deposit','item':'wood','quantity':1}),
                    ('consume',{'item':'golden_apple'}),('shoot',{}),('place_tnt',{'x':1,'z':2}),
                    ('cancel',{'channel':'movement'})]
        for kind,payload in examples:
            with self.subTest(kind=kind): self.assertIsNone(request_error(self.request(kind,payload)))
        invalid = [('attack',{'player_id':'blue_1'}),('turn',{'x':0,'z':0}),
                   ('buy_upgrade',{'upgrade':'forge'}),('buy_upgrade',{'upgrade':'forge','target_level':0}),
                   ('buy_trap',{'trap_type':'reveal','max_cost':-1}),
                   ('move',{'x':float('nan'),'z':0}),
                   ('drop_resource',{'resource':'wool','quantity':1}),
                   ('chest_transfer',{'team_id':'red','direction':'deposit','item':'bow','quantity':1})]
        for kind,payload in invalid:
            with self.subTest(kind=kind): self.assertEqual(request_error(self.request(kind,payload)),'MALFORMED')

    def test_sealed_input_restored_without_repeat_or_execution(self):
        match=self.match(); match.open_round('r0'); observation=match.observe('red_1')
        req=self.request('move',{'x':0,'z':1})
        packet=self.packet('red_1',[req])
        first=match.receive_actions(packet)
        self.assertEqual(first['request_results'][0]['status'],'accepted')
        self.assertNotIn('action_id',first['request_results'][0])
        for pid in list(match.state['players'])[1:]: match.receive_actions(self.packet(pid,[]))
        match.seal_round(); snapshot=match.snapshot()
        restored=L2MatchBoundary.restore(snapshot,self.definitions)
        self.assertEqual(restored.state,match.state)
        self.assertEqual(restored.observe('red_1'),observation)
        self.assertEqual(restored.receive_actions(packet),first)
        self.assertEqual(restored.snapshot(),snapshot)
        state=restored.state
        self.assertEqual(state['tick'],0)
        self.assertIsNone(state['players']['red_1']['life']['movement'])
        self.assertEqual(len(state['execution']['pending_requests']),1)
        changed=deepcopy(packet); changed['requests'][0]['payload']['z']=-1
        result=restored.receive_actions(changed)
        self.assertEqual(result['request_results'][0]['reason'],'DUPLICATE_ID_CONFLICT')
        self.assertEqual(restored.snapshot(),snapshot)

    def test_conflicting_groups_and_missing_packet(self):
        match=self.match();match.open_round('r0')
        requests=[self.request('move',{'x':1,'z':0},'move'),
                  self.request('cancel',{'channel':'movement'},'cancel'),
                  self.request('buy',{'product':'wool'},'buy'),
                  self.request('buy_trap',{'trap_type':'reveal','max_cost':4},'trap'),
                  self.request('turn',{'x':1,'z':0},'turn')]
        results={r['request_id']:r for r in match.receive_actions(self.packet('red_1',requests))['request_results']}
        self.assertEqual(results['move']['reason'],'CHANNEL_CONFLICT')
        self.assertEqual(results['cancel']['reason'],'CHANNEL_CONFLICT')
        self.assertEqual(results['buy']['reason'],'GROUP_LIMIT')
        self.assertEqual(results['trap']['reason'],'GROUP_LIMIT')
        self.assertEqual(results['turn']['status'],'accepted')
        with self.assertRaisesRegex(ValueError,'missing'): match.seal_round()
        with self.assertRaisesRegex(ValueError,'unsealed'): match.snapshot()

    def test_capacity_failure_keeps_input_boundary(self):
        match=self.match();match.open_round('r0')
        before=match.state
        limits=deepcopy(LIMITS)
        limits['seen_messages_and_requests']=len(before['execution']['seen_messages'])+1
        world=L2Boundary(self.definitions,{**before,'execution_limits':limits})
        before=world.state
        requests=[self.request('turn',{'x':1,'z':0},'turn'),
                  self.request('move',{'x':1,'z':0},'move')]
        with self.assertRaisesRegex(ValueError,'budget exceeded'):
            world.receive_actions(self.packet('red_1',requests))
        self.assertEqual(world.state,before)


if __name__ == '__main__': unittest.main()
