"""Explicit temporary limits for one atomic L2 transaction."""
from copy import deepcopy
import json
import unittest

from bedwars_arena.core.l2_capacity import TRANSACTION_FIELDS, transaction_payload, transaction_usage
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_l2_state, validate_limits
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.interfaces.l2_public_refs import PublicReferenceState
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_active_limits import active_limits
from test_l2_life import enter_phase
from test_l2_runner import Policy


def transaction_limits():
    return {**active_limits(),'schema_version':4,
            'transaction_limits':{name:100000000 for name in TRANSACTION_FIELDS}}


class L2TransactionLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def world(self,limits=None):
        return L2MatchEngine.create(self.definitions,seed=131,limits=limits or transaction_limits(),
                                    match_id='transaction-limits')

    def policies(self):
        return {row['player_id']:Policy() for row in self.definitions.scenario.data['players']}

    def test_schema_requires_every_limit_and_retains_previous_checks(self):
        limits=transaction_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        for name,value in (('allocated_ids',True),('facts',-1)):
            candidate=deepcopy(limits);candidate['transaction_limits'][name]=value;cases.append(candidate)
        missing=deepcopy(limits);del missing['transaction_limits']['plan_utf8_bytes'];cases.append(missing)
        extra=deepcopy(limits);extra['transaction_limits']['unknown']=1;cases.append(extra)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for candidate in cases:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError):validate_limits(candidate)
        state=self.world().state
        state['execution_limits']['public_reference_bytes_per_team']=1
        with self.assertRaisesRegex(ValueError,'reference utf8_bytes'):
            PublicReferenceState(self.definitions,state)

    def test_exact_per_transaction_count_and_utf8_limits(self):
        state=enter_phase(self.world().state,1,20)
        plan=ChangeSet.from_state(state)
        plan.diagnostics.append({'message':'猫'})
        plan.emit(kind='test_event',tick=1,phase=20,payload={'message':'猫'})
        before=deepcopy(state); usage=transaction_usage(plan); payload=transaction_payload(plan)
        expected=lambda value:len(json.dumps(value,ensure_ascii=False,sort_keys=True,
                                              separators=(',',':'),allow_nan=False).encode('utf-8'))
        self.assertEqual(usage['allocated_ids'],2)
        self.assertEqual(usage['facts'],1)
        self.assertEqual(usage['facts_utf8_bytes'],expected(payload['facts']))
        self.assertEqual(usage['plan_utf8_bytes'],expected(payload))
        validate=lambda value:validate_l2_state(value,self.definitions)
        for shared in (False,True):
            budget={**state['execution_limits'],'transaction_limits':usage}
            candidate,facts=apply_plan(state,plan,budget=budget,validate=validate,_share_unmodified=shared)
            self.assertEqual(len(facts),1)
            self.assertEqual(candidate['execution']['log_cursor'],state['execution']['log_cursor']+1)
            self.assertEqual(state,before)
            for name in TRANSACTION_FIELDS:
                limited=deepcopy(usage);limited[name]-=1
                with self.subTest(shared=shared,name=name),self.assertRaisesRegex(ValueError,name):
                    apply_plan(state,plan,budget={**budget,'transaction_limits':limited},
                               validate=validate,_share_unmodified=shared)
                self.assertEqual(state,before)

    def test_capacity_fault_preserves_boundary_and_replays(self):
        limits=transaction_limits();limits['transaction_limits']['allocated_ids']=0
        world=self.world(limits);match=L2MatchBoundary(world,episode_limit_ticks=2)
        policies=self.policies()
        policies['red_1']=Policy(lambda _obs,_n:[{'request_id':'move','kind':'move','payload':{'x':1,'z':0}}])
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000)
        with self.assertRaisesRegex(WorldFault,'allocated_ids'):runner.decision_step()
        trace=runner.trace()
        self.assertEqual(trace['final_snapshot']['world']['state']['tick'],0)
        self.assertTrue(trace['final_snapshot']['world']['state']['execution']['round']['sealed'])
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_generous_limits_preserve_observations_and_events(self):
        runners=[]
        for limits in (active_limits(),transaction_limits()):
            world=self.world(limits);runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=2),
                                                        self.policies(),soft_timeout_ms=10000)
            runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],2)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second)
        self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual([frame['events'] for frame in runners[0].frames],
                         [frame['events'] for frame in runners[1].frames])


if __name__=='__main__':unittest.main()
