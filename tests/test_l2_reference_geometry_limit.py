"""Count public-reference and terrain candidates without changing visibility."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core.geometry_work import GeometryWork, charge, geometry_work
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.interfaces.l2_public_refs import PublicReferenceState
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_input_aggregate_limit import aggregate_limits
from test_l2_runner import Policy


def revision_limits():
    return {**aggregate_limits(),'schema_version':18,'geometry_accounting_revision':2}


class L2ReferenceGeometryLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def runner(self,limits=None):
        player={'x':3.5,'z':0.5,'facing_x':1,'facing_z':0,'held_item':'shears',
                'inventory':{'wooden_sword':1,'shears':1}}
        world=L2MatchEngine.create(self.definitions,seed=271,limits=limits or revision_limits(),
                                   match_id='reference-work',preset={'players':{'red_1':player}})
        plan=ChangeSet.from_state(world.state);plan.terrain['5,0,0']={'instance_id':plan.allocate(),'kind':'wool'}
        world.commit(plan)
        match=L2MatchBoundary(world,episode_limit_ticks=3)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        def target(obs,_count):
            cell=next(value for value in obs['visible_cells'] if (value['x'],value['z'])==(5,0))
            return [{'request_id':'break','kind':'break_block','payload':{'reference':cell['wall']['reference']}}]
        policies['red_1']=Policy(target)
        return L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=1)

    def test_revision_is_explicit_and_old_schema_is_unchanged(self):
        limits=revision_limits();self.assertEqual(validate_limits(limits),limits)
        for invalid in (None,1,True,3):
            candidate=deepcopy(limits)
            if invalid is None:del candidate['geometry_accounting_revision']
            else:candidate['geometry_accounting_revision']=invalid
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):validate_limits(candidate)
        self.assertEqual(validate_limits(aggregate_limits()),aggregate_limits())

    def test_shared_and_independent_geometry_scopes(self):
        with geometry_work(3,revision=2,shareable=True) as outer:
            charge('binding')
            with geometry_work(3,revision=2,join_current=True) as inner:
                self.assertIs(inner,outer);charge('tick')
            with geometry_work(1,revision=2) as independent:
                self.assertIsNot(independent,outer);charge('separate')
            with self.assertRaisesRegex(ValueError,'Mismatched geometry accounting scope'):
                with geometry_work(4,revision=2,join_current=True):pass
            charge('tick')
        self.assertEqual(outer.counts,{'binding':1,'tick':2})
        self.assertEqual(independent.total,1)

    def test_reference_validation_and_lookup_are_counted_only_by_revision_two(self):
        runner=self.runner();runner.match.open_round('r0')
        state=runner.match.state;data=runner.match._references.data
        red=data['teams']['red']['instances'];self.assertTrue(red)
        instance,reference=next(iter(red.items()))
        number=sum(len(team['instances']) for team in data['teams'].values())
        for revision in (1,2):
            with geometry_work(100000,revision=revision) as meter:
                refs=PublicReferenceState(self.definitions,state,data)
                self.assertEqual(refs.resolve('red',reference,{instance}),instance)
                self.assertIsNone(refs.resolve('red',reference,set()))
                self.assertIsNone(refs.resolve('blue',reference,{instance}))
            if revision==1:self.assertNotIn('reference_validations',meter.counts)
            else:
                self.assertEqual(meter.counts['reference_validations'],number)
                self.assertEqual(meter.counts['reference_sequence_expected'],number)
                self.assertEqual(meter.counts['reference_sequence_values'],number)
                self.assertGreaterEqual(meter.counts['reference_lookup_candidates'],2)

    def test_target_scan_fault_keeps_boundary_and_replays(self):
        first={};add=GeometryWork.add
        def record(meter,kind,count=1):
            if kind=='reference_terrain_candidates' and 'before' not in first:first['before']=meter.total
            return add(meter,kind,count)
        runner=self.runner()
        with patch.object(GeometryWork,'add',record):runner.decision_step()
        counts=runner.world._last_geometry_work['counts']
        self.assertGreater(counts['reference_lookup_candidates'],0)
        self.assertGreater(counts['reference_terrain_candidates'],0)
        self.assertGreater(counts['reference_validations'],0)
        limits=revision_limits();limits['geometry_work_per_tick']=first['before']
        failing=self.runner(limits)
        with self.assertRaisesRegex(WorldFault,'geometry work budget exceeded'):failing.decision_step()
        self.assertEqual(failing.world._last_geometry_work['counts']['reference_terrain_candidates'],1)
        trace=failing.trace();self.assertEqual(trace['final_snapshot']['world']['state']['tick'],0)
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_binding_reference_work_shares_the_tick_budget(self):
        first={};add=GeometryWork.add
        def record(meter,kind,count=1):
            if meter.shareable and kind=='reference_validations' and 'before' not in first:
                first['before']=meter.total
            return add(meter,kind,count)
        runner=self.runner()
        with patch.object(GeometryWork,'add',record):runner.decision_step()
        limits=revision_limits();limits['geometry_work_per_tick']=first['before']
        failing=self.runner(limits)
        with self.assertRaisesRegex(WorldFault,'geometry work budget exceeded'):failing.decision_step()
        self.assertEqual(failing.world._last_geometry_work['counts']['reference_validations'],1)
        trace=failing.trace();self.assertEqual(trace['final_snapshot']['world']['state']['tick'],0)
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_observation_reference_fault_is_atomic_and_replays(self):
        first={};add=GeometryWork.add
        def record(meter,kind,count=1):
            if not meter.shareable and kind=='reference_sequence_expected' and 'before' not in first:
                first['before']=meter.total
            return add(meter,kind,count)
        runner=self.runner()
        with patch.object(GeometryWork,'add',record):runner.decision_step()
        self.assertGreater(runner.match._last_observation_geometry['counts']['reference_sequence_expected'],0)
        limits=revision_limits();limits['observation_geometry_work_per_round']=first['before']
        failing=self.runner(limits)
        with self.assertRaisesRegex(WorldFault,'geometry work budget exceeded'):failing.decision_step()
        trace=failing.trace();self.assertEqual(trace['summary']['failure']['stage'],'round_open')
        self.assertEqual(trace['final_snapshot'],trace['initial_snapshot'])
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_new_accounting_preserves_match_and_replay(self):
        runners=[]
        for limits in (aggregate_limits(),revision_limits()):
            runner=self.runner(limits);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)
            runners.append(runner)
        old,new=(runner.match.state for runner in runners)
        new['execution_limits']=old['execution_limits']
        self.assertEqual(old,new);self.assertEqual(runners[0].rounds,runners[1].rounds)


if __name__=='__main__':unittest.main()
