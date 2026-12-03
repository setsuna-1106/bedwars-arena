"""Temporary live-state, public-reference and pending-feedback capacities."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from bedwars_arena.core.geometry_work import geometry_work
from bedwars_arena.core.l2_capacity import (ACTIVE_FIELDS, _bytes, cached_active_sizes, execution_active_usage,
                                            pending_feedback_utf8_sizes)
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_l2_state, validate_limits
from bedwars_arena.core.messages import Intent
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_history_limits import extended_limits
from test_l2_life import enter_phase
from test_l2_runner import Policy


def active_limits():
    return {**extended_limits(),'schema_version':3,
            'active_limits':{name:{'count':100000,'utf8_bytes':100000000} for name in ACTIVE_FIELDS},
            'ground_units':1000000,'public_reference_bytes_per_team':100000000,
            'pending_feedback_bytes_per_player':1000000}


class L2ActiveLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def world(self,limits=None,preset=None):
        return L2MatchEngine.create(self.definitions,seed=107,limits=active_limits() if limits is None else limits,
                                    match_id='active-limits',preset=preset)

    def packet(self):
        return {'protocol_version':1,'match_id':'active-limits','player_id':'red_1',
                'decision_round_id':'r0','observed_tick':0,'life_index':1,
                'requests':[{'request_id':'猫','kind':'turn','payload':{'x':1,'z':0}}]}

    def policies(self):
        return {row['player_id']:Policy() for row in self.definitions.scenario.data['players']}

    def test_schema_is_explicit_and_formal_remains_unavailable(self):
        limits=active_limits();self.assertEqual(validate_limits(limits),limits)
        invalid=[]
        missing=deepcopy(limits);del missing['active_limits']['tnt'];invalid.append(missing)
        extra=deepcopy(limits);extra['active_limits']['unknown']={'count':1,'utf8_bytes':1};invalid.append(extra)
        boolean=deepcopy(limits);boolean['ground_units']=True;invalid.append(boolean)
        negative=deepcopy(limits);negative['pending_feedback_bytes_per_player']=-1;invalid.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';invalid.append(formal)
        for candidate in invalid:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError): validate_limits(candidate)

    def test_generous_live_limits_preserve_gameplay_and_observations(self):
        runners=[]
        for limits in (extended_limits(),active_limits()):
            world=self.world(limits);match=L2MatchBoundary(world,episode_limit_ticks=3);policies=self.policies()
            policies['red_1']=Policy(lambda obs,n:self.packet()['requests'] if n==1 else [])
            runner=L2MatchRunner(match,policies,soft_timeout_ms=10000);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second)
        a,b=(runner.match.snapshot()['public_references'] for runner in runners)
        self.assertEqual(a,b)
        self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual([frame['events'] for frame in runners[0].frames],
                         [frame['events'] for frame in runners[1].frames])

    def test_live_count_and_byte_limits_on_real_recoverable_state(self):
        preset={'ground_items':[{'item_key':'iron','quantity':65,'x':0,'z':0}],
                'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':10,'direction_x':1,'direction_z':0},
                            {'kind':'tnt','player_id':'blue_1','x':1,'z':1}]}
        world=self.world(preset=preset);world.open_round('r0');world.receive_actions(self.packet())
        snapshot=world.snapshot();usage=execution_active_usage(snapshot['state'])
        self.assertEqual((usage['ground_items']['count'],usage['ground_units'],usage['arrows']['count'],
                          usage['tnt']['count'],usage['entities']['count']),(2,65,1,1,4))
        exact=deepcopy(snapshot)
        exact['state']['execution_limits']['active_limits']={name:usage[name] for name in ACTIVE_FIELDS}
        exact['state']['execution_limits']['ground_units']=usage['ground_units']
        L2MatchEngine.restore(exact,self.definitions)
        for name in ACTIVE_FIELDS:
            for metric in ('count','utf8_bytes'):
                if usage[name][metric]==0: continue
                tampered=deepcopy(exact)
                tampered['state']['execution_limits']['active_limits'][name][metric]-=1
                with self.subTest(name=name,metric=metric),self.assertRaisesRegex(ValueError,name):
                    L2MatchEngine.restore(tampered,self.definitions)
        tampered=deepcopy(exact);tampered['state']['execution_limits']['ground_units']-=1
        with self.assertRaisesRegex(ValueError,'ground_units'):L2MatchEngine.restore(tampered,self.definitions)

    def test_sparse_active_sizes_keep_entity_bytes_and_ground_units(self):
        state = self.world(preset={'ground_items':[{'item_key':'iron','quantity':1,'x':1,'z':1}]*16}).state
        limits = state['execution_limits']['active_limits']
        previous = cached_active_sizes(state,limits,100,None)
        entities = state['entities']
        old_id, old = next(iter(entities.items()))
        new_id = 'i000000000000ffff'
        changed = {old_id:{**old,'quantity':31},new_id:{**old,'entity_id':new_id,'quantity':13}}
        candidate = {**state,'entities':{**entities,**changed}}
        with geometry_work(100_000,revision=3) as cold:
            complete = cached_active_sizes(candidate,limits,100,None)
        with geometry_work(100_000,revision=3) as warm:
            sparse = cached_active_sizes(candidate,limits,100,previous,_entity_changes=(entities,changed))
        self.assertEqual(sparse,complete)
        self.assertEqual(warm.report(),cold.report())
        with self.assertRaisesRegex(ValueError,'ground_units'):
            cached_active_sizes(candidate,limits,58,previous,_entity_changes=(entities,changed))

    def test_pending_intent_limit_rejects_transaction_without_partial_changes(self):
        state=enter_phase(self.world().state,1,20)
        state['execution_limits']['active_limits']['pending_intents']['count']=0
        before=deepcopy(state);plan=ChangeSet.from_state(state)
        plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='void_death_candidate',
            created_at=1,target_phase=60,payload={'player_id':'red_1','life_index':1,
                                                 'position':{'x':0,'z':49}}))
        with self.assertRaisesRegex(ValueError,'pending_intents active count'):
            apply_plan(state,plan,budget=state['execution_limits'],
                       validate=lambda value:validate_l2_state(value,self.definitions))
        self.assertEqual(state,before)
        state['execution_limits']['active_limits']['pending_intents']={'count':1,'utf8_bytes':2}
        before=deepcopy(state)
        with self.assertRaisesRegex(ValueError,'pending_intents active utf8_bytes'):
            apply_plan(state,plan,budget=state['execution_limits'],
                       validate=lambda value:validate_l2_state(value,self.definitions))
        self.assertEqual(state,before)
        state['execution_limits']['active_limits']['pending_intents']['utf8_bytes']=100000
        candidate,_=apply_plan(state,plan,budget=state['execution_limits'],
                               validate=lambda value:validate_l2_state(value,self.definitions))
        self.assertEqual(len(candidate['execution']['pending_intents']),1)

    def test_generator_entity_overflow_faults_and_replays(self):
        limits=active_limits();limits['active_limits']['ground_items']['count']=0
        world=self.world(limits);match=L2MatchBoundary(world,episode_limit_ticks=30)
        runner=L2MatchRunner(match,self.policies(),soft_timeout_ms=10000)
        with self.assertRaisesRegex(WorldFault,'ground_items active count'):runner.run()
        self.assertEqual(world.state['tick'],19)
        self.assertFalse(runner.terminated);self.assertFalse(runner.truncated)
        replay=verify_trace(runner.trace(),self.definitions)
        self.assertTrue(replay['failure_reproduced']);self.assertEqual(replay['checked_ticks'],19)

    def test_projectile_and_tnt_creation_limits_are_atomic_and_replayable(self):
        for kind,capacity,completion_tick in (('arrow','arrows',21),('tnt','tnt',5)):
            for maximum in (0,1):
                with self.subTest(entity=kind,maximum=maximum):
                    inventory={'wooden_sword':1,'shears':1}
                    inventory.update({'bow':1,'arrow':1} if kind=='arrow' else {'tnt':2})
                    preset={'players':{'red_1':{
                        'x':0 if kind=='arrow' else 4.5,'z':0 if kind=='arrow' else .5,
                        'facing_x':1,'facing_z':0,'inventory':inventory,
                        'held_item':'bow' if kind=='arrow' else 'tnt'}}}
                    limits=active_limits();limits['active_limits'][capacity]['count']=maximum
                    world=self.world(limits,preset)
                    match=L2MatchBoundary(world,episode_limit_ticks=completion_tick+1,
                                          decision_interval=completion_tick)
                    request={'request_id':'fire','kind':'shoot' if kind=='arrow' else 'place_tnt',
                             'payload':{} if kind=='arrow' else {'x':4,'z':0}}
                    policies=self.policies()
                    policies['red_1']=Policy(lambda _obs,n:[request] if n==1 else [])
                    runner=L2MatchRunner(match,policies,soft_timeout_ms=10000)
                    previous=[];advance=match.advance
                    def capture_before_advance():
                        previous[:]=[match.snapshot()]
                        return advance()
                    with patch.object(match,'advance',side_effect=capture_before_advance):
                        if maximum==0:
                            with self.assertRaisesRegex(WorldFault,capacity+' active count'):
                                runner.decision_step()
                            self.assertEqual(match.snapshot(),previous[0])
                            self.assertEqual(world.state['tick'],completion_tick-1)
                            self.assertEqual(runner.failure['stage'],'advance')
                            self.assertEqual(world.state['players']['red_1']['life']['inventory'][kind],
                                             1 if kind=='arrow' else 2)
                            self.assertFalse(any(entity['kind']==kind for entity in world.state['entities'].values()))
                            with self.assertRaisesRegex(WorldFault,'Faulted'):world.step()
                            replay=verify_trace(runner.trace(),self.definitions)
                            self.assertTrue(replay['failure_reproduced'])
                            self.assertEqual(replay['checked_ticks'],completion_tick-1)
                        else:
                            runner.decision_step()
                            self.assertEqual(world.state['tick'],completion_tick)
                            self.assertEqual(sum(entity['kind']==kind for entity in world.state['entities'].values()),1)
                            self.assertEqual(world.state['players']['red_1']['life']['inventory'].get(kind,0),
                                             0 if kind=='arrow' else 1)
                            runner.run()
                            replay=verify_trace(runner.trace(),self.definitions)
                            self.assertTrue(replay['truncated'])
                            self.assertEqual(replay['checked_ticks'],completion_tick+1)

    def test_pending_feedback_bytes_match_observation_and_fault_before_tick_publish(self):
        world=self.world();match=L2MatchBoundary(world,episode_limit_ticks=3);policies=self.policies()
        policies['red_1']=Policy(lambda obs,n:self.packet()['requests'] if n==1 else [])
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000);runner.decision_step()
        sizes=pending_feedback_utf8_sizes(world.state);snapshot=world.snapshot()
        match.open_round('inspect');feedback=match.observe('red_1')['feedback']
        expected=len(json.dumps(feedback,ensure_ascii=False,sort_keys=True,separators=(',',':'),
                                allow_nan=False).encode('utf-8'))
        self.assertEqual(sizes['red_1'],expected);self.assertGreater(expected,95)
        exact=deepcopy(snapshot);exact['state']['execution_limits']['pending_feedback_bytes_per_player']=max(sizes.values())
        L2MatchEngine.restore(exact,self.definitions)
        exact['state']['execution_limits']['pending_feedback_bytes_per_player']=max(sizes.values())-1
        with self.assertRaisesRegex(ValueError,'feedback utf8_bytes'):L2MatchEngine.restore(exact,self.definitions)
        limits=active_limits();limits['pending_feedback_bytes_per_player']=expected-1
        failing=self.world(limits);bad_match=L2MatchBoundary(failing,episode_limit_ticks=3);policies=self.policies()
        policies['red_1']=Policy(lambda obs,n:self.packet()['requests'] if n==1 else [])
        bad=L2MatchRunner(bad_match,policies,soft_timeout_ms=10000)
        with self.assertRaisesRegex(WorldFault,'feedback utf8_bytes'):bad.decision_step()
        self.assertEqual(failing.state['tick'],0)
        self.assertTrue(verify_trace(bad.trace(),self.definitions)['failure_reproduced'])

    def test_feedback_bytes_cover_errors_traps_outcomes_and_hits(self):
        preset={'players':{'red_1':{'x':5,'z':46,'inventory':{'wooden_sword':1,'shears':1,'diamond':2}},
                           'blue_1':{'x':-8,'z':37,'protection_ticks':0}}}
        world=self.world(preset=preset);match=L2MatchBoundary(world,episode_limit_ticks=5)
        def submit(round_id,requests):
            state=match.state
            packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                      'decision_round_id':round_id,'observed_tick':state['tick'],
                      'life_index':player['life_index'],'requests':requests if pid=='red_1' else []}
                     for pid,player in state['players'].items()]
            match.receive_actions_batch(packets);match.seal_round()
        match.open_round('r0')
        submit('r0',[{'invalid':'request'},{'request_id':'move','kind':'move','payload':{'x':1,'z':0}},
                     {'request_id':'trap','kind':'buy_trap','payload':{'trap_type':'reveal','max_cost':1}}])
        # While the current round is sealed, its unreported packet error already
        # occupies capacity even before the gameplay tick is processed.
        self.assertGreater(pending_feedback_utf8_sizes(world.state)['red_1'],95)
        match.advance();first=pending_feedback_utf8_sizes(world.state)
        match.open_round('r1')
        for pid,size in first.items(): self.assertEqual(_bytes(match.observe(pid)['feedback']),size)
        feedback=match.observe('red_1')['feedback']
        self.assertTrue(feedback['packet_errors']);self.assertTrue(feedback['request_results'])
        self.assertTrue(feedback['trap_alarms'])
        submit('r1',[{'request_id':'stop','kind':'cancel','payload':{'channel':'movement'}}])
        match.advance();state=world.state;plan=ChangeSet.from_state(state)
        plan.emit(kind='melee_hit',tick=state['tick'],phase=90,
                  payload={'player_id':'red_1','target_player_id':'blue_1'})
        world.commit(plan);second=pending_feedback_utf8_sizes(world.state)
        match.open_round('r2')
        for pid,size in second.items(): self.assertEqual(_bytes(match.observe(pid)['feedback']),size)
        feedback=match.observe('red_1')['feedback']
        self.assertTrue(feedback['action_outcomes']);self.assertTrue(feedback['hit_events'])

    def test_feedback_bytes_accumulate_across_multiple_ticks(self):
        world=self.world();match=L2MatchBoundary(world,episode_limit_ticks=6,decision_interval=3)
        match.open_round('r0');state=match.state
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':player['life_index'],'requests':[]}
                 for pid,player in state['players'].items()]
        match.receive_actions_batch(packets);match.seal_round()
        for _ in range(3):
            match.advance();state=world.state;plan=ChangeSet.from_state(state)
            plan.emit(kind='melee_hit',tick=state['tick'],phase=90,
                      payload={'player_id':'red_1','target_player_id':'blue_1'})
            world.commit(plan)
        sizes=pending_feedback_utf8_sizes(world.state);match.open_round('r3')
        feedback=match.observe('red_1')['feedback']
        self.assertEqual(len(feedback['hit_events']),3)
        self.assertEqual(sizes['red_1'],_bytes(feedback))

    def test_public_reference_bytes_are_atomic_and_replay_opening_fault(self):
        preset={'ground_items':[{'item_key':'iron','quantity':1,'x':0,'z':47},
                                {'item_key':'gold','quantity':1,'x':1,'z':47}]}
        probe=self.world(preset=preset);match=L2MatchBoundary(probe,episode_limit_ticks=2)
        match.open_round('r0');refs=match._references.data['teams']
        size=max(_bytes(entry) for entry in refs.values());self.assertGreater(size,_bytes({'next':1,'instances':{}}))
        exact=active_limits();exact['public_reference_bytes_per_team']=size
        exact_match=L2MatchBoundary(self.world(exact,preset=preset),episode_limit_ticks=2)
        exact_match.open_round('r0');state=exact_match.state
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':player['life_index'],'requests':[]}
                 for pid,player in state['players'].items()]
        exact_match.receive_actions_batch(packets);exact_match.seal_round();snapshot=exact_match.snapshot()
        L2MatchBoundary.restore(snapshot,self.definitions,world_type=L2MatchEngine)
        tampered=deepcopy(snapshot)
        tampered['world']['state']['execution_limits']['public_reference_bytes_per_team']=size-1
        with self.assertRaisesRegex(ValueError,'Public reference utf8_bytes'):
            L2MatchBoundary.restore(tampered,self.definitions,world_type=L2MatchEngine)
        limits=active_limits();limits['public_reference_bytes_per_team']=size-1
        world=self.world(limits,preset);bad_match=L2MatchBoundary(world,episode_limit_ticks=2);before=bad_match.snapshot()
        runner=L2MatchRunner(bad_match,self.policies(),soft_timeout_ms=10000)
        with self.assertRaisesRegex(WorldFault,'Public reference utf8_bytes'):runner.decision_step()
        self.assertEqual(bad_match.snapshot(),before);self.assertEqual(runner.failure['stage'],'round_open')
        self.assertTrue(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])


if __name__=='__main__': unittest.main()
