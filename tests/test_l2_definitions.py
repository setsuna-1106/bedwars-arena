"""L2 fixed geometry, rule catalog, schema and package acceptance."""

from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bedwars_arena.core.l2_definitions import (L2DefinitionError, load_l2_definitions,
                                               require_l2_handlers, validate_l2_definitions)
from bedwars_arena.core.world import WorldEngine


class L2DefinitionTests(unittest.TestCase):
    def setUp(self):
        self.bundle = load_l2_definitions()
        self.profile, self.map, self.scenario = (self.bundle.profile.data, self.bundle.map.data,
                                                  self.bundle.scenario.data)

    def validate(self):
        return validate_l2_definitions(self.profile, self.map, self.scenario)

    def test_selected_parameters_and_world_geometry(self):
        self.assertEqual((len(self.map['teams']), len(self.map['terrain']['islands']),
                          len(self.map['generators']), len(self.map['protected_regions']),
                          len(self.scenario['players'])), (4, 9, 13, 21, 12))
        self.assertEqual([team['bed'] for team in self.map['teams']],
                         [{'x':0,'z':40}, {'x':40,'z':-1}, {'x':-1,'z':-41}, {'x':-41,'z':0}])
        self.assertEqual([team['chest'] for team in self.map['teams']],
                         [{'x':-5,'z':46}, {'x':46,'z':5}, {'x':5,'z':-46}, {'x':-46,'z':-5}])
        self.assertEqual(self.profile['building']['bed_break_duration_ticks'], 40)
        self.assertEqual(self.profile['life']['regeneration_interval_ticks'], 80)
        self.assertEqual(self.profile['visibility']['radius_blocks'], 12)
        self.assertEqual(self.profile['shop']['products']['wood']['price'], 4)
        self.assertEqual(self.profile['shop']['products']['diamond_sword']['currency'], 'emerald')
        self.assertEqual((self.profile['schedule']['global_bed_destruction_tick'],
                          self.profile['schedule']['game_end_tick'],
                          self.profile['schedule']['standard_episode_limit_ticks']), (12000, 18000, 20000))

    def test_hashes_and_detached_data(self):
        self.assertEqual(self.bundle.hashes, {
            'profile':'7c1c10e960fbcb811020f49ecbe5e480dd58979fbf191c07ae135d8f8013c936',
            'map':'d13e6a7040b9e74a04cec1469b5d96a195d59d684231a8b18562de58fb1caa20',
            'scenario':'1e20411ff7c4197d46dbdfab5e1e8101c02a96dc4340ce945247a6687e617344'})
        self.profile['shop']['products']['wool']['price'] = 5
        self.assertEqual(self.bundle.profile.data['shop']['products']['wool']['price'], 4)
        changed = self.validate()
        self.assertNotEqual(changed.profile.sha256, self.bundle.profile.sha256)
        with self.assertRaisesRegex(L2DefinitionError, 'profile content hash mismatch'):
            validate_l2_definitions(self.profile, self.map, self.scenario, expected_hashes=self.bundle.hashes)
        with self.assertRaises(FrozenInstanceError):
            self.bundle.profile.sha256 = 'changed'

    def test_schema_cross_references_and_configuration_rejected(self):
        mutations = [
            lambda: self.profile['game'].update({'extra':1}),
            lambda: self.profile['physics'].update({'player_width':float('nan')}),
            lambda: self.profile['physics'].update({'speed_blocks_per_tick':0.5}),
            lambda: self.profile['shop']['products']['wool'].update({'currency':'unknown'}),
            lambda: self.profile['shop']['products']['wool'].update({'result':'iron'}),
            lambda: self.profile['inventory']['items']['wood'].update({'store_in_team_chest':False}),
            lambda: self.profile['generators']['base_gold'].update({'period_ticks':0}),
            lambda: self.profile['visibility'].update({'radius_blocks':0}),
            lambda: self.profile['schedule'].update({'game_end_tick':12000}),
            lambda: self.scenario['players'][0].update({'team_id':'blue'}),
            lambda: self.scenario['players'][0].update({'player_id':'\ud800'}),
            lambda: self.scenario['players'][0].update({'player_id':'x'*129}),
            lambda: self.scenario['map'].update({'version':'wrong'}),
            lambda: self.map['teams'][1]['bed'].update({'z':0}),
            lambda: self.map['teams'][0]['spawn'].update({'z':60}),
            lambda: self.map['protected_regions'][0]['bounds'].update({'max_z':49}),
            lambda: self.map['generators'][0]['position'].update({'x':20}),
            lambda: self.map['generators'][1].update({'team_id':'blue'}),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                self.setUp()
                mutate()
                with self.assertRaises(L2DefinitionError):
                    self.validate()

    def test_formal_handlers_require_registered_definitions(self):
        require_l2_handlers(self.bundle)
        self.profile['shop']['products']['wool']['price'] = 5
        with self.assertRaisesRegex(L2DefinitionError, 'not registered'):
            require_l2_handlers(self.validate())
        with self.assertRaisesRegex(L2DefinitionError, 'Expected L2'):
            require_l2_handlers(None)
        with self.assertRaisesRegex(ValueError, 'Expected L1Definitions'):
            WorldEngine.create(self.bundle, seed=1)

    def test_cli_and_explicit_json(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, '-m', 'bedwars_arena', 'validate-l2', '--json'],
                                    cwd=directory, capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(result.stdout)['simulation_available'])
            info = subprocess.run([sys.executable, '-m', 'bedwars_arena', 'info', '--json'],
                                  cwd=directory, capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(info.stdout)['l2_local_observation_available'])
            self.assertTrue(json.loads(info.stdout)['l2_simulation_available'])
            self.assertEqual(json.loads(info.stdout)['stage'], 'l2_s7')
            custom = Path(directory) / 'custom.json'
            self.profile['shop']['products']['wool']['price'] = 5
            custom.write_text(json.dumps(self.profile), encoding='utf-8')
            result = subprocess.run([sys.executable, '-m', 'bedwars_arena', 'validate-l2',
                                     '--profile', str(custom), '--json'],
                                    cwd=directory, capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(result.stdout)['valid'])
            self.assertFalse(json.loads(result.stdout)['simulation_available'])
            path = Path(directory) / 'bad.json'
            path.write_text('{"schema_version":1,"schema_version":1}', encoding='utf-8')
            result = subprocess.run([sys.executable, '-m', 'bedwars_arena', 'validate-l2', '--profile', str(path)],
                                    cwd=directory, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn('duplicate JSON key', result.stderr)
            self.assertNotIn('Traceback', result.stderr)


if __name__ == '__main__':
    unittest.main()
