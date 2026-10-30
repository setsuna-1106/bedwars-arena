"""Verified L2 viewer retains exactly the recorded observation boundaries."""
from copy import deepcopy
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import json
import tempfile
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.cli import main
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import _verify_trace
from bedwars_arena.replay.l2_viewer import _world, build_l2_viewer_data, export_l2_viewer, materialize_l2_observation
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS
from test_l2_runner import Policy
from test_l2_s3_engine import req


class L2ViewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def trace(self,*,preset=None):
        world=L2MatchEngine.create(self.definitions,seed=71,limits=LIMITS,match_id='viewer',preset=preset)
        match=L2MatchBoundary(world,episode_limit_ticks=3,decision_interval=2)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000,snapshot_interval_ticks=1); runner.run()
        return runner.trace()

    def test_all_twelve_views_match_actual_observation_and_only_recorded_rounds(self):
        trace=self.trace(); data=build_l2_viewer_data(trace,self.definitions)
        self.assertEqual([frame['tick'] for frame in data['frames']],[0,1,2,3])
        self.assertEqual([frame['views'] is not None for frame in data['frames']],[True,False,True,False])
        match=L2MatchBoundary.restore(trace['initial_snapshot'],self.definitions,world_type=L2MatchEngine)
        match.open_round(trace['rounds'][0]['round_id'])
        for row in self.definitions.scenario.data['players']:
            pid=row['player_id'];actual=materialize_l2_observation(data,0,pid)
            self.assertEqual(actual,match.observe(pid))
            self.assertEqual(materialize_l2_observation(data,1,pid),actual)

    def test_visual_deltas_reconstruct_final_world(self):
        trace=self.trace(); data=build_l2_viewer_data(trace,self.definitions); world=deepcopy(data['initial_world'])
        for frame in data['frames'][1:]:
            for key,changes in frame['delta'].items():
                if key=='result': world[key]=changes; continue
                for name,value in changes.items():
                    if value is None: world[key].pop(name,None)
                    else: world[key][name]=value
            world['tick']=frame['tick']
        self.assertEqual(world,_world(trace['final_snapshot']['world']['state']))

    def test_visible_projectiles_and_chest_preserve_filtered_player_view(self):
        preset={'players':{'red_1':{'x':-5,'z':46},
                           'blue_1':{'x':4,'z':46,'effects':[{'kind':'invisibility','duration_ticks':100}]}},
                'entities':[{'kind':'arrow','player_id':'blue_1','x':0,'z':46,'direction_x':1,'direction_z':0},
                            {'kind':'tnt','player_id':'green_1','x':3,'z':46}],
                'containers':{'red':{'iron':7}}}
        data=build_l2_viewer_data(self.trace(preset=preset),self.definitions)
        red=materialize_l2_observation(data,0,'red_1')
        self.assertEqual({item['kind'] for item in red['visible_objects']},{'arrow','tnt'})
        self.assertTrue(all('source' not in item for item in red['visible_objects']))
        self.assertNotIn('blue_1',[item['player_id'] for item in red['visible_enemies']])
        self.assertEqual(red['accessible_chests'][0]['inventory'],{'iron':7})
        self.assertEqual({item['kind'] for item in data['initial_world']['entities'].values()},{'arrow','tnt'})

    def test_moving_views_reconstruct_each_recorded_frame_and_remove_old_cells(self):
        world=L2MatchEngine.create(self.definitions,seed=72,limits=LIMITS,match_id='viewer-moving')
        match=L2MatchBoundary(world,episode_limit_ticks=6)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        for index in (1,2,3):
            policies[f'red_{index}']=Policy(lambda obs,n:[req('move','move',{'x':1,'z':0})] if n==1 else [])
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000);runner.run();trace=runner.trace()
        data=build_l2_viewer_data(trace,self.definitions)
        class Capture:
            def __init__(self):self.rounds={}
            def initial(self,state):pass
            def frame(self,state,record):pass
            def observations(self,tick,observations):self.rounds[tick]=deepcopy(observations)
        capture=Capture();_verify_trace(trace,self.definitions,observer=capture)
        for tick,observations in capture.rounds.items():
            for pid,expected in observations.items():
                self.assertEqual(materialize_l2_observation(data,tick,pid),expected)
        self.assertTrue(any(value is None for frame in data['frames'][1:] if frame['views'] is not None
                            for team in frame['views']['teams'].values()
                            for value in team.get('visible_cells',{}).values()))
        full_bytes=sum(len(json.dumps({key:value for key,value in observations['red_1'].items()
                                      if key not in ('rules','static_map','definitions')}))
                       for observations in capture.rounds.values())
        delta_bytes=sum(len(json.dumps(frame['views']['teams'].get('red',{})))
                        for frame in data['frames'] if frame['views'] is not None)
        self.assertLess(delta_bytes,full_bytes)

    def test_export_verifies_before_creating_self_contained_file(self):
        trace=self.trace()
        with tempfile.TemporaryDirectory(prefix='l2-viewer-test-') as directory:
            root=Path(directory); (root/'trace.json').write_text(json.dumps(trace),encoding='utf-8')
            output=export_l2_viewer(root,root/'viewer.html'); html=output.read_text(encoding='utf-8')
            self.assertIn('bedwars-l2-viewer',html); self.assertNotIn('/*__L2_REPLAY_DATA__*/',html)
            self.assertIn('实际观察 tick',html); self.assertIn('完整世界 · 诊断',html)
            with self.assertRaises(FileExistsError): export_l2_viewer(root,output)
            trace['frames'][0]['match_sha256']='wrong'
            (root/'trace.json').write_text(json.dumps(trace),encoding='utf-8')
            with self.assertRaises(ValueError): export_l2_viewer(root,root/'tampered.html')
            self.assertFalse((root/'tampered.html').exists())

    def test_cli_reports_suffix_and_full_html_verification_separately(self):
        trace=self.trace()
        with tempfile.TemporaryDirectory(prefix='l2-viewer-cli-') as directory:
            root=Path(directory); (root/'trace.json').write_text(json.dumps(trace),encoding='utf-8')
            output=StringIO()
            with redirect_stdout(output):
                status=main(['replay-l2',str(root),'--from-tick','1','--html',str(root/'viewer.html'),'--json'])
            report=json.loads(output.getvalue())
            self.assertEqual(status,0); self.assertEqual((report['verified_from_tick'],report['checked_ticks']),(1,2))
            self.assertEqual(report['html_verified_from_tick'],0)
            self.assertTrue((root/'viewer.html').is_file())


if __name__=='__main__': unittest.main()
