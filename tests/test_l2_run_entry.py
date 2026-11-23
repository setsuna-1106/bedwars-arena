"""Exercise standard and diagnostic L2 entry, recovery and safeguards."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bedwars_arena
from bedwars_arena.agents import l2_scripts
from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner import l2_run
from bedwars_arena.runner.l2_match import L2MatchRunner


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = Path(bedwars_arena.__file__).resolve().parent.parent
TEMPORARY = ROOT / 'examples/l2-temporary-limits.json'


class L2RunEntryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='l2-run-entry-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = dict(os.environ, PYTHONPATH=str(PACKAGE_ROOT),
                        OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1')

    def command(self, output, *args):
        return [sys.executable, '-m', 'bedwars_arena', 'run-l2', '--output', str(output), *args]

    def invoke(self, output, *args):
        return subprocess.run(self.command(output, *args), cwd=ROOT, env=self.env,
                              capture_output=True, text=True, timeout=90)

    def standard_runner(self, *, preset=None):
        definitions = load_l2_definitions()
        world = L2MatchEngine.create(definitions, seed=53, limits=load_formal_l2_limits(),
                                     match_id='l2-cli-53', preset=preset)
        teams = [team['team_id'] for team in definitions.map.data['teams']]
        roles = {team: ('builder', 'defender', 'raider') for team in teams}
        policies = make_l2_script_policies(definitions, roles_by_team=roles)
        return L2MatchRunner(L2MatchBoundary(world, episode_limit_ticks=20000), policies,
                             soft_timeout_ms=10000, snapshot_interval_ticks=1)

    def test_full_diagnostic_resume_and_replay_with_registered_capacity(self):
        common = ('--diagnostic', '--episode-limit', '3', '--snapshot-every', '1',
                  '--checkpoint-every', '1', '--focus-team', 'blue', '--seat-rotation', '1')
        full, partial, resumed = (self.root / name for name in ('full', 'partial', 'resumed'))
        complete = self.invoke(full, *common)
        self.assertEqual(complete.returncode, 0, complete.stderr)
        report = json.loads(complete.stdout)
        self.assertEqual(report['state'], 'verified')
        self.assertEqual(report['replay']['checked_ticks'], 3)
        self.assertTrue(report['game']['truncated'])
        self.assertEqual((report['policy_faults'], report['replacement_packets']), (0, 0))
        metadata = json.loads((full / 'metadata.json').read_text())
        self.assertEqual(metadata['purpose'], 'diagnostic')
        self.assertEqual(metadata['limits']['purpose'], 'formal')
        stopped = self.invoke(partial, *common, '--stop-after', '1')
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(json.loads(stopped.stdout)['state'], 'stopped')
        checkpoint = partial / 'checkpoint.json'
        continued = self.invoke(resumed, *common, '--resume', str(checkpoint))
        self.assertEqual(continued.returncode, 0, continued.stderr)
        self.assertEqual(json.loads(continued.stdout)['replay']['checked_ticks'], 3)
        self.assertEqual(json.loads((resumed / 'metadata.json').read_text())['resume_sha256'],
                         sha256(checkpoint.read_bytes()).hexdigest())
        self.assertEqual(json.loads((full / 'trace/trace.json').read_text()),
                         json.loads((resumed / 'trace/trace.json').read_text()))

    def test_explicit_temporary_capacity_and_short_truncation_are_labelled(self):
        output = self.root / 'temporary'
        result = self.invoke(output, '--diagnostic', '--episode-limit', '1', '--limits', str(TEMPORARY))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((output / 'metadata.json').read_text())['limits']['purpose'], 'temporary_test')
        report = json.loads(result.stdout)
        self.assertEqual(report['state'], 'verified')
        self.assertTrue(report['game']['truncated'])
        self.assertFalse(report['game']['terminated'])

    def test_diagnostic_preset_is_bound_to_the_bytes_used(self):
        output = self.root / 'preset-run'
        preset = self.root / 'preset.json'
        content = b'{"players": {}}\n'
        preset.write_bytes(content)
        result = self.invoke(output, '--diagnostic', '--episode-limit', '1', '--preset', str(preset))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((output / 'metadata.json').read_text())['preset_sha256'], sha256(content).hexdigest())

    def test_diagnostic_preset_can_still_be_resumed(self):
        preset = self.root / 'bed-preset.json'
        preset.write_text(json.dumps({'beds': {'blue': False}}), encoding='utf-8')
        partial, resumed = self.root / 'preset-partial', self.root / 'preset-resumed'
        common = ('--diagnostic', '--episode-limit', '2', '--snapshot-every', '1')
        stopped = self.invoke(partial, *common, '--preset', str(preset), '--stop-after', '1')
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        continued = self.invoke(resumed, *common, '--resume', str(partial / 'checkpoint.json'))
        self.assertEqual(continued.returncode, 0, continued.stderr)
        report = json.loads(continued.stdout)
        self.assertEqual((report['state'], report['replay']['checked_ticks']), ('verified', 2))

    def test_multitick_decisions_resume_only_at_a_decision_boundary(self):
        common = ('--diagnostic', '--episode-limit', '5', '--decision-interval', '2',
                  '--snapshot-every', '1', '--checkpoint-every', '1')
        full, partial, resumed = (self.root / name for name in ('multi-full', 'multi-partial', 'multi-resumed'))
        first = self.invoke(full, *common)
        self.assertEqual(first.returncode, 0, first.stderr)
        stopped = self.invoke(partial, *common, '--stop-after', '2')
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(json.loads(stopped.stdout)['game']['tick'], 2)
        continued = self.invoke(resumed, *common, '--resume', str(partial / 'checkpoint.json'))
        self.assertEqual(continued.returncode, 0, continued.stderr)
        self.assertEqual(json.loads(continued.stdout)['replay']['checked_ticks'], 5)
        self.assertEqual(json.loads((full / 'trace/trace.json').read_text()),
                         json.loads((resumed / 'trace/trace.json').read_text()))

    def test_standard_entry_rejects_nonstandard_initial_configuration(self):
        with patch.object(l2_run, '_STANDARD_L2_AVAILABLE', True):
            for index, options in enumerate(({'episode_limit_ticks': 3},
                                             {'episode_limit_ticks': 20000, 'preset_path': 'preset.json'},
                                             {'episode_limit_ticks': 20000, 'profile_path': 'profile.json'})):
                output = self.root / f'future-standard-{index}'
                with self.subTest(options=options), self.assertRaises(ValueError):
                    l2_run.run_l2(output=output, **options)
                self.assertFalse(output.exists())

    def test_standard_configuration_checkpoint_resume_preserves_the_actual_prefix(self):
        full, partial, resumed = (self.root / name for name in ('standard-full', 'standard-partial',
                                                                 'standard-resumed'))
        common = {'seed': 53, 'focus_team': 'green', 'seat_rotation': 2,
                  'snapshot_every': 2, 'checkpoint_every': 2}
        with patch.object(l2_run, '_STANDARD_L2_AVAILABLE', True):
            uninterrupted, code = l2_run.run_l2(output=full, stop_after=4, **common)
            self.assertEqual((uninterrupted['state'], code, uninterrupted['game']['tick']), ('stopped', 0, 4))
            stopped, code = l2_run.run_l2(output=partial, stop_after=2, **common)
            self.assertEqual((stopped['state'], code, stopped['game']['tick']), ('stopped', 0, 2))
            continued, code = l2_run.run_l2(output=resumed, resume=partial / 'checkpoint.json',
                                             stop_after=4, **common)
            self.assertEqual((continued['state'], code, continued['game']['tick']), ('stopped', 0, 4))
        self.assertTrue(l2_run._STANDARD_L2_AVAILABLE)
        metadata = json.loads((resumed / 'metadata.json').read_text())
        self.assertEqual((metadata['purpose'], metadata['limits']['purpose'], metadata['episode_limit_ticks']),
                         ('standard', 'formal', 20000))
        self.assertEqual(metadata['roles_by_team']['green'], ['raider', 'builder', 'defender'])
        original, restored = ((path / 'checkpoint.json').read_bytes() for path in (full, resumed))
        self.assertEqual(sha256(original).digest(), sha256(restored).digest())
        checkpoint = json.loads(restored)
        self.assertEqual(checkpoint['match']['episode']['limit_ticks'], 20000)
        self.assertEqual(checkpoint['match']['world']['state']['tick'], 4)
        self.assertFalse(continued['game']['terminated'] or continued['game']['truncated'])
        self.assertTrue(all(not row['faults'] and not row['replacements']
                            for row in checkpoint['runner']['rounds']))

    def test_standard_cli_opens_and_resumes_a_bounded_prefix(self):
        full, partial, resumed = (self.root / name for name in
                                  ('cli-standard-full', 'cli-standard-partial', 'cli-standard-resumed'))
        common = ('--focus-team', 'green', '--seat-rotation', '2',
                  '--snapshot-every', '1', '--checkpoint-every', '1')
        direct = self.invoke(full, *common, '--stop-after', '3')
        first = self.invoke(partial, *common, '--stop-after', '1')
        self.assertEqual(direct.returncode, 0, direct.stderr)
        self.assertEqual(first.returncode, 0, first.stderr)
        later = self.invoke(resumed, *common, '--resume', str(partial / 'checkpoint.json'),
                            '--stop-after', '3')
        self.assertEqual(later.returncode, 0, later.stderr)
        self.assertEqual(json.loads(later.stdout)['state'], 'stopped')
        metadata = json.loads((resumed / 'metadata.json').read_text())
        self.assertEqual((metadata['purpose'], metadata['limits']['purpose'], metadata['episode_limit_ticks']),
                         ('standard', 'formal', 20000))
        self.assertEqual((full / 'checkpoint.json').read_bytes(), (resumed / 'checkpoint.json').read_bytes())

    def test_standard_resume_reconstructs_multi_tick_policy_sessions(self):
        full, partial, resumed = (self.root / name for name in ('multi-standard-full', 'multi-standard-partial',
                                                                 'multi-standard-resumed'))
        common = {'seed': 53, 'decision_interval': 2, 'snapshot_every': 2, 'checkpoint_every': 2}
        with patch.object(l2_run, '_STANDARD_L2_AVAILABLE', True):
            full_report, full_code = l2_run.run_l2(output=full, stop_after=4, **common)
            partial_report, partial_code = l2_run.run_l2(output=partial, stop_after=2, **common)
            resumed_report, resumed_code = l2_run.run_l2(output=resumed, resume=partial / 'checkpoint.json',
                                                         stop_after=4, **common)
        self.assertEqual((full_code, partial_code, resumed_code), (0, 0, 0))
        self.assertEqual((full_report['state'], partial_report['state'], resumed_report['state']),
                         ('stopped', 'stopped', 'stopped'))
        self.assertEqual((full / 'checkpoint.json').read_bytes(), (resumed / 'checkpoint.json').read_bytes())

    def test_standard_resume_rejects_a_valid_checkpoint_from_a_preset(self):
        runner = self.standard_runner(preset={'beds': {'blue': False}})
        runner.decision_step()
        checkpoint = self.root / 'preset-checkpoint.json'
        checkpoint.write_text(json.dumps(runner.checkpoint()), encoding='utf-8')
        output = self.root / 'preset-standard-resume'
        with patch.object(l2_run, '_STANDARD_L2_AVAILABLE', True):
            with self.assertRaisesRegex(ValueError, 'standard initial boundary'):
                l2_run.run_l2(output=output, resume=checkpoint, stop_after=2, snapshot_every=1)
        self.assertFalse(output.exists())

    def test_standard_resume_rejects_a_valid_checkpoint_with_external_input(self):
        runner = self.standard_runner()
        runner.decision_step()
        packet = {'protocol_version': 1, 'match_id': 'l2-cli-53', 'player_id': 'red_1',
                  'decision_round_id': 'round-0', 'observed_tick': 0, 'life_index': 1,
                  'requests': [{'request_id': 'external-test', 'kind': 'turn', 'payload': {'x': 1, 'z': 0}}]}
        runner.receive_recorded(packet, bound_player_id='red_1', bound_round_id='round-0', bound_observed_tick=0)
        checkpoint = self.root / 'external-checkpoint.json'
        checkpoint.write_text(json.dumps(runner.checkpoint()), encoding='utf-8')
        output = self.root / 'external-standard-resume'
        with patch.object(l2_run, '_STANDARD_L2_AVAILABLE', True):
            with self.assertRaisesRegex(ValueError, 'external inputs'):
                l2_run.run_l2(output=output, resume=checkpoint, stop_after=2, snapshot_every=1)
        self.assertFalse(output.exists())

    def test_standard_resume_rejects_changed_policy_session(self):
        runner = self.standard_runner()
        runner.decision_step()
        value = runner.checkpoint()
        value['sessions']['red_1']['state']['sequence'] += 100
        checkpoint = self.root / 'changed-session.json'
        checkpoint.write_text(json.dumps(value), encoding='utf-8')
        output = self.root / 'changed-session-resume'
        with patch.object(l2_scripts._Script, 'restore_session', autospec=True) as restore, \
                patch.object(l2_run, '_STANDARD_L2_AVAILABLE', True):
            with self.assertRaisesRegex(ValueError, 'policy session'):
                l2_run.run_l2(output=output, resume=checkpoint, stop_after=2, snapshot_every=1)
            restore.assert_not_called()
        self.assertFalse(output.exists())

    def test_standard_resume_rejects_different_decisions_with_same_policy_name(self):
        runner = self.standard_runner()
        runner.policies['red_1'].act = lambda _observation: [
            {'request_id': 'different-policy-action', 'kind': 'cancel', 'payload': {'channel': 'movement'}}]
        runner.decision_step()
        checkpoint = self.root / 'different-actions.json'
        checkpoint.write_text(json.dumps(runner.checkpoint()), encoding='utf-8')
        output = self.root / 'different-actions-resume'
        with patch.object(l2_run, '_STANDARD_L2_AVAILABLE', True):
            with self.assertRaisesRegex(ValueError, 'policy decisions'):
                l2_run.run_l2(output=output, resume=checkpoint, stop_after=2, snapshot_every=1)
        self.assertFalse(output.exists())

    def test_controlled_natural_winner_is_exported_and_fully_replayed(self):
        # The prepared state is deliberately controlled, not a standard opening.
        # Only this test injects the controlled state into entry preparation.
        definitions = load_l2_definitions()
        limits = load_formal_l2_limits()
        teams = ('red', 'blue', 'green', 'yellow')
        world = L2MatchEngine.create(definitions, seed=53, limits=limits, match_id='l2-cli-53',
                                     preset={'beds': {team: False for team in teams}})
        plan = ChangeSet.from_state(world.state)
        for team in ('blue', 'green', 'yellow'):
            for slot in (1, 2, 3):
                pid = f'{team}_{slot}'
                player = deepcopy(world.state['players'][pid])
                player['life'] = {'kind': 'eliminated', 'eliminated_at': 0, 'reason': 'final_death'}
                plan.players[pid] = player
        world.commit(plan)
        roles = {team: ('builder', 'defender', 'raider') for team in teams}
        policies = make_l2_script_policies(definitions, roles_by_team=roles)
        runner = L2MatchRunner(L2MatchBoundary(world, episode_limit_ticks=20000), policies,
                               soft_timeout_ms=10000, snapshot_interval_ticks=1)
        output = self.root / 'controlled-natural'
        prepared = (output, definitions, limits, roles, runner, None, None)
        with patch.object(l2_run, '_prepare', return_value=prepared):
            report, code = l2_run.run_l2(output=output, snapshot_every=1)
        self.assertTrue(l2_run._STANDARD_L2_AVAILABLE)
        self.assertEqual((code, report['state']), (0, 'verified'))
        self.assertEqual((report['game']['terminated'], report['game']['truncated'], report['game']['tick']),
                         (True, False, 1))
        self.assertEqual((report['game']['result']['winner_team_id'], report['game']['result']['reason']),
                         ('red', 'elimination'))
        self.assertEqual((report['replay']['verified_from_tick'], report['replay']['final_tick'],
                          report['replay']['checked_ticks']), (0, 1, 1))
        self.assertEqual((report['policy_faults'], report['replacement_packets'],
                          report['startup_errors'], report['end_errors']), (0, 0, 0, 0))
        self.assertEqual(report['trace_sha256'], sha256((output / 'trace/trace.json').read_bytes()).hexdigest())

    def test_invalid_runs_do_not_create_outputs(self):
        for index, args in enumerate((('--episode-limit', '3'), ('--diagnostic', '--episode-limit', '9'),
                                      ('--diagnostic', '--seed', '-1'),
                                      ('--diagnostic', '--seat-rotation', '1'),
                                      ('--diagnostic', '--focus-team', 'unknown'),
                                      ('--diagnostic', '--episode-limit', '3', '--decision-interval', '2',
                                       '--stop-after', '1'))):
            output = self.root / f'bad-{index}'
            with self.subTest(args=args):
                result = self.invoke(output, *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(output.exists())
        output = self.root / 'existing'
        output.mkdir()
        sentinel = output / 'sentinel.txt'
        sentinel.write_text('keep', encoding='utf-8')
        result = self.invoke(output, '--diagnostic', '--episode-limit', '1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(sentinel.read_text(), 'keep')

    def test_incompatible_or_corrupt_checkpoint_is_rejected_before_output(self):
        partial = self.root / 'partial'
        common = ('--diagnostic', '--episode-limit', '3', '--snapshot-every', '1', '--checkpoint-every', '1')
        stopped = self.invoke(partial, *common, '--stop-after', '1')
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        checkpoint = partial / 'checkpoint.json'
        for index, extra in enumerate((('--seed', '54'), ('--focus-team', 'blue', '--seat-rotation', '1'),
                                       ('--soft-timeout-ms', '9999'), ('--decision-interval', '2'))):
            output = self.root / f'mismatch-{index}'
            result = self.invoke(output, *common, *extra, '--resume', str(checkpoint))
            self.assertNotEqual(result.returncode, 0, result.stderr)
            self.assertFalse(output.exists())
        data = json.loads(checkpoint.read_text())
        data['runner']['frames'][0]['match_sha256'] = '0' * 64
        corrupt = self.root / 'corrupt.json'
        corrupt.write_text(json.dumps(data), encoding='utf-8')
        output = self.root / 'corrupt-output'
        result = self.invoke(output, *common, '--resume', str(corrupt))
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertFalse(output.exists())

    @unittest.skipUnless(os.name == 'posix', 'POSIX process signals required')
    def test_sigterm_saves_boundary_and_can_resume(self):
        if not hasattr(signal, 'SIGTERM'):
            self.skipTest('SIGTERM unavailable')
        output, resumed = self.root / 'interrupted', self.root / 'resumed'
        common = ('--diagnostic', '--episode-limit', '8', '--snapshot-every', '1', '--checkpoint-every', '1')
        proc = subprocess.Popen(self.command(output, *common, '--progress-every', '1'), cwd=ROOT, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            line = proc.stderr.readline()
            self.assertTrue(line.startswith('L2 tick '), line)
            proc.send_signal(signal.SIGTERM)
            stdout, stderr = proc.communicate(timeout=90)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        self.assertEqual(proc.returncode, 128 + signal.SIGTERM, stderr)
        stopped = json.loads(stdout)
        self.assertEqual(stopped['state'], 'interrupted')
        self.assertGreaterEqual(stopped['game']['tick'], 1)
        self.assertLess(stopped['game']['tick'], 8)
        checkpoint = output / 'checkpoint.json'
        self.assertEqual(stopped['checkpoint']['sha256'], sha256(checkpoint.read_bytes()).hexdigest())
        continued = self.invoke(resumed, *common, '--resume', str(checkpoint))
        self.assertEqual(continued.returncode, 0, continued.stderr)
        self.assertEqual(json.loads(continued.stdout)['replay']['checked_ticks'], 8)

    def test_replay_failure_and_incomplete_replay_keep_trace(self):
        for name, fake in (('failed', ValueError('synthetic mismatch')),
                           ('incomplete', {'verified_from_tick': 0, 'final_tick': 1, 'checked_ticks': 0,
                                           'terminated': False, 'truncated': True})):
            output = self.root / name
            with self.subTest(name=name), patch.object(l2_run, 'verify_trace', side_effect=fake if isinstance(fake, Exception) else None,
                                                       return_value=None if isinstance(fake, Exception) else fake):
                report, code = l2_run.run_l2(output=output, diagnostic=True, episode_limit_ticks=1)
            self.assertEqual(code, 1)
            self.assertEqual(report['state'], 'replay_failed')
            self.assertTrue((output / 'trace/trace.json').is_file())
            self.assertEqual(json.loads((output / 'summary.json').read_text())['replay_error'], report['replay_error'])

    @unittest.skipUnless(os.name == 'posix', 'POSIX process signals required')
    def test_signal_during_replay_preserves_trace_and_does_not_claim_success(self):
        output = self.root / 'replay-interrupted'
        def interrupt_replay(_trace, _definitions, *, on_frame_verified):
            os.kill(os.getpid(), signal.SIGINT)
            on_frame_verified(1, 1)
        with patch.object(l2_run, 'verify_trace', side_effect=interrupt_replay):
            report, code = l2_run.run_l2(output=output, diagnostic=True, episode_limit_ticks=1)
        self.assertEqual(code, 128 + signal.SIGINT)
        self.assertEqual(report['state'], 'replay_interrupted')
        self.assertTrue((output / 'trace/trace.json').is_file())
        replay = subprocess.run([sys.executable, '-m', 'bedwars_arena', 'replay-l2', str(output / 'trace'), '--json'],
                                cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=90)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(replay.stdout)['checked_ticks'], 1)

    def test_policy_fault_does_not_claim_success(self):
        output = self.root / 'policy-fault'
        factory = l2_run.make_l2_script_policies
        def with_fault(definitions, *, roles_by_team):
            policies = factory(definitions, roles_by_team=roles_by_team)
            def fail(_observation):
                raise RuntimeError('synthetic policy failure')
            policies['red_1'].act = fail
            return policies
        with patch.object(l2_run, 'make_l2_script_policies', side_effect=with_fault):
            report, code = l2_run.run_l2(output=output, diagnostic=True, episode_limit_ticks=1)
        self.assertEqual(code, 1)
        self.assertEqual(report['state'], 'failed')
        self.assertGreater(report['policy_faults'], 0)
        self.assertEqual(report['replay']['checked_ticks'], 1)

    def test_schedule_fault_preserves_the_active_checkpoint_or_terminal_trace(self):
        definitions = SimpleNamespace(hashes={}, profile=SimpleNamespace(data={'schedule': {'game_end_tick': 18000}}))

        class FakeRunner:
            identities = {}
            def __init__(self, terminal):
                self.terminal, self.terminated, self.truncated, self.failure = terminal, False, False, None
                self.tick = 17999
            def summary(self):
                return {'start_tick': 0, 'tick': self.tick, 'terminated': self.terminated,
                        'truncated': self.truncated, 'failure': self.failure}
            def decision_step(self):
                self.tick = 18001 if self.terminal else 18000
                self.terminated = self.terminal
            def checkpoint(self):
                if self.terminated:
                    raise AssertionError('Terminal runners cannot be checkpointed')
                return {'tick': self.tick}
            def write_trace(self, target):
                target.mkdir()
                (target / 'trace.json').write_text('{"diagnostic":true}\n')
                return target

        for terminal in (False, True):
            output = self.root / f'schedule-{terminal}'
            runner = FakeRunner(terminal)
            prepared = (output, definitions, {}, {}, runner, None, None)
            with self.subTest(terminal=terminal), patch.object(l2_run, '_prepare', return_value=prepared):
                report, code = l2_run.run_l2(output=output)
            self.assertEqual((report['state'], code), ('schedule_fault', 1))
            if terminal:
                trace = output / 'trace/trace.json'
                self.assertTrue(trace.is_file())
                self.assertEqual(report['trace_sha256'], sha256(trace.read_bytes()).hexdigest())
            else:
                checkpoint = output / 'checkpoint.json'
                self.assertTrue(checkpoint.is_file())
                self.assertEqual(json.loads(checkpoint.read_text())['tick'], 18000)


if __name__ == '__main__':
    unittest.main()
