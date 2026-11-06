"""Explicit temporary limits for retained L2 execution histories."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_capacity import (HISTORY_FIELDS, enforce_history_limits, execution_history_usage,
                                            measure_l2_capacity)
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces import l2_actions
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.interfaces.receiver import receive
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS
from test_l2_runner import Policy


def extended_limits():
    return {**deepcopy(LIMITS),'schema_version':2,
            'history_limits':{name:{'count':100000,'utf8_bytes':100000000} for name in HISTORY_FIELDS}}


class L2HistoryLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def packet(self):
        return {'protocol_version':1,'match_id':'history-limits','player_id':'red_1',
                'decision_round_id':'r0','observed_tick':0,'life_index':1,
                'requests':[{'request_id':'猫','kind':'turn','payload':{'x':1,'z':0}}]}

    def world(self,limits):
        return L2MatchEngine.create(self.definitions,seed=103,limits=limits,match_id='history-limits')

    def test_versions_are_explicit_and_formal_limits_remain_closed(self):
        self.assertEqual(validate_limits(LIMITS),LIMITS)
        valid=extended_limits();self.assertEqual(validate_limits(valid),valid)
        bad=[]
        missing=deepcopy(valid);del missing['history_limits']['diagnostics'];bad.append(missing)
        extra=deepcopy(valid);extra['history_limits']['unknown']={'count':1,'utf8_bytes':1};bad.append(extra)
        boolean=deepcopy(valid);boolean['history_limits']['request_records']['count']=True;bad.append(boolean)
        negative=deepcopy(valid);negative['history_limits']['round_history']['utf8_bytes']=-1;bad.append(negative)
        formal=deepcopy(valid);formal['purpose']='formal';bad.append(formal)
        for candidate in bad:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError): validate_limits(candidate)

    def test_each_history_count_and_utf8_limit_is_independent(self):
        execution={'seen_messages':{'a':'猫'},'request_records':{'red':{'r':{'id':'猫'}}},
                   'round_history':{'r0':0},'action_outcomes':{'red':[{'id':'a'}]},
                   'packet_errors':{'red':[{'reason':'bad'}]},'cancelled':['task'],
                   'diagnostics':[{'note':'猫'}]}
        usage=execution_history_usage(execution)
        for name in HISTORY_FIELDS:
            value=execution['cancelled' if name=='cancelled_tasks' else name]
            expected=len(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),
                                    allow_nan=False).encode('utf-8'))
            self.assertEqual(usage[name],{'count':1,'utf8_bytes':expected})
        enforce_history_limits(execution,usage)
        count_first=deepcopy(usage);count_first['seen_messages']['count']=0
        with patch('bedwars_arena.core.l2_capacity._bytes',side_effect=AssertionError('encoded')):
            with self.assertRaisesRegex(ValueError,'seen_messages history count'):
                enforce_history_limits(execution,count_first)
        for name in HISTORY_FIELDS:
            for metric in ('count','utf8_bytes'):
                limited=deepcopy(usage);limited[name][metric]-=1
                with self.subTest(name=name,metric=metric),self.assertRaisesRegex(ValueError,name):
                    enforce_history_limits(execution,limited)

    def test_exact_request_history_byte_boundary_and_restore_validation(self):
        generous=extended_limits();probe=self.world(generous);probe.open_round('r0')
        candidate,_=receive(probe.state,self.definitions,self.packet(),action_spec=l2_actions,
                            max_bytes=generous['input_bytes_per_player_per_round'])
        size=execution_history_usage(candidate['execution'])['request_records']['utf8_bytes']
        limits=extended_limits();limits['history_limits']['request_records']['utf8_bytes']=size
        world=self.world(limits);world.open_round('r0')
        self.assertEqual(world.receive_actions(self.packet())['request_results'][0]['status'],'accepted')
        snapshot=world.snapshot();self.assertEqual(L2MatchEngine.restore(snapshot,self.definitions).state,world.state)
        tampered=deepcopy(snapshot);tampered['state']['execution_limits']['history_limits']['request_records']['utf8_bytes']=size-1
        with self.assertRaisesRegex(ValueError,'request_records history utf8_bytes'):
            L2MatchEngine.restore(tampered,self.definitions)
        limits['history_limits']['request_records']['utf8_bytes']=size-1
        limited=self.world(limits);limited.open_round('r0');before=limited.snapshot()
        with self.assertRaisesRegex(WorldFault,'request_records history utf8_bytes'):
            limited.receive_actions(self.packet())
        self.assertEqual(limited.snapshot(),before)

    def test_rejected_late_request_consumes_history_and_fault_replays(self):
        limits=extended_limits();limits['history_limits']['request_records']['count']=0
        world=self.world(limits);match=L2MatchBoundary(world,episode_limit_ticks=2)
        policies={pid:Policy() for pid in world.state['players']}
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000)
        before=match.snapshot()
        with self.assertRaisesRegex(WorldFault,'request_records history count'):
            runner.receive_recorded(self.packet())
        self.assertEqual(match.snapshot(),before)
        self.assertTrue(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_round_history_limit_failure_at_opening_is_replayed(self):
        limits=extended_limits();limits['history_limits']['round_history']['count']=1
        world=self.world(limits);match=L2MatchBoundary(world,episode_limit_ticks=2)
        policies={pid:Policy() for pid in world.state['players']}
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000);runner.decision_step();before=match.snapshot()
        with self.assertRaisesRegex(WorldFault,'round_history history count'): runner.decision_step()
        self.assertEqual(runner.failure['stage'],'round_open')
        self.assertEqual(match.snapshot(),before)
        report=verify_trace(runner.trace(),self.definitions)
        self.assertTrue(report['failure_reproduced']);self.assertEqual(report['checked_ticks'],1)

    def test_generated_message_overflow_stops_tick_and_replays(self):
        initial=self.world(extended_limits()).state
        limits=extended_limits()
        limits['history_limits']['seen_messages']['count']=len(initial['execution']['seen_messages'])
        world=self.world(limits);match=L2MatchBoundary(world,episode_limit_ticks=30)
        policies={pid:Policy() for pid in world.state['players']}
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000)
        with self.assertRaisesRegex(WorldFault,'seen_messages history count'):
            runner.run()
        trace=runner.trace()
        self.assertEqual(world.state['tick'],19)
        self.assertEqual(trace['summary']['failure']['stage'],'advance')
        self.assertFalse(trace['summary']['terminated']);self.assertFalse(trace['summary']['truncated'])
        report=verify_trace(trace,self.definitions)
        self.assertTrue(report['failure_reproduced']);self.assertEqual(report['checked_ticks'],19)

    def test_extended_limits_match_legacy_gameplay_and_capacity_report(self):
        runners=[]
        for limits in (LIMITS,extended_limits()):
            world=self.world(limits);match=L2MatchBoundary(world,episode_limit_ticks=2)
            policies={pid:Policy() for pid in world.state['players']}
            policies['red_1']=Policy(lambda obs,n:self.packet()['requests'] if n==1 else [])
            runner=L2MatchRunner(match,policies,soft_timeout_ms=10000);runner.run()
            self.assertTrue(verify_trace(runner.trace(),self.definitions)['truncated'])
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second)
        a,b=(runner.match.snapshot() for runner in runners)
        self.assertEqual(a['public_references'],b['public_references'])
        usage=execution_history_usage(b['world']['state']['execution'])
        report=measure_l2_capacity(b)
        for name in HISTORY_FIELDS:
            self.assertEqual(usage[name]['count'],report['execution_counts'][name])
            self.assertEqual(usage[name]['utf8_bytes'],report['execution_utf8_bytes'][name])

    def test_each_limit_is_rechecked_on_real_snapshot_restore(self):
        world=self.world(extended_limits());match=L2MatchBoundary(world,episode_limit_ticks=5)
        policies={pid:Policy() for pid in world.state['players']}
        def requests(obs,n):
            return ([{'invalid':'child'}, {'request_id':'move','kind':'move','payload':{'x':1,'z':0}}]
                    if n==1 else [{'request_id':'stop','kind':'cancel','payload':{'channel':'movement'}}])
        policies['red_1']=Policy(requests)
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000)
        runner.decision_step();runner.decision_step()
        state=world.state;player=deepcopy(state['players']['red_1'])
        effect=player['life']['effects'].pop()
        task=next(task for task in state['execution']['pending_tasks']
                  if task['kind']=='expire_l2_effect' and task['payload']['effect_id']==effect['effect_id'])
        plan=ChangeSet.from_state(state);plan.players['red_1']=player;plan.cancel_tasks.append(task['id'])
        plan.diagnostics.append({'kind':'test','note':'猫'});world.commit(plan)
        snapshot=world.snapshot();usage=execution_history_usage(snapshot['state']['execution'])
        self.assertTrue(all(value['count']>0 for value in usage.values()))
        exact=deepcopy(snapshot);exact['state']['execution_limits']['history_limits']=deepcopy(usage)
        L2MatchEngine.restore(exact,self.definitions)
        for name in HISTORY_FIELDS:
            for metric in ('count','utf8_bytes'):
                tampered=deepcopy(exact)
                tampered['state']['execution_limits']['history_limits'][name][metric]-=1
                with self.subTest(name=name,metric=metric),self.assertRaisesRegex(ValueError,name):
                    L2MatchEngine.restore(tampered,self.definitions)


if __name__=='__main__': unittest.main()
