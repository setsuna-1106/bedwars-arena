"""The standard-trial driver keeps stoppage, failure and game outcome separate."""
from contextlib import redirect_stdout
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT=Path(__file__).resolve().parents[1]
SCRIPT=ROOT/'examples'/'l2-standard-trial.py'
LIMITS=ROOT/'examples'/'l2-temporary-limits-high-work.json'


class L2StandardTrialTests(unittest.TestCase):
    def command(self,root,name,*extra,limits=LIMITS):
        env={**os.environ,'OPENBLAS_NUM_THREADS':'1'}
        return subprocess.run([sys.executable,str(SCRIPT),'--output',str(root/name),
                               '--limits',str(limits),'--episode-limit','3','--snapshot-every','2',
                               '--checkpoint-every','1','--progress-every','1',*extra],
                              cwd=root,env=env,capture_output=True,text=True,timeout=90)

    def test_stop_resume_and_full_trace_match_uninterrupted(self):
        with tempfile.TemporaryDirectory(prefix='l2-trial-') as directory:
            root=Path(directory)
            first=self.command(root,'first','--stop-after','1')
            self.assertEqual(first.returncode,0,first.stderr)
            stopped=json.loads((root/'first'/'summary.json').read_text())
            self.assertTrue(stopped['monitor_stopped']);self.assertEqual(stopped['game']['tick'],1)
            self.assertFalse(stopped['game']['terminated']);self.assertFalse(stopped['game']['truncated'])
            checkpoint=root/'first'/'checkpoint.json'
            resumed=self.command(root,'resumed','--resume',str(checkpoint))
            self.assertEqual(resumed.returncode,0,resumed.stderr)
            direct=self.command(root,'direct')
            self.assertEqual(direct.returncode,0,direct.stderr)
            resumed_trace=json.loads((root/'resumed'/'trace'/'trace.json').read_text())
            direct_trace=json.loads((root/'direct'/'trace'/'trace.json').read_text())
            self.assertEqual(resumed_trace,direct_trace)
            report=json.loads((root/'resumed'/'summary.json').read_text())
            self.assertFalse(report['monitor_stopped']);self.assertTrue(report['game']['truncated'])
            self.assertEqual(report['replay']['checked_ticks'],3);self.assertEqual(report['policy_faults'],0)
            self.assertEqual(report['trace_sha256'],sha256((root/'resumed'/'trace'/'trace.json').read_bytes()).hexdigest())
            progress=[json.loads(line) for line in (root/'resumed'/'progress.jsonl').read_text().splitlines()]
            replaying=[row for row in progress if row['status']=='replaying']
            self.assertEqual([(row['replay_tick'],row['replay_checked_ticks']) for row in replaying],[(1,1),(2,2),(3,3)])
            self.assertTrue(all(row['tick']==3 for row in replaying))
            self.assertEqual(progress[-1]['status'],'record_verified')

    def test_temporary_limits_cannot_start_standard_length(self):
        with tempfile.TemporaryDirectory(prefix='l2-trial-') as directory:
            root=Path(directory);env={**os.environ,'OPENBLAS_NUM_THREADS':'1'}
            result=subprocess.run([sys.executable,str(SCRIPT),'--output',str(root/'run'),
                                   '--limits',str(LIMITS),'--episode-limit','18000'],
                                  cwd=root,env=env,capture_output=True,text=True,timeout=30)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('requires formal',result.stderr);self.assertFalse((root/'run').exists())

    def test_rotated_roles_are_recorded_and_required_for_resume(self):
        with tempfile.TemporaryDirectory(prefix='l2-trial-roles-') as directory:
            root=Path(directory)
            role_args=('--focus-team','blue','--seat-rotation','1')
            first=self.command(root,'first','--stop-after','1',*role_args)
            self.assertEqual(first.returncode,0,first.stderr)
            metadata=json.loads((root/'first'/'metadata.json').read_text())
            self.assertEqual(metadata['roles_by_team']['blue'],['defender','raider','builder'])
            self.assertEqual(metadata['roles_by_team']['red'],['builder','defender','raider'])
            self.assertEqual(metadata['policies']['blue_3']['name'],'l2-economy-builder')
            checkpoint=str(root/'first'/'checkpoint.json')
            mismatch=self.command(root,'mismatch','--resume',checkpoint,'--focus-team','blue',
                                  '--seat-rotation','2')
            self.assertNotEqual(mismatch.returncode,0)
            self.assertIn('role assignment',mismatch.stderr)
            self.assertFalse((root/'mismatch').exists())
            resumed=self.command(root,'resumed','--resume',checkpoint,*role_args)
            direct=self.command(root,'direct',*role_args)
            self.assertEqual(resumed.returncode,0,resumed.stderr)
            self.assertEqual(direct.returncode,0,direct.stderr)
            self.assertEqual(json.loads((root/'resumed'/'trace'/'trace.json').read_text()),
                             json.loads((root/'direct'/'trace'/'trace.json').read_text()))

    def test_trace_change_during_replay_is_recorded_as_failure(self):
        spec=importlib.util.spec_from_file_location('l2_standard_trial',SCRIPT)
        driver=importlib.util.module_from_spec(spec);spec.loader.exec_module(driver)
        with tempfile.TemporaryDirectory(prefix='l2-trial-hash-') as directory:
            output=Path(directory)/'run'
            argv=[str(SCRIPT),'--output',str(output),'--limits',str(LIMITS),'--episode-limit','1',
                  '--snapshot-every','1','--checkpoint-every','1','--progress-every','1']
            with patch.object(sys,'argv',argv), patch.object(driver,'file_sha256',side_effect=['a'*64,'b'*64]), \
                    redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError,'changed during verification'):
                driver.main()
            result=json.loads((output/'summary.json').read_text())
            self.assertEqual(result['replay_error']['type'],'ValueError')
            self.assertNotIn('trace_sha256',result)
            progress=(output/'progress.jsonl').read_text().splitlines()
            self.assertEqual(json.loads(progress[-1])['status'],'replay_failed')

    def test_world_fault_is_saved_and_reproduced_without_game_result(self):
        with tempfile.TemporaryDirectory(prefix='l2-trial-') as directory:
            root=Path(directory);limits=json.loads(LIMITS.read_text());limits['work_items_per_tick']=1
            fixture=root/'low-limits.json';fixture.write_text(json.dumps(limits),encoding='utf-8')
            result=self.command(root,'fault',limits=fixture)
            self.assertNotEqual(result.returncode,0,result.stderr)
            report=json.loads((root/'fault'/'summary.json').read_text())
            self.assertEqual(report['game']['failure']['type'],'WorldFault')
            self.assertIsNone(report['game']['result'])
            self.assertFalse(report['game']['terminated']);self.assertFalse(report['game']['truncated'])
            self.assertTrue(report['replay']['failure_reproduced'])


if __name__=='__main__': unittest.main()
