"""Versioned accounting for scheduler, processor and feedback candidates."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core.geometry_work import (GeometryWork, charge, geometry_delta, geometry_snapshot,
                                             geometry_work, replay_geometry)
from bedwars_arena.core.l2_building import placement_error
from bedwars_arena.core.l2_combat import melee_target
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_generators import generator_attempt
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.l2_tnt import explode_tnt
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary, _feedback_context
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import enter_phase
from test_l2_reference_geometry_limit import revision_limits
from test_l2_runner import Policy


def processor_limits():
    return {**revision_limits(),'schema_version':19,'geometry_accounting_revision':3}


class L2ProcessorWorkLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def world(self,limits=None,preset=None):
        return L2MatchEngine.create(self.definitions,seed=283,limits=limits or processor_limits(),
                                    match_id='processor-work',preset=preset)

    def runner(self,limits=None):
        world=self.world(limits);match=L2MatchBoundary(world,episode_limit_ticks=3)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        policies['red_1']=Policy(lambda _obs,n:[{'request_id':f'turn-{n}','kind':'turn',
                                                  'payload':{'x':1,'z':0}}])
        return L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=1)

    def test_revision_is_explicit_and_previous_revision_is_unchanged(self):
        limits=processor_limits();self.assertEqual(validate_limits(limits),limits)
        for value in (None,2,True,4):
            candidate=deepcopy(limits)
            if value is None:del candidate['geometry_accounting_revision']
            else:candidate['geometry_accounting_revision']=value
            with self.subTest(value=value),self.assertRaises(ValueError):validate_limits(candidate)
        self.assertEqual(validate_limits(revision_limits()),revision_limits())

    def test_generator_building_combat_and_tnt_candidates_are_counted(self):
        preset={'players':{'red_1':{'x':4.5,'z':0.5,'facing_x':1,'facing_z':0,
                  'held_item':'wool','inventory':{'wooden_sword':1,'shears':1,'wool':1}},
                           'blue_1':{'x':6.5,'z':0.5}},
                'ground_items':[{'item_key':'iron','quantity':1,'x':0,'z':0},
                                {'item_key':'gold','quantity':1,'x':0,'z':0}],
                'entities':[{'kind':'tnt','player_id':'red_1','x':4,'z':0}]}
        state=self.world(preset=preset).state
        gen_state=enter_phase(state,20,25)
        gen_task=next(ScheduledTask.from_dict(raw) for raw in gen_state['execution']['pending_tasks']
                      if raw['kind']=='generator_spawn' and raw['execute_at']==20)
        first={};add=GeometryWork.add
        def record(meter,kind,count=1):
            if kind=='generator_entity_scans' and 'before' not in first:first['before']=meter.total
            return add(meter,kind,count)
        with patch.object(GeometryWork,'add',record), geometry_work(100000000,revision=3) as gen_meter:
            generator_attempt(gen_state,self.definitions,gen_task)
        self.assertEqual(gen_meter.counts['generator_entity_scans'],len(state['entities']))
        before=deepcopy(gen_state)
        with geometry_work(first['before'],revision=3),self.assertRaisesRegex(ValueError,'geometry work budget exceeded'):
            generator_attempt(gen_state,self.definitions,gen_task)
        self.assertEqual(gen_state,before)
        with geometry_work(100000000,revision=3) as build_meter:
            placement_error(state,self.definitions,'red_1',{'x':5,'z':0,'layer':'wall'})
            melee_target(state,self.definitions,'red_1')
        self.assertGreater(build_meter.counts['building_region_checks'],0)
        # A held wool block cannot attack, so use a valid sword for melee.
        combat=deepcopy(state);combat['players']['red_1']['life']['held_item']='wooden_sword'
        with geometry_work(100000000,revision=3) as combat_meter:
            melee_target(combat,self.definitions,'red_1')
        self.assertEqual(combat_meter.counts['melee_target_checks'],12)
        blast_state=enter_phase(state,80,45)
        blast_task=next(ScheduledTask.from_dict(raw) for raw in blast_state['execution']['pending_tasks']
                        if raw['kind']=='explode_tnt')
        with geometry_work(100000000,revision=3) as blast_meter:
            explode_tnt(blast_state,self.definitions,blast_task)
        self.assertGreater(blast_meter.counts['tnt_blast_layers'],0)
        self.assertEqual(blast_meter.counts['tnt_damage_player_checks'],12)
        self.assertEqual(blast_meter.counts['tnt_entity_scans'],len(state['entities']))

    def test_scheduler_limit_fault_keeps_boundary_and_replays(self):
        first={};add=GeometryWork.add
        def record(meter,kind,count=1):
            if meter.shareable and kind=='phase_task_scans' and 'before' not in first:
                first['before']=meter.total
            return add(meter,kind,count)
        runner=self.runner()
        with patch.object(GeometryWork,'add',record):runner.decision_step()
        self.assertGreater(runner.world._last_geometry_work['counts']['transaction_attempts'],0)
        limits=processor_limits();limits['geometry_work_per_tick']=first['before']
        failing=self.runner(limits)
        with self.assertRaisesRegex(WorldFault,'geometry work budget exceeded'):failing.decision_step()
        self.assertEqual(failing.world._last_geometry_work['counts']['phase_task_scans'],1)
        trace=failing.trace();self.assertEqual(trace['final_snapshot']['world']['state']['tick'],0)
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_quiet_tail_preserves_work_and_boundary_fault(self):
        from bedwars_arena.core.messages import PHASES

        tail = L2MatchEngine._finish_quiet_tail

        def run(limits, *, use_tail, instrument=False):
            world = self.world(limits)
            world._validate_boundary(world._state)
            used, phases = [], []
            if instrument:
                plan = world._phase_plan

                def track(tick, phase):
                    phases.append(phase)
                    return plan(tick, phase)

                world._phase_plan = track

            def finish(self, tick, work, budget):
                rollback = tail(self, tick, work, budget) if use_tail else None
                used.append(rollback is not None)
                return rollback

            fault = None
            with patch.object(L2MatchEngine, '_finish_quiet_tail', finish):
                try:
                    world.step(_return_state=False)
                except WorldFault as error:
                    fault = str(error)
            return (world._state, world.state, world.last_facts, world._last_geometry_work, fault), used, phases

        limits = processor_limits()
        complete, used, _ = run(limits, use_tail=True)
        self.assertEqual(used, [True])
        self.assertEqual(complete, run(limits, use_tail=False)[0])
        observed, used, phases = run(limits, use_tail=True, instrument=True)
        self.assertEqual((observed, used, tuple(phases)), (complete, [False], PHASES))

        limits['geometry_work_per_tick'] = complete[3]['total'] - 1
        failed, used, _ = run(limits, use_tail=True)
        self.assertEqual(used, [True])
        self.assertEqual(failed, run(limits, use_tail=False)[0])
        self.assertEqual(failed[0]['execution']['cursor'], {'tick': 1, 'phase': 80})
        self.assertEqual(failed[1]['tick'], 0)
        self.assertIn('geometry work budget exceeded', failed[4])

    def test_feedback_history_scans_use_the_new_scope(self):
        runner=self.runner();runner.decision_step();state=runner.match.state
        with geometry_work(100000000,revision=2) as old:_feedback_context(state,'next')
        with geometry_work(100000000,revision=3) as new:_feedback_context(state,'next')
        self.assertNotIn('feedback_message_scans',old.counts)
        self.assertEqual(new.counts['feedback_message_scans'],len(state['execution']['seen_messages']))
        self.assertEqual(new.counts['feedback_round_scans'],2*len(state['execution']['round_history']))

    def test_reconstruction_history_has_a_separate_enforced_budget(self):
        with geometry_work(1,revision=3,extra_limit=2) as meter:
            charge('geometry')
            charge('history',2,since=3)
            with self.assertRaisesRegex(ValueError,'reconstruction history work budget exceeded'):
                charge('history',since=3)
        report=meter.report()
        self.assertEqual((report['geometry_total'],report['history_total'],report['history_limit']),(1,3,2))

    def test_replayed_work_keeps_the_reconstruction_budget_separate(self):
        with geometry_work(3,revision=3,extra_limit=2) as meter:
            start=geometry_snapshot()
            charge('geometry')
            charge('history',since=3)
            work=geometry_delta(start)
            self.assertTrue(replay_geometry(work))
            self.assertFalse(replay_geometry(work))
        self.assertEqual((meter.budgeted_total,meter.extra_total),(2,2))
        self.assertEqual(dict(meter.counts),{'geometry':2,'history':2})

    def test_sealed_snapshot_restores_when_opening_exactly_used_its_budget(self):
        def make(limits):
            match=L2MatchBoundary(self.world(limits),episode_limit_ticks=3)
            match.open_round('r0');required=match._last_observation_geometry['total']
            observed={pid:match.observe(pid) for pid in match.state['players']}
            state=match.state
            packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                      'decision_round_id':'r0','observed_tick':0,'life_index':player['life_index'],
                      'requests':[{'request_id':'turn','kind':'turn','payload':{'x':1,'z':0}}]}
                     for pid,player in state['players'].items()]
            match.receive_actions_batch(packets);match.seal_round()
            return match,required,observed
        _,required,_=make(processor_limits())
        limits=processor_limits();limits['observation_geometry_work_per_round']=required
        match,actual,observed=make(limits);self.assertEqual(actual,required)
        for index in range(3):
            receipt=match.receive_actions({'protocol_version':1,'match_id':'processor-work','player_id':'red_1',
                'decision_round_id':'r0','observed_tick':0,'life_index':1,
                'requests':[{'request_id':f'late-{index}','kind':'turn','payload':{'x':1,'z':0}}]})
            self.assertEqual(receipt['request_results'][0]['reason'],'ROUND_CLOSED')
        restored=L2MatchBoundary.restore(match.snapshot(),self.definitions,world_type=L2MatchEngine)
        report=restored._last_observation_geometry
        self.assertEqual(report['scope'],'sealed_reconstruction')
        self.assertLessEqual(report['geometry_total'],required)
        self.assertGreater(report['history_total'],0)
        self.assertLessEqual(report['history_total'],report['history_limit'])
        self.assertEqual({pid:restored.observe(pid) for pid in restored.state['players']},observed)
        self.assertEqual(restored.snapshot(),match.snapshot())
        match.advance();restored.advance();self.assertEqual(restored.state,match.state)

    def test_reconstruction_bound_covers_full_shape_limited_packets(self):
        match=L2MatchBoundary(self.world(),episode_limit_ticks=2);match.open_round('r0')
        state=match.state;packets=[];maximum=state['execution_limits']['input_shape_limits']['requests_per_packet']
        for pid,player in state['players'].items():
            packets.append({'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                'decision_round_id':'r0','observed_tick':0,'life_index':player['life_index'],
                'requests':[{'request_id':f'turn-{index}','kind':'turn','payload':{'x':1,'z':0}}
                            for index in range(maximum)]})
        receipts=match.receive_actions_batch(packets);match.seal_round()
        self.assertTrue(all(len(receipt['request_results'])==maximum for receipt in receipts))
        restored=L2MatchBoundary.restore(match.snapshot(),self.definitions,world_type=L2MatchEngine)
        report=restored._last_observation_geometry
        self.assertGreater(report['history_total'],0)
        self.assertLessEqual(report['history_total'],report['history_limit'])
        self.assertEqual(restored.snapshot(),match.snapshot())

    def test_generous_new_budget_preserves_match_and_replay(self):
        runners=[]
        for limits in (revision_limits(),processor_limits()):
            runner=self.runner(limits);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)
            runners.append(runner)
        old,new=(runner.match.state for runner in runners);new['execution_limits']=old['execution_limits']
        self.assertEqual(old,new);self.assertEqual(runners[0].rounds,runners[1].rounds)


if __name__=='__main__':unittest.main()
