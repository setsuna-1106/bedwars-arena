"""Shared event-window processing must preserve each player's filtered feedback."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from bedwars_arena.core.geometry_work import geometry_work
from bedwars_arena.core.l2_state import _inspect_ledger_message, _message_cache
from bedwars_arena.core.messages import FactEvent
from bedwars_arena.core.scheduler import _json
from bedwars_arena.interfaces.l2_observations import _feedback, _feedback_context


class L2SharedFeedbackTests(unittest.TestCase):
    def state(self):
        def result(rid,round_id,tick,reason='OK'):
            return {'result':{'request_id':rid,'decision_round_id':round_id,'status':'applied',
                              'reason':reason,'processed_tick':tick,'action_id':None}}
        def fact(kind,tick,payload):
            return json.dumps({'category':'fact','kind':kind,'happened_at':tick,'payload':payload})
        events=[fact('melee_hit',11,{'player_id':'red_1','target_player_id':'blue_1'}),
                fact('arrow_hit',11,{'player_id':'red_1','target_player_id':'red_1'}),
                fact('tnt_hit',11,{'player_id':'blue_1','target_player_id':'red_1'}),
                fact('melee_hit',10,{'player_id':'red_1','target_player_id':'blue_1'}),
                fact('trap_triggered',11,{'team_id':'red','trap_type':'reveal'}),
                fact('trap_triggered',11,{'team_id':'blue','trap_type':'mining_fatigue'}),
                json.dumps({'category':'task','kind':'other'})]
        return {'tick':11,'players':{'red_1':{'team_id':'red'},'red_2':{'team_id':'red'},
                                     'blue_1':{'team_id':'blue'}},
                'execution':{'round_history':{'r9':9,'r10':10,'r11':11},
                             'request_records':{'red_1':{'a':result('a','r10',11,'TARGET_GONE'),
                                                          'old':result('old','r9',10),
                                                          'current':result('current','r11',11)}},
                             'packet_errors':{'red_1':[{'reason':'OCCLUDED','decision_round_id':'r10'},
                                                       {'reason':'OK','decision_round_id':'r9'}]},
                             'action_outcomes':{'red_1':[{'request_id':'a','at_tick':11,'status':'interrupted',
                                                          'reason':'TARGET_HIDDEN'}]},
                             'seen_messages':{str(i):event for i,event in enumerate(events)},
                             },'execution_limits':{'pending_feedback_per_player':16}}

    def test_per_player_filter_order_and_detached_team_alarms(self):
        state=self.state();original=deepcopy(state);context=_feedback_context(state,'r11')
        red=_feedback(state,'red_1','r11',context=context)
        self.assertEqual(red['request_results'],[{'request_id':'a','decision_round_id':'r10',
                         'status':'applied','reason':'INVALID_TARGET','processed_tick':11}])
        self.assertEqual(red['packet_errors'],[{'reason':'INVALID_TARGET','decision_round_id':'r10'}])
        self.assertEqual(red['action_outcomes'],[{'request_id':'a','at_tick':11,'status':'interrupted',
                                                  'reason':'INVALID_TARGET'}])
        self.assertEqual(red['hit_events'],[{'kind':'hit','tick':11}])
        self.assertEqual(red['trap_alarms'],[{'team_id':'red','trap_type':'reveal','tick':11}])
        red['trap_alarms'][0]['team_id']='modified';red['hit_events'].clear()
        teammate=_feedback(state,'red_2','r11',context=context)
        blue=_feedback(state,'blue_1','r11',context=context)
        self.assertEqual(teammate['trap_alarms'],[{'team_id':'red','trap_type':'reveal','tick':11}])
        self.assertEqual(teammate['hit_events'],[])
        self.assertEqual(blue['trap_alarms'],[{'team_id':'blue','trap_type':'mining_fatigue','tick':11}])
        self.assertEqual(blue['hit_events'],[{'kind':'hit','tick':11}])
        self.assertEqual(state,original)

    def test_event_budget_is_checked_for_each_player(self):
        state=self.state();state['execution_limits']['pending_feedback_per_player']=1
        context=_feedback_context(state,'r11')
        with self.assertRaisesRegex(ValueError,'feedback budget'):
            _feedback(state,'red_1','r11',context=context)
        self.assertEqual(len(_feedback(state,'red_2','r11',context=context)['trap_alarms']),1)

    def test_cached_ledger_metadata_preserves_windows_and_work_accounting(self):
        state=self.state()
        def fact(fid,kind,tick,payload):
            return _json(FactEvent.create(fact_id=fid,commit_id='commit',kind=kind,
                                         happened_at=tick,phase=60,payload=payload).to_dict())
        events=[fact('old','melee_hit',10,{'player_id':'red_1','target_player_id':'blue_1'}),
                fact('new','trap_triggered',11,{'team_id':'red','trap_type':'reveal'}),
                fact('other','unrelated',11,{})]
        state['execution']['seen_messages']={str(index):event for index,event in enumerate(events)}
        original=deepcopy(state)
        with patch.dict(_message_cache,{},clear=True):
            with geometry_work(1000,revision=3) as cold_work:
                cold=_feedback_context(state,'r11')
            for event in events:_inspect_ledger_message(event)
            with geometry_work(1000,revision=3) as warm_work:
                warm=_feedback_context(state,'r11')
            self.assertEqual(warm,cold)
            self.assertEqual(warm_work.report(),cold_work.report())
            replacement=fact('newer','arrow_hit',11,{'player_id':'blue_1','target_player_id':'red_1'})
            state['execution']['seen_messages']['1']=replacement
            replaced=_feedback_context(state,'r11')
            self.assertEqual(replaced['hits'],{'blue_1':[11]})
            self.assertEqual(replaced['alarms'],{})
        original['execution']['seen_messages']['1']=replacement
        self.assertEqual(state,original)


if __name__=='__main__': unittest.main()
