"""L2 boundary construction and atomic restoration; no gameplay ticks."""

from copy import deepcopy
import random
import unittest
from unittest.mock import patch

from bedwars_arena.core import l2_state
from bedwars_arena.core.definitions import _overlap
from bedwars_arena.core.geometry_work import geometry_work
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_items import create_ground
from bedwars_arena.core.messages import PHASES
from bedwars_arena.core.l2_state import (L2Boundary, _L2ValidationCache, _ground_supported,
                                        live_damage_target, reuse_l2_finalization,
                                        reuse_l2_round_open, reuse_l2_round_update, validate_l2_state)
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.actions import _validate_round_history


LIMITS = {'schema_version':1, 'purpose':'temporary_test', 'active_scheduled_tasks':512,
          'pending_intents':512, 'ground_entities':128, 'other_entities':128,
          'seen_messages_and_requests':50000, 'work_items_per_tick':2048,
          'input_bytes_per_player_per_round':4096, 'public_references_per_team':4096,
          'pending_feedback_per_player':1024}


class L2BoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.definitions = load_l2_definitions()

    def world(self,preset=None,limits=None):
        return L2Boundary.create(self.definitions,seed=101,match_id='s1-test',
                                 limits=LIMITS if limits is None else limits,preset=preset)

    def test_initial_timers_roster_and_snapshot(self):
        world = self.world(); state = world.state
        self.assertEqual((len(state['players']),len(state['teams']),len(state['terrain']),
                          len(state['generators']),len(state['containers'])), (12,4,2020,13,4))
        self.assertEqual(len(state['execution']['pending_tasks']),39)
        self.assertTrue(all(p['life']['regeneration']['next_trigger_at'] == 80 for p in state['players'].values()))
        self.assertEqual(len(world.initial_facts),12)
        snap = world.snapshot(); restored = L2Boundary.restore(snap,self.definitions)
        self.assertEqual(restored.state,state)
        snap['state']['players']['red_1']['life']['vitality']['health'] = 1
        self.assertEqual(world.state['players']['red_1']['life']['vitality']['health'],20)
        facts = world.initial_facts; facts[0]['payload'].clear()
        self.assertTrue(world.initial_facts[0]['payload'])

    def test_preset_types_and_entity_schedules_round_trip(self):
        world = self.world({'source':'test-preset','beds':{'blue':False},
                            'containers':{'red':{'iron':10,'wool':3}},
                            'players':{'red_1':{'health':12,'absorption':3,
                                'effects':[{'kind':'absorption','duration_ticks':500},
                                           {'kind':'invisibility','duration_ticks':50},
                                           {'kind':'speed','duration_ticks':600}]}},
                            'ground_items':[{'item_key':'iron','quantity':65,'x':0,'z':0}],
                            'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':10,
                                         'direction_x':1,'direction_z':0},
                                        {'kind':'tnt','player_id':'blue_1','x':1,'z':1}]})
        state = world.state
        self.assertEqual(state['teams']['blue']['bed_state']['status'],'destroyed')
        self.assertEqual(state['containers']['red']['inventory'],{'iron':10,'wool':3})
        self.assertEqual(sorted(entity['kind'] for entity in state['entities'].values()),
                         ['arrow','ground_item','ground_item','tnt'])
        self.assertEqual(len(world.initial_facts),16)
        speed=next(effect for effect in state['players']['red_1']['life']['effects']
                   if effect['effect_type']=='speed')
        self.assertEqual(speed['level'],1)
        self.assertEqual(L2Boundary.restore(world.snapshot(),self.definitions).state,state)
        tampered = world.snapshot()
        arrow = next(e for e in tampered['state']['entities'].values() if e['kind']=='arrow')
        arrow['source']['life_index'] = 2
        with self.assertRaisesRegex(ValueError,'future'):
            L2Boundary.restore(tampered,self.definitions)

    def test_transaction_updates_chest_atomically_and_rejects_invalid(self):
        world = self.world(); before = world.snapshot()
        plan = ChangeSet.from_state(world.state)
        plan.containers['red'] = {'team_id':'red','inventory':{'iron':64}}
        world.commit(plan)
        self.assertEqual(world.state['containers']['red']['inventory'],{'iron':64})
        after = world.snapshot()
        bad = ChangeSet.from_state(world.state)
        bad.containers['red'] = {'team_id':'red','inventory':{'diamond_sword':1}}
        with self.assertRaisesRegex(ValueError,'cannot be stored'):
            world.commit(bad)
        self.assertEqual(world.snapshot(),after)
        with self.assertRaisesRegex(ValueError,'Stale'):
            world.commit(plan)
        self.assertNotEqual(before,after)

    def test_malformed_preset_and_snapshot_rejected(self):
        with self.assertRaisesRegex(ValueError,'Explicit'):
            self.world(limits={})
        with self.assertRaisesRegex(ValueError,'temporary_test'):
            self.world(limits={**LIMITS,'purpose':'formal'})
        with self.assertRaisesRegex(ValueError,'Absorption'):
            self.world({'players':{'red_1':{'absorption':1}}})
        with self.assertRaisesRegex(ValueError,'body'):
            self.world({'players':{'red_1':{'x':60}}})
        with self.assertRaisesRegex(ValueError,'Invalid preset independent entity'):
            self.world({'entities':[{'kind':'unknown','player_id':'red_1'}]})
        with self.assertRaisesRegex(ValueError,'TNT position'):
            self.world({'entities':[{'kind':'tnt','player_id':'red_1','x':0,'z':0}]})
        world = self.world(); snap = world.snapshot()
        snap['runtime']['code_sha256'] = 'wrong'
        with self.assertRaisesRegex(ValueError,'runtime'):
            L2Boundary.restore(snap,self.definitions)
        snap = world.snapshot(); snap['state']['execution']['pending_tasks'].clear()
        with self.assertRaisesRegex(ValueError,'missing schedule'):
            L2Boundary.restore(snap,self.definitions)
        snap = world.snapshot(); snap['state']['execution']['rng_states'] = None
        with self.assertRaisesRegex(ValueError,'RNG streams'):
            L2Boundary.restore(snap,self.definitions)

    def test_low_capacity_fails_without_publishing(self):
        limits = deepcopy(LIMITS); limits['active_scheduled_tasks'] = 38
        with self.assertRaisesRegex(ValueError,'budget exceeded'):
            self.world(limits=limits)

    def test_local_ground_support_matches_rectangle_overlap(self):
        cells={(-2,-1),(-1,-1),(0,0),(3,4)}
        cases=[(-1,0,-1,0),(1,2,0,1),(-2,-1,0,1),(-0.1,0.1,-0.1,0.1),
               (-1.0,-0.5,-1.0,-0.5),(2.5,3.0,4.0,5.0),(3.0,3.1,4.0,4.1)]
        rng=random.Random(731)
        for _ in range(1000):
            x,z=rng.uniform(-5,5),rng.uniform(-5,5)
            cases.append((x,x+rng.uniform(0.01,2),z,z+rng.uniform(0.01,2)))
        for body in cases:
            expected=any(_overlap(body,(x,x+1,z,z+1)) for x,z in cells)
            self.assertEqual(_ground_supported(body,cells),expected,body)

    def test_cancelled_entity_expiry_is_not_a_matching_schedule(self):
        world=self.world({'ground_items':[{'item_key':'iron','quantity':1,'x':1,'z':1},
                                          {'item_key':'iron','quantity':1,'x':2,'z':1}]})
        state=world.state;entities=list(state['entities'])
        tasks=[task for task in state['execution']['pending_tasks']
               if task['kind']=='expire_ground_item' and task['payload']['entity_id'] in entities]
        self.assertEqual(len(tasks),2)
        validate_l2_state(state,self.definitions,boundary=True)
        state['execution']['cancelled'].append(tasks[0]['id'])
        with self.assertRaisesRegex(ValueError,'Entity missing matching schedule'):
            validate_l2_state(state,self.definitions,boundary=True)

    def test_scene_reuse_preserves_work_until_the_first_expiry(self):
        world = self.world({
            'players': {'red_1': {'effects': [{'kind': 'speed', 'duration_ticks': 1}]}},
            'ground_items': [{'item_key': 'iron', 'quantity': 1, 'x': 1, 'z': 1}],
        })
        state = world.state
        cache = _L2ValidationCache()
        with geometry_work(100_000,revision=3):
            validate_l2_state(state,self.definitions,boundary=True,_cache=cache)

        candidate = {**state,'execution':{**state['execution'],'cursor':{'tick':1,'phase':0}}}
        with geometry_work(100_000,revision=3) as cold:
            validate_l2_state(candidate,self.definitions)
        with patch.object(l2_state,'_validate_entities',side_effect=AssertionError('scene scanned again')):
            with geometry_work(100_000,revision=3) as warm:
                validate_l2_state(candidate,self.definitions,_cache=cache)
        self.assertEqual(warm.report(),cold.report())

        expired = {**candidate,'execution':{**candidate['execution'],'cursor':{'tick':1,'phase':10}}}
        with self.assertRaisesRegex(ValueError,'Expired effect remains active'):
            validate_l2_state(expired,self.definitions,_cache=cache)

        entity_id = next(iter(state['entities']))
        player = state['players']['red_1']
        life = {**player['life'],'regeneration':{**player['life']['regeneration'],'schedule_id':entity_id}}
        colliding = {**candidate,'players':{**state['players'],'red_1':{**player,'life':life}}}
        with self.assertRaisesRegex(ValueError,'Duplicate or unallocated instance ID'):
            validate_l2_state(colliding,self.definitions,_cache=cache)

    def test_round_history_reuses_unchanged_rows_and_preserves_fault_order(self):
        old = {f'round-{tick}':tick for tick in range(32)}
        history = {**old,'round-32':32}
        with geometry_work(33,revision=3) as meter:
            _validate_round_history(history,old)
        self.assertEqual(meter.counts['request_round_history_checks'],33)

        invalid = {**history,'round-4':-1}
        for limit, expected, visits in ((2,'geometry work budget exceeded',3), (33,'round tick',5)):
            with self.subTest(limit=limit):
                with geometry_work(limit,revision=3) as meter, self.assertRaisesRegex(ValueError,expected):
                    _validate_round_history(invalid,old)
                self.assertEqual(meter.counts['request_round_history_checks'],visits)

    def test_round_open_proof_requires_one_exact_append_and_no_work_scope(self):
        original = self.world().state
        execution = {**original['execution'],'round_history':{'prior-round':0}}
        state = {**original,'execution':execution}
        cache = _L2ValidationCache()
        validate_l2_state(state,self.definitions,boundary=True,_cache=cache)
        row = {'id':'new-round','observed_tick':state['tick'],'sealed':False,'submitted':[]}
        opened = {**execution,'revision':execution['revision']+1,'round':row,
                  'round_history':{**execution['round_history'],'new-round':state['tick']}}
        candidate = {**state,'execution':opened}
        altered = {**opened,'round_history':{**opened['round_history'],'prior-round':1}}
        self.assertFalse(reuse_l2_round_open({**state,'execution':altered},cache))
        with geometry_work(100_000,revision=3):
            self.assertFalse(reuse_l2_round_open(candidate,cache))
        self.assertTrue(reuse_l2_round_open(candidate,cache))
        validate_l2_state(candidate,self.definitions,boundary=True)

    def test_round_only_submission_keeps_the_validated_boundary(self):
        state = self.world().state
        history = {'r0':0}
        current = {'id':'r0','observed_tick':0,'sealed':False,'submitted':[]}
        execution = {**state['execution'],'round':current,'round_history':history}
        state = {**state,'execution':execution}
        cache = _L2ValidationCache()
        with geometry_work(100_000,revision=3):
            validate_l2_state(state,self.definitions,boundary=True,_cache=cache)

        submitted = {**current,'submitted':['red_1','blue_1']}
        candidate = {**state,'execution':{**execution,'round':submitted,'revision':execution['revision']+1}}
        with geometry_work(100_000,revision=3):
            self.assertFalse(reuse_l2_round_update(candidate,cache))
        invalid = {**candidate['execution'],'round':{**submitted,'submitted':['red_1','red_1']}}
        self.assertFalse(reuse_l2_round_update({**state,'execution':invalid},cache))
        self.assertTrue(reuse_l2_round_update(candidate,cache))
        self.assertIs(cache.json_state,candidate)
        validate_l2_state(candidate,self.definitions,boundary=True)

    def test_tick_finalization_replays_validation_work_and_rechecks_expiry(self):
        for expires in (False,True):
            with self.subTest(expires=expires):
                preset = {'players':{'red_1':{'effects':[{'kind':'speed','duration_ticks':1}]}}} if expires else None
                state = self.world(preset).state
                execution = {**state['execution'],'cursor':{'tick':1,'phase':0}}
                before = {**state,'execution':execution}
                final_execution = {**execution,'cursor':{'tick':1,'phase':90},
                                   'revision':execution['revision']+len(PHASES)-1}
                candidate = {**state,'tick':1,'execution':final_execution}
                cache = _L2ValidationCache()
                with geometry_work(100_000,revision=3) as meter:
                    validate_l2_state(before,self.definitions,_cache=cache)
                    initial_work = meter.counts.copy()
                    missed = {**candidate,'execution':{**final_execution,'revision':execution['revision']}}
                    self.assertFalse(reuse_l2_finalization(missed,cache))
                    self.assertEqual(reuse_l2_finalization(candidate,cache),not expires)
                    additional_work = meter.counts - initial_work
                if expires:
                    with self.assertRaisesRegex(ValueError,'Expired effect'):
                        validate_l2_state(candidate,self.definitions,boundary=True)
                else:
                    with geometry_work(100_000,revision=3) as complete:
                        validate_l2_state(candidate,self.definitions,boundary=True)
                    self.assertEqual(additional_work,complete.counts)

    def test_execution_reuse_after_motion_keeps_work_and_life_binding(self):
        from bedwars_arena.interfaces import actions
        state = self.world().state
        before = {**state,'execution':{**state['execution'],'cursor':{'tick':1,'phase':20}}}
        player = state['players']['red_1']
        moved = {**player['life'],'spatial':{**player['life']['spatial'],
                                            'x':player['life']['spatial']['x'] + 0.02}}
        players = {**state['players'],'red_1':{**player,'life':moved}}
        after = {**before,'players':players,
                 'execution':{**before['execution'],'cursor':{'tick':1,'phase':30}}}
        cache = _L2ValidationCache()
        with geometry_work(100_000,revision=3):
            validate_l2_state(before,self.definitions,_cache=cache)
        with geometry_work(100_000,revision=3) as cold:
            validate_l2_state(after,self.definitions)
        with patch.object(actions,'validate_execution_requests',wraps=actions.validate_execution_requests) as checked:
            with geometry_work(100_000,revision=3) as warm:
                validate_l2_state(after,self.definitions,_cache=cache)
            checked.assert_not_called()
        self.assertEqual(warm.report(),cold.report())

        changed_life = {**players['red_1'],'life_index':player['life_index']+1}
        candidate = {**after,'players':{**players,'red_1':changed_life}}
        with self.assertRaisesRegex(ValueError,'Regeneration missing schedule'):
            validate_l2_state(candidate,self.definitions,_cache=cache)

    def test_ground_entity_proof_preserves_work_and_rechecks_changed_support(self):
        world = self.world()
        bridge = '14,-1,14'
        plan = ChangeSet.from_state(world.state)
        plan.terrain[bridge] = {'instance_id': plan.allocate(), 'kind': 'wool'}
        world.commit(plan)
        state = world.state
        plan = ChangeSet.from_state(state)
        create_ground(plan,state,self.definitions,tick=0,item='iron',quantity=1,x=14.5,z=14.5,
                      delay=0,source={'kind':'preset','source_id':'test-support'})
        world.commit(plan)
        state = world.state

        cache = _L2ValidationCache()
        validate_l2_state(state,self.definitions,boundary=True,_cache=cache)
        updated = {**state,'players':state['players'].copy()}
        reports = []
        for prior in (None,cache):
            with geometry_work(100_000,revision=3) as meter:
                validate_l2_state(updated,self.definitions,boundary=True,_cache=prior)
            reports.append(meter.report())
        self.assertEqual(reports[0],reports[1])

        terrain = state['terrain'].copy()
        del terrain[bridge]
        with self.assertRaisesRegex(ValueError,'Ground entity is unsupported'):
            validate_l2_state({**updated,'terrain':terrain},self.definitions,boundary=True,_cache=cache)

    def test_sparse_entity_validation_preserves_work_and_rechecks_changed_rows(self):
        world = self.world({
            'ground_items': [{'item_key':'iron','quantity':1,'x':1,'z':1}] * 16,
            'entities': [{'kind':'arrow','player_id':'red_1','x':0,'z':10,
                          'direction_x':1,'direction_z':0},
                         {'kind':'tnt','player_id':'blue_1','x':1,'z':1}],
        })
        before = world.state
        plan = ChangeSet.from_state(before)
        create_ground(plan,before,self.definitions,tick=0,item='iron',quantity=2,x=2,z=1,
                      delay=0,source={'kind':'preset','source_id':'sparse-addition'})
        world.commit(plan)
        updated = world.state
        after = {**before,'execution':updated['execution'],'entities':updated['entities']}
        arrow_id = next(eid for eid,row in before['entities'].items() if row['kind']=='arrow')
        arrow = before['entities'][arrow_id]
        after['entities'].update(before['entities'])
        after['entities'][arrow_id] = {**arrow,'spatial':{**arrow['spatial'],'x':1}}
        new_id = next(eid for eid in after['entities'] if eid not in before['entities'])

        native_comparison = l2_state.owned_json_object_changes()
        def compare(current, prior):
            if native_comparison is not None:
                return native_comparison(current, prior)
            if not prior.keys() <= current.keys():
                return None
            return {key:row for key,row in current.items() if row is not prior.get(key)}

        def cache_for_boundary():
            cache = _L2ValidationCache()
            with geometry_work(100_000,revision=3):
                validate_l2_state(before,self.definitions,boundary=True,_cache=cache)
            return cache

        with patch.object(l2_state,'owned_json_object_changes',return_value=compare):
            cache = cache_for_boundary()
            entity_work_starts = []
            validate_entities = l2_state._validate_entities

            def mark_entity_work(*args, **kwargs):
                entity_work_starts.append(cold.total)
                return validate_entities(*args,**kwargs)

            with patch.object(l2_state,'_validate_entities',side_effect=mark_entity_work):
                with geometry_work(100_000,revision=3) as cold:
                    validate_l2_state(after,self.definitions,boundary=True)
            admitted = []
            reuse = l2_state._reuse_entity_rows

            def record_reuse(*args):
                proof = reuse(*args)
                admitted.append(proof is not None)
                return proof

            with patch.object(l2_state,'_reuse_entity_rows',side_effect=record_reuse):
                with geometry_work(100_000,revision=3) as warm:
                    validate_l2_state(after,self.definitions,boundary=True,_cache=cache)
            self.assertEqual(admitted,[True])
            self.assertEqual(warm.report(),cold.report())

            limit = entity_work_starts[0] + len(after['entities']) + 2
            reports = []
            for cache in (None,cache_for_boundary()):
                with geometry_work(limit,revision=3) as meter:
                    with self.assertRaisesRegex(ValueError,'geometry work budget exceeded'):
                        validate_l2_state(after,self.definitions,boundary=True,_cache=cache)
                reports.append(meter.report())
            self.assertEqual(*reports)

            bad_ground = {**after['entities'][new_id],'quantity':0}
            invalid = {**after,'entities':{**after['entities'],new_id:bad_ground}}
            reports = []
            for cache in (None,cache_for_boundary()):
                with geometry_work(100_000,revision=3) as meter:
                    with self.assertRaisesRegex(ValueError,'ground quantity'):
                        validate_l2_state(invalid,self.definitions,boundary=True,_cache=cache)
                reports.append(meter.report())
            self.assertEqual(*reports)

    def test_delayed_damage_keeps_original_source_and_target_life(self):
        world = self.world({'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':10,
                                         'direction_x':1,'direction_z':0}]})
        state = world.state
        arrow_id = next(iter(state['entities']))
        payload = {'source':{'player_id':'red_1','life_index':1,'team_id':'red','entity_id':arrow_id,'entity_created_at':0},
                   'target':{'player_id':'blue_1','life_index':1},'mechanism':'arrow',
                   'amount':4,'knockback_x':0.2,'knockback_z':0}
        self.assertEqual(live_damage_target(payload,state),'blue_1')
        del state['entities'][arrow_id]
        state['players']['red_1']['life'] = {'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
        self.assertEqual(live_damage_target(payload,state),'blue_1')
        state['players']['blue_1']['life_index'] = 2
        self.assertIsNone(live_damage_target(payload,state))


if __name__ == '__main__':
    unittest.main()
