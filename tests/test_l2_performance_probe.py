"""The optional L2 work probe must measure completed ticks without changing them."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_capacity import TRANSACTION_FIELDS, transaction_usage
from bedwars_arena.core.terrain import Terrain
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.core.world import WorldEngine, WorldFault
from bedwars_arena.interfaces.l2_visibility import L2Visibility
from test_l2_life import LIMITS
from test_l2_geometry_limit import geometry_limits
from test_l2_observation_geometry_limit import observation_limits
from test_l2_transaction_limits import transaction_limits


spec=importlib.util.spec_from_file_location('l2_performance_probe',
    Path(__file__).resolve().parents[1]/'examples'/'l2-performance-probe.py')
probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)


class L2PerformanceProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def test_measured_opening_and_high_load_match_uninstrumented_runs(self):
        for scenario in ('opening','high-load'):
            with self.subTest(scenario=scenario): probe.self_check(self.definitions,scenario,LIMITS,True,True,True)

    def test_completed_tick_counter_matches_independent_profile(self):
        if sys.getprofile() is not None: self.skipTest('An external profiler is already active')
        runner,_=probe.make_runner(self.definitions,'opening',instrumented=True,episode_limit=3)
        meter=probe.WorkMeter();meter.attach(runner.world);observed=[]
        def profile(frame,event,arg):
            if event=='return' and frame.f_code is WorldEngine.step.__code__ and arg is not None:
                observed.append(frame.f_locals['work'])
        sys.setprofile(profile)
        try:runner.run()
        finally:sys.setprofile(None)
        self.assertEqual(len(observed),3);self.assertEqual(meter.observed_ticks,3)
        self.assertEqual(meter.last,observed[-1]);self.assertEqual(meter.peak,max(observed))

    def test_failed_tick_does_not_increment_completed_work(self):
        limits=deepcopy(LIMITS);limits['work_items_per_tick']=13
        runner,_=probe.make_runner(self.definitions,'opening',instrumented=True,episode_limit=3,limits=limits)
        meter=probe.WorkMeter();meter.attach(runner.world)
        with self.assertRaises(WorldFault):runner.decision_step()
        self.assertEqual(meter.report(),{'last':None,'peak':0,'observed_ticks':0})

    def test_capacity_sample_preserves_a_recorded_episode(self):
        plain,_=probe.make_runner(self.definitions,'opening',instrumented=False,episode_limit=3)
        measured,timings=probe.make_runner(self.definitions,'opening',instrumented=True,episode_limit=3)
        plain.run();measured.decision_step()
        report=probe.sample(measured,timings,0,None,measure_capacity=True)
        self.assertEqual(report['capacity']['tick'],1)
        self.assertGreater(report['capacity']['snapshot_utf8_bytes'],0)
        measured.run()
        self.assertEqual(plain.trace(),measured.trace())

    def test_geometry_measurement_and_cleanup_preserve_trace(self):
        original=(Terrain.obstacles,Terrain.supported,Terrain.line_of_sight,
                  L2Visibility.visible,probe.l2_visibility.scan_visible_rectangles)
        plain,_=probe.make_runner(self.definitions,'opening',instrumented=False,episode_limit=4)
        measured,_=probe.make_runner(self.definitions,'opening',instrumented=True,episode_limit=4)
        methods=(measured.match.open_round,measured.match.observe,measured.world.step)
        plain.run();meter=probe.GeometryMeter();meter.attach(measured.world,measured.match)
        try:
            for _ in range(3): measured.decision_step()
        finally: meter.close()
        self.assertEqual((Terrain.obstacles,Terrain.supported,Terrain.line_of_sight,
                          L2Visibility.visible,probe.l2_visibility.scan_visible_rectangles),original)
        self.assertEqual((measured.match.open_round,measured.match.observe,measured.world.step),methods)
        report=meter.report();self.assertEqual(report['completed_ticks'],3)
        self.assertGreater(report['peak']['observation']['visibility_queries'],0)
        self.assertGreater(report['peak']['observation']['line_of_sight_calls'],0)
        self.assertGreater(report['peak']['observation']['obstacle_candidates'],0)
        measured.decision_step()
        self.assertEqual(meter.report(),report)
        self.assertEqual(plain.trace(),measured.trace())

    def test_geometry_meter_does_not_count_faulted_tick(self):
        limits=deepcopy(LIMITS);limits['work_items_per_tick']=13
        runner,_=probe.make_runner(self.definitions,'opening',instrumented=True,episode_limit=3,limits=limits)
        meter=probe.GeometryMeter();meter.attach(runner.world,runner.match)
        try:
            with self.assertRaises(WorldFault):runner.decision_step()
        finally:meter.close()
        self.assertEqual(meter.report()['completed_ticks'],0)
        self.assertIsNone(meter.report()['last'])

    def test_transaction_peaks_match_independent_call_profile(self):
        if sys.getprofile() is not None: self.skipTest('An external profiler is already active')
        runner,_=probe.make_runner(self.definitions,'opening',instrumented=True,episode_limit=3)
        original=runner.world._commit;meter=probe.TransactionMeter();meter.attach(runner.world);observed=[]
        def profile(frame,event,arg):
            if event=='call' and frame.f_code is apply_plan.__code__:
                observed.append(transaction_usage(frame.f_locals['plan']))
        sys.setprofile(profile)
        try:runner.run()
        finally:sys.setprofile(None);meter.close()
        self.assertEqual(runner.world._commit,original)
        report=meter.report();self.assertGreater(len(observed),0)
        self.assertEqual(report['attempted'],len(observed))
        self.assertEqual(report['successful_batches'],len(observed))
        self.assertEqual((report['failed_batches'],report['unmeasured']),(0,0))
        self.assertEqual(report['peak_successful'],{name:max(row[name] for row in observed)
                                                     for name in TRANSACTION_FIELDS})

    def test_transaction_meter_records_rejected_batch_without_mutating_state(self):
        limits=transaction_limits();limits['transaction_limits']['allocated_ids']=0
        runner,_=probe.make_runner(self.definitions,'opening',instrumented=False,limits=limits)
        world=runner.world;before=world.snapshot();plan=ChangeSet.from_state(world.state);plan.allocate()
        meter=probe.TransactionMeter();meter.attach(world)
        try:
            with self.assertRaisesRegex(ValueError,'allocated_ids'):world._commit(plan)
        finally:meter.close()
        report=meter.report()
        self.assertEqual((report['attempted'],report['successful_batches'],report['failed_batches']),(1,0,1))
        self.assertEqual(report['peak_attempted']['allocated_ids'],1)
        self.assertEqual(world.snapshot(),before)

    def test_world_geometry_probe_matches_engine_counts_and_cleans_up(self):
        limits=geometry_limits()
        plain,_=probe.make_runner(self.definitions,'opening',instrumented=False,episode_limit=3,limits=limits)
        measured,_=probe.make_runner(self.definitions,'opening',instrumented=True,episode_limit=3,limits=limits)
        original=measured.world.step;meter=probe.WorldGeometryMeter();meter.attach(measured.world)
        seen=[]
        try:
            plain.run()
            while not measured.truncated:
                measured.decision_step();seen.append(deepcopy(measured.world._last_geometry_work))
        finally:meter.close()
        self.assertEqual(measured.world.step,original)
        report=meter.report();self.assertEqual(report['completed_ticks'],3)
        self.assertEqual(report['last'],seen[-1])
        self.assertEqual(report['peak_total'],max(row['total'] for row in seen))
        self.assertEqual(plain.trace(),measured.trace())
        probe.self_check(self.definitions,'opening',limits,True,True,True,True)

    def test_world_geometry_probe_excludes_failed_tick(self):
        limits=geometry_limits();limits['geometry_work_per_tick']=0
        runner,_=probe.make_runner(self.definitions,'opening',instrumented=True,limits=limits)
        meter=probe.WorldGeometryMeter();meter.attach(runner.world)
        try:
            with self.assertRaises(WorldFault):runner.decision_step()
        finally:meter.close()
        self.assertEqual(meter.report()['completed_ticks'],0)
        self.assertIsNone(meter.report()['last'])

    def test_observation_geometry_probe_matches_engine_and_cleans_up(self):
        limits=observation_limits()
        plain,_=probe.make_runner(self.definitions,'opening',instrumented=False,episode_limit=3,limits=limits)
        measured,_=probe.make_runner(self.definitions,'opening',instrumented=True,episode_limit=3,limits=limits)
        original=measured.match.open_round;meter=probe.ObservationGeometryMeter();meter.attach(measured.match)
        seen=[]
        try:
            plain.run()
            while not measured.truncated:
                measured.decision_step();seen.append(deepcopy(measured.match._last_observation_geometry))
        finally:meter.close()
        self.assertEqual(measured.match.open_round,original)
        report=meter.report();self.assertEqual(report['completed_rounds'],3)
        self.assertEqual(report['last'],seen[-1])
        self.assertEqual(report['peak_total'],max(row['total'] for row in seen))
        self.assertEqual(plain.trace(),measured.trace())
        probe.self_check(self.definitions,'opening',limits,True,True,True,True,True)

    def test_observation_geometry_probe_excludes_failed_round(self):
        limits=observation_limits();limits['observation_geometry_work_per_round']=0
        runner,_=probe.make_runner(self.definitions,'opening',instrumented=True,limits=limits)
        meter=probe.ObservationGeometryMeter();meter.attach(runner.match)
        try:
            with self.assertRaises(WorldFault):runner.decision_step()
        finally:meter.close()
        self.assertEqual(meter.report()['completed_rounds'],0)
        self.assertIsNone(meter.report()['last'])


if __name__=='__main__': unittest.main()
