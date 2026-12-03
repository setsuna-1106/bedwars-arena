"""Private L2 transaction sharing preserves atomic, detached boundaries."""
from copy import deepcopy
from types import MethodType
import unittest

from bedwars_arena.core.geometry_work import geometry_work
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_generators import generator_attempt
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import _L2ValidationCache, validate_l2_state
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.core.world import WorldEngine
from test_l2_life import LIMITS, enter_phase
from test_l2_s3_engine import req, send


class L2TransactionSharingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.definitions = load_l2_definitions()

    def world(self):
        return L2MatchEngine.create(self.definitions, seed=127, limits=LIMITS, match_id='transaction-sharing')

    def test_generator_batch_matches_detached_candidate_and_preserves_input(self):
        initial = self.world().state
        first = next(raw for raw in initial['execution']['pending_tasks'] if raw['kind']=='generator_spawn')
        state = enter_phase(initial, first['execute_at'], 25)
        task = ScheduledTask.from_dict(next(raw for raw in state['execution']['pending_tasks']
                                            if raw['id']==first['id']))
        plan = generator_attempt(state, self.definitions, task)
        before = deepcopy(state)
        validate = lambda candidate: validate_l2_state(candidate, self.definitions)
        detached, detached_facts = apply_plan(state, plan, budget=LIMITS, validate=validate)
        shared, shared_facts = apply_plan(state, plan, budget=LIMITS, validate=validate,
                                          _share_unmodified=True)
        self.assertEqual(shared, detached)
        self.assertEqual(shared_facts, detached_facts)
        self.assertEqual(state, before)
        self.assertTrue(plan.add_tasks and plan.entities and plan.facts)
        # The public transaction API still returns a fully detached state.
        detached['players']['red_1']['life']['inventory'].clear()
        self.assertEqual(state, before)

    def test_failed_candidate_keeps_input_unchanged(self):
        state = self.world().state
        plan = ChangeSet.from_state(state)
        plan.containers['red'] = {'team_id':'red','inventory':{'iron':5}}
        before = deepcopy(state)
        def fail(_candidate):
            raise ValueError('forced validation failure')
        with self.assertRaisesRegex(ValueError, 'forced validation'):
            apply_plan(state, plan, budget=LIMITS, validate=fail, _share_unmodified=True)
        self.assertEqual(state, before)

    def test_cached_transaction_preserves_geometric_charges_on_failure(self):
        state = enter_phase(self.world().state, 1, 30)
        original_tasks = state['execution']['pending_tasks']
        cache = _L2ValidationCache()
        validate_l2_state(state, self.definitions, _cache=cache)
        plan = ChangeSet.from_state(state)
        plan.containers['red'] = {'team_id':'red','inventory':{'iron':5}}

        def run(limit, reuse):
            with geometry_work(limit, revision=3) as meter:
                try:
                    candidate, _ = apply_plan(state, plan, budget=LIMITS, validate=lambda _: None,
                                              _share_unmodified=True, _validation_cache=reuse)
                except ValueError as error:
                    self.assertEqual(str(error), 'L2 geometry work budget exceeded')
                    candidate = None
            return candidate, meter.report()

        reference, work = run(100000, None)
        limit = work['total']
        shared, actual = run(limit, cache)
        self.assertEqual((shared, actual), (reference, {**work, 'limit':limit}))
        self.assertIs(shared['execution']['pending_tasks'], original_tasks)
        for cutoff in (len(original_tasks)//2, limit-1):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(run(cutoff, cache), run(cutoff, None))

    def test_real_phase_loop_matches_detached_commits(self):
        fast, reference = self.world(), self.world()
        reference._commit = MethodType(WorldEngine._commit, reference)
        requests = {'red_1':[req('move','move',{'x':1,'z':0}), req('attack','attack',{})]}
        send(fast, 'round-0', requests)
        send(reference, 'round-0', requests)
        first_snapshot = fast.snapshot()
        for _ in range(21):
            self.assertEqual(fast.step(), reference.step())
            self.assertEqual(fast.last_facts, reference.last_facts)
        self.assertEqual(first_snapshot['state']['tick'], 0)
        self.assertEqual(L2MatchEngine.restore(first_snapshot, self.definitions).snapshot(), first_snapshot)


if __name__=='__main__':
    unittest.main()
