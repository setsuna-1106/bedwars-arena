"""The registered L2 capacity profile is explicit, recoverable and bounded."""
from contextlib import redirect_stdout
from copy import deepcopy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_capacity import _json_exceeds_limit
from bedwars_arena.core.l2_definitions import load_l2_definitions, validate_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import l2_definition_ref, load_formal_l2_limits, validate_limits
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner, PolicySessionLimit
from test_l2_runner import StatefulPolicy


ROOT=Path(__file__).resolve().parents[1]
PROFILE=ROOT/'src'/'bedwars_arena'/'data'/'l2'/'execution-limits-standard-v1.json'
DRIVER=ROOT/'examples'/'l2-standard-trial.py'


class LongSession(StatefulPolicy):
    def save_session(self):return {'value':'猫'*30000}


class NoisyPolicy(StatefulPolicy):
    def on_start(self,_context):raise ValueError('猫'*5000)
    def on_end(self,_context):raise ValueError('猫'*5000)


class L2FormalLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self):
        return {row['player_id']:StatefulPolicy() for row in self.definitions.scenario.data['players']}

    def runner(self,policies=None,*,limit=2):
        world=L2MatchEngine.create(self.definitions,seed=293,limits=load_formal_l2_limits(),match_id='formal-test')
        return L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=limit),policies or self.policies(),
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)

    def test_profile_is_registered_detached_and_bound_to_definitions(self):
        limits=load_formal_l2_limits();self.assertEqual(validate_limits(limits),limits)
        self.assertEqual(limits['formal_definition_ref'],l2_definition_ref(self.definitions))
        for change in ('value','purpose','id','extra'):
            invalid=deepcopy(limits)
            if change=='value':invalid['ground_entities']+=1
            elif change=='purpose':invalid['purpose']='temporary_test'
            elif change=='id':invalid['formal_profile_id']='unregistered'
            else:invalid['unknown']=1
            with self.subTest(change=change),self.assertRaises(ValueError):validate_limits(invalid)
        limits['active_limits']['pending_tasks']['count']=1
        self.assertNotEqual(load_formal_l2_limits(),limits)
        profile=self.definitions.profile.data;profile['life']['respawn_delay_ticks']+=1
        other=validate_l2_definitions(profile,self.definitions.map.data,self.definitions.scenario.data)
        with self.assertRaisesRegex(ValueError,'do not match the definitions'):
            L2MatchEngine.create(other,seed=293,limits=load_formal_l2_limits(),match_id='mismatch')

    def test_formal_checkpoint_resume_and_replay(self):
        runner=self.runner();runner.decision_step();checkpoint=runner.checkpoint()
        resumed=L2MatchRunner.restore_checkpoint(checkpoint,self.definitions,self.policies())
        runner.run();resumed.run()
        self.assertEqual(runner.trace(),resumed.trace())
        self.assertEqual(verify_trace(resumed.trace(),self.definitions)['checked_ticks'],2)

    def test_oversized_session_stops_without_claiming_reproduction(self):
        policies=self.policies();policies['red_1']=LongSession()
        runner=self.runner(policies);runner.decision_step();before=runner.match.snapshot()
        with self.assertRaisesRegex(PolicySessionLimit,'session not retained'):runner.checkpoint()
        trace=runner.trace();self.assertEqual(trace['final_snapshot'],before)
        self.assertEqual(trace['summary']['failure']['stage'],'checkpoint_session')
        result=verify_trace(trace,self.definitions)
        self.assertEqual(result['final_tick'],1);self.assertFalse(result['failure_reproduced'])
        self.assertFalse(result['terminated']);self.assertFalse(result['truncated'])

    def test_oversized_saved_session_is_rejected_before_policy_restore(self):
        runner=self.runner();runner.decision_step();checkpoint=runner.checkpoint()
        checkpoint['sessions']['red_1']['state']={'value':'猫'*30000}
        supplied=self.policies()
        with self.assertRaisesRegex(ValueError,'session utf8_bytes budget exceeded'):
            L2MatchRunner.restore_checkpoint(checkpoint,self.definitions,supplied)
        self.assertTrue(all(not policy.restored for policy in supplied.values()))

    def test_policy_diagnostics_are_bounded_and_verified(self):
        policies=self.policies();policies['red_1']=NoisyPolicy()
        runner=self.runner(policies);runner.run();trace=runner.trace()
        cap=load_formal_l2_limits()['policy_diagnostic_utf8_bytes_per_player']
        start=trace['startup_errors']['red_1']['detail'];end=trace['end_errors'][0]['error']
        self.assertIn('sha256:',start);self.assertIn('sha256:',end)
        self.assertFalse(_json_exceeds_limit(start,cap));self.assertFalse(_json_exceeds_limit(end,cap))
        self.assertEqual(verify_trace(trace,self.definitions)['checked_ticks'],2)
        for field in ('startup','end'):
            invalid=deepcopy(trace)
            if field=='startup':invalid['startup_errors']['red_1']['detail']='x'*5000
            else:invalid['end_errors'][0]['error']='x'*5000
            with self.subTest(field=field),self.assertRaises(ValueError):verify_trace(invalid,self.definitions)

    def test_standard_length_stops_and_resumes_without_pretending_to_finish(self):
        with tempfile.TemporaryDirectory(prefix='l2-formal-') as directory:
            root=Path(directory)
            base=[sys.executable,str(DRIVER),'--limits',str(PROFILE),'--episode-limit','20000',
                  '--checkpoint-every','1','--snapshot-every','1','--progress-every','1']
            first=subprocess.run([*base,'--output',str(root/'first'),'--stop-after','1'],cwd=root,
                                 capture_output=True,text=True,timeout=90)
            self.assertEqual(first.returncode,0,first.stderr)
            report=json.loads((root/'first'/'summary.json').read_text())
            self.assertTrue(report['monitor_stopped']);self.assertEqual(report['game']['tick'],1)
            self.assertFalse(report['game']['terminated']);self.assertFalse(report['game']['truncated'])
            resumed=subprocess.run([*base,'--output',str(root/'second'),'--stop-after','2',
                                    '--resume',str(root/'first'/'checkpoint.json')],cwd=root,
                                   capture_output=True,text=True,timeout=90)
            self.assertEqual(resumed.returncode,0,resumed.stderr)
            self.assertEqual(json.loads((root/'second'/'summary.json').read_text())['game']['tick'],2)

    def test_trial_reports_checkpoint_session_capacity_fault(self):
        spec=importlib.util.spec_from_file_location('l2_formal_trial',DRIVER)
        driver=importlib.util.module_from_spec(spec);spec.loader.exec_module(driver)
        policies=self.policies();policies['red_1']=LongSession()
        with tempfile.TemporaryDirectory(prefix='l2-formal-fault-') as directory:
            output=Path(directory)/'fault'
            argv=[str(DRIVER),'--limits',str(PROFILE),'--output',str(output),'--episode-limit','20000',
                  '--checkpoint-every','1','--progress-every','1']
            with patch.object(driver,'make_l2_script_policies',return_value=policies),patch.object(sys,'argv',argv),redirect_stdout(io.StringIO()):
                status=driver.main()
            self.assertEqual(status,1)
            report=json.loads((output/'summary.json').read_text())
            self.assertEqual(report['game']['failure']['stage'],'checkpoint_session')
            self.assertFalse(report['replay']['failure_reproduced'])
            self.assertIsNone(report['game']['result'])


if __name__=='__main__':unittest.main()
