"""Single-trial reporting must distinguish full records, faults and legacy evidence."""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('l2_standard_trial_report',ROOT/'examples/l2-standard-trial-report.py')
audit=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


class L2StandardTrialReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='l2-trial-audit-')
        cls.root=Path(cls.temp.name);cls.record=cls.root/'record'
        command=[sys.executable,str(ROOT/'examples/l2-standard-trial.py'),
                 '--limits',str(ROOT/'src/bedwars_arena/data/l2/execution-limits-standard-v1.json'),
                 '--output',str(cls.record),'--seed','53','--episode-limit','3',
                 '--checkpoint-every','2','--snapshot-every','2','--progress-every','1']
        result=subprocess.run(command,cwd=cls.root,env={**os.environ,'OPENBLAS_NUM_THREADS':'1'},
                              capture_output=True,text=True,timeout=90)
        if result.returncode:raise RuntimeError(result.stderr)

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def copy_record(self):
        directory=Path(tempfile.mkdtemp(dir=self.root));target=directory/'record'
        shutil.copytree(self.record,target)
        self.addCleanup(shutil.rmtree,directory)
        return target

    def test_real_diagnostic_and_independent_replay_cannot_pass_as_standard(self):
        result=audit.audit_trial(self.record,full_replay=True)
        self.assertFalse(result['standard_trial'])
        self.assertFalse(result['standard_trial_passed'])
        self.assertEqual(result['outcome'],'truncated')
        self.assertEqual(result['game']['tick'],3)
        self.assertEqual(result['capacity_at_final_boundary']['tick'],3)
        self.assertEqual(result['capacity_at_final_boundary']['record_collections']['rounds']['count'],3)
        self.assertGreater(result['trace_file_bytes'],0)
        self.assertEqual(result['verification'],'independent-full-replay-and-current-hash')
        self.assertEqual((result['policy_decision_faults'],result['replacement_packets']),(0,0))
        self.assertEqual(audit.audit_trial(self.record)['verification'],'driver-replay-and-saved-hash')

    def test_legacy_replay_is_explicitly_unbound_and_hash_tampering_is_rejected(self):
        record=self.copy_record();summary_path=record/'summary.json';summary=json.loads(summary_path.read_text())
        del summary['trace_sha256'];summary_path.write_text(json.dumps(summary),encoding='utf-8')
        self.assertEqual(audit.audit_trial(record)['verification'],'legacy-driver-replay-without-bound-hash')
        self.assertEqual(audit.audit_trial(record,full_replay=True)['verification'],
                         'independent-full-replay-and-current-hash')
        summary['trace_sha256']='0'*64;summary_path.write_text(json.dumps(summary),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'hash mismatch'):audit.audit_trial(record)

    def test_incomplete_wrong_seed_and_inconsistent_events_are_rejected(self):
        record=self.copy_record();progress=record/'progress.jsonl';original=progress.read_text()
        progress.write_text('\n'.join(original.splitlines()[:-1])+'\n')
        with self.assertRaisesRegex(ValueError,'incomplete'):audit.audit_trial(record)
        progress.write_text(original)
        metadata_path=record/'metadata.json';metadata=json.loads(metadata_path.read_text());changed=deepcopy(metadata)
        changed['seed']=71;metadata_path.write_text(json.dumps(changed),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'standard boundary'):audit.audit_trial(record)
        metadata_path.write_text(json.dumps(metadata),encoding='utf-8')
        summary_path=record/'summary.json';summary=json.loads(summary_path.read_text());summary['events']={'invented':1}
        summary_path.write_text(json.dumps(summary),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'event counts'):audit.audit_trial(record)

    def test_capacity_measurement_accepts_a_natural_elimination_boundary(self):
        from bedwars_arena.core.transactions import ChangeSet
        from bedwars_arena.runner.l2_match import L2MatchRunner
        definitions=audit.load_l2_definitions()
        world=audit.L2MatchEngine.create(definitions,seed=53,limits=audit.load_formal_l2_limits(),
            match_id='audit-terminal',preset={'beds':dict.fromkeys(('red','blue','green','yellow'),False)})
        plan=ChangeSet.from_state(world.state)
        for team in ('blue','green','yellow'):
            for index in (1,2,3):
                pid=f'{team}_{index}';player=deepcopy(world.state['players'][pid])
                player['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
                plan.players[pid]=player
        world.commit(plan)
        runner=L2MatchRunner(audit.L2MatchBoundary(world,episode_limit_ticks=3),
                             audit.make_l2_script_policies(definitions),soft_timeout_ms=10000,
                             snapshot_interval_ticks=2)
        runner.decision_step();trace=runner.trace()
        records={name:trace[name] for name in ('rounds','frames','external_inputs','snapshots')}
        capacity=audit.measure_l2_capacity(trace['final_snapshot'],records=records)
        self.assertEqual(runner.summary()['result']['reason'],'elimination')
        self.assertEqual((capacity['tick'],capacity['record_collections']['rounds']['count']),(1,1))


if __name__=='__main__':unittest.main()
