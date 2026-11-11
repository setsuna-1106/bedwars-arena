"""W03 team and generator presets start at tick zero and remain private."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from test_l2_life import LIMITS
from test_l2_s3_engine import req, send


class L2TeamPresetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.definitions=load_l2_definitions()
        cls.limits=load_formal_l2_limits()

    def create(self,preset=None):
        return L2MatchEngine.create(self.definitions,seed=53,limits=self.limits,match_id='preset-test',preset=preset)

    def test_team_and_generator_preset_run_restore_and_keep_sources(self):
        preset={'source':'team-preset-test',
                'players':{'blue_1':{'x':3,'z':44,'protection_ticks':0}},
                'teams':{'red':{'upgrades':{'maniac_miner':2,'forge':1},
                                'trap_queue':[{'trap_type':'mining_fatigue','purchased_by':'red_1'},
                                              {'trap_type':'reveal','purchased_by':'red_2'}]}},
                'generators':{'north_iron':{'next_spawn_at':2}}}
        original=deepcopy(preset);world=self.create(preset);state=world.state
        self.assertEqual(preset,original)
        self.assertEqual(state['tick'],0)
        self.assertEqual(state['preset_source'],'team-preset-test')
        self.assertEqual(state['teams']['red']['upgrades'],{'forge':1,'maniac_miner':2})
        traps=state['teams']['red']['trap_queue']
        self.assertEqual([trap['trap_type'] for trap in traps],['miner_fatigue','reveal'])
        self.assertEqual([trap['purchased_by'] for trap in traps],['red_1','red_2'])
        self.assertEqual(len({trap['trap_id'] for trap in traps}),2)
        self.assertTrue(all(trap['purchased_at']==0 for trap in traps))
        self.assertEqual(state['generators']['north_iron']['next_spawn_at'],2)
        facts=[fact['kind'] for fact in world.initial_facts]
        self.assertEqual(facts.count('team_upgrade_preset'),2)
        self.assertEqual(facts.count('trap_preset'),2)
        self.assertEqual(facts.count('generator_schedule_preset'),1)
        self.assertNotIn('trap_purchased',facts)
        self.assertNotIn('resource_generated',facts)
        world.step()
        state=world.state
        self.assertEqual(len(state['teams']['red']['trap_queue']),1)
        self.assertTrue(any(effect['effect_type']=='mining_fatigue'
                            for effect in state['players']['blue_1']['life']['effects']))
        self.assertEqual(state['generators']['north_iron']['next_spawn_at'],2)
        restored=L2MatchEngine.restore(world.snapshot(),self.definitions)
        world.step();restored.step()
        self.assertEqual(world.state,restored.state)
        self.assertEqual(world.last_facts,restored.last_facts)
        self.assertEqual(world.state['generators']['north_iron']['next_spawn_at'],18)
        generated=[fact for fact in world.last_facts if fact['kind']=='resource_generated' and
                   fact['payload']['generator_id']=='north_iron']
        self.assertEqual(len(generated),1)

    def test_hidden_team_preset_does_not_change_enemy_observation(self):
        baseline=self.create()
        preset={'teams':{'red':{'upgrades':{'forge':1},
                                'trap_queue':[{'trap_type':'reveal','purchased_by':'red_1'}]}}}
        changed=self.create(preset)
        a=L2MatchBoundary(baseline,episode_limit_ticks=3)
        b=L2MatchBoundary(changed,episode_limit_ticks=3)
        a.open_round('r0');b.open_round('r0')
        self.assertEqual(a.observe('blue_1'),b.observe('blue_1'))
        self.assertNotEqual(a.observe('red_1')['own_team'],b.observe('red_1')['own_team'])

    def test_actual_bed_break_remains_40_ticks_during_fatigue_and_upgrade(self):
        attacker={'x':38.5,'z':-0.5,'facing_x':1,'facing_z':0,'held_item':'shears',
                  'inventory':{'wooden_sword':1,'shears':1},'protection_ticks':0,
                  'effects':[{'kind':'mining_fatigue','duration_ticks':100}]}
        buyer={'x':5,'z':46,'inventory':{'wooden_sword':1,'shears':1,'diamond':4}}
        world=self.create({'players':{'red_1':attacker,'red_2':buyer},
                           'teams':{'red':{'upgrades':{'maniac_miner':1}}}})
        send(world,'r0',{'red_1':[req('bed','break_bed',{'team_id':'blue'})],
                         'red_2':[req('upgrade','buy_upgrade',{'upgrade':'maniac_miner','target_level':2})]})
        world.step()
        self.assertEqual(world.state['teams']['red']['upgrades']['maniac_miner'],2)
        self.assertEqual(world.state['teams']['blue']['bed_state']['status'],'present')
        for _ in range(29):world.step()
        restored=L2MatchEngine.restore(world.snapshot(),self.definitions)
        for _ in range(10):world.step();restored.step()
        self.assertEqual(world.state['tick'],40)
        self.assertEqual(world.state['teams']['blue']['bed_state']['status'],'present')
        world.step();restored.step()
        self.assertEqual(world.state,restored.state)
        self.assertEqual(world.state['teams']['blue']['bed_state'],{'status':'destroyed','destroyed_at':41})
        self.assertEqual(world.state['execution']['attributed_beds']['red'],1)
        self.assertEqual([fact['kind'] for fact in world.last_facts].count('bed_destroyed'),1)

    def test_simultaneous_team_upgrade_charges_only_first_eligible_player(self):
        player={'x':5,'z':46,'inventory':{'wooden_sword':1,'shears':1,'diamond':2}}
        world=self.create({'players':{'red_1':player,'red_2':deepcopy(player)}})
        buy={'upgrade':'reinforced_armor','target_level':1}
        send(world,'r0',{'red_1':[req('first','buy_upgrade',buy)],
                         'red_2':[req('second','buy_upgrade',buy)]})
        world.step();state=world.state
        self.assertEqual(state['teams']['red']['upgrades']['reinforced_armor'],1)
        self.assertNotIn('diamond',state['players']['red_1']['life']['inventory'])
        self.assertEqual(state['players']['red_2']['life']['inventory']['diamond'],2)
        self.assertEqual(state['execution']['request_records']['red_2']['second']['result']['reason'],
                         'TARGET_LEVEL_CHANGED')

    def test_preset_order_is_deterministic(self):
        left={'teams':{'blue':{'upgrades':{'forge':2,'reinforced_armor':1}},
                       'red':{'upgrades':{'forge':1,'maniac_miner':2}}},
              'generators':{'east_iron':{'next_spawn_at':3},'north_iron':{'next_spawn_at':2}}}
        right={'generators':{'north_iron':{'next_spawn_at':2},'east_iron':{'next_spawn_at':3}},
               'teams':{'red':{'upgrades':{'maniac_miner':2,'forge':1}},
                        'blue':{'upgrades':{'reinforced_armor':1,'forge':2}}}}
        first,second=self.create(left),self.create(right)
        self.assertEqual(first.state,second.state)
        self.assertEqual(first.initial_facts,second.initial_facts)

    def test_invalid_team_and_generator_fields_fail_before_publication(self):
        invalid=[
            {'teams':{'purple':{}}},
            {'teams':{'red':None}},
            {'teams':{'red':{'other':1}}},
            {'teams':{'red':{'upgrades':{'forge':3}}}},
            {'teams':{'red':{'upgrades':{'forge':True}}}},
            {'teams':{'red':{'upgrades':{'heal_pool':1}}}},
            {'teams':{'red':{'upgrades':[]}}},
            {'teams':{'red':{'trap_queue':None}}},
            {'teams':{'red':{'trap_queue':[{'trap_type':'reveal','purchased_by':'blue_1'}]}}},
            {'teams':{'red':{'trap_queue':[{'trap_type':'blindness','purchased_by':'red_1'}]}}},
            {'teams':{'red':{'trap_queue':[{'trap_type':[],'purchased_by':'red_1'}]}}},
            {'teams':{'red':{'trap_queue':[{'trap_type':'reveal','purchased_by':'red_1'}]*4}}},
            {'generators':{'missing':{'next_spawn_at':1}}},
            {'generators':{'north_iron':None}},
            {'generators':{'north_iron':{'next_spawn_at':0}}},
            {'generators':{'north_iron':{'next_spawn_at':True}}},
            {'generators':{'north_iron':{'next_spawn_at':1,'schedule_id':'external'}}},
        ]
        for preset in invalid:
            with self.subTest(preset=preset):
                original=deepcopy(preset)
                with self.assertRaises(ValueError):self.create(preset)
                self.assertEqual(preset,original)

    def test_preset_facts_obey_the_existing_ledger_limit(self):
        baseline=L2MatchEngine.create(self.definitions,seed=53,limits=LIMITS,match_id='preset-limit')
        limits=deepcopy(LIMITS)
        limits['seen_messages_and_requests']=len(baseline.state['execution']['seen_messages'])
        unchanged=L2MatchEngine.create(self.definitions,seed=53,limits=limits,match_id='preset-limit')
        self.assertEqual(unchanged.state['tick'],0)
        preset={'teams':{'red':{'upgrades':{'forge':1}}}}
        with self.assertRaisesRegex(ValueError,'budget exceeded'):
            L2MatchEngine.create(self.definitions,seed=53,limits=limits,match_id='preset-limit',preset=preset)


if __name__=='__main__':unittest.main()
