"""A wall budget is explicit, cumulative and conservative after interruptions."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('l2_matrix_budget', ROOT / 'examples' / 'l2-matrix-budget.py')
budget = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(budget)


class L2MatrixBudgetTests(unittest.TestCase):
    def make_ledger(self, root, seconds):
        plan = root / 'plan'
        budget.matrix.prepare(plan, (53, 71))
        ledger = root / 'budget.json'
        with patch.object(budget.subprocess, 'Popen', side_effect=AssertionError('unexpected process')):
            budget.create_ledger(ledger, plan, seconds)
        return plan, ledger

    def test_explicit_plan_binding_invalid_budgets_and_no_game_at_creation(self):
        with tempfile.TemporaryDirectory(prefix='l2-budget-') as directory:
            root = Path(directory)
            plan, ledger = self.make_ledger(root, 20)
            value = budget.read_ledger(ledger)
            self.assertEqual(value['consumed_seconds'], 0)
            self.assertEqual(value['attempts'], [])
            self.assertEqual(budget.validated_budget_plan(value), plan.resolve())
            moved = root / 'copied-plan'
            shutil.copytree(plan, moved)
            self.assertEqual(budget.validated_budget_plan(value, moved), moved.resolve())
            (moved / 'matrix-plan.json').write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'does not match'):
                budget.validated_budget_plan(value, moved)
            with self.assertRaises(FileExistsError):
                budget.create_ledger(ledger, plan, 30)
            for seconds in (0, -1, math.inf, math.nan, True):
                with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                    budget.create_ledger(root / 'invalid.json', plan, seconds)
            self.assertFalse((root / 'invalid.json').exists())

    def test_real_short_diagnostic_is_charged_and_replayed(self):
        with tempfile.TemporaryDirectory(prefix='l2-budget-game-') as directory:
            root = Path(directory)
            _, ledger = self.make_ledger(root, 30)
            output = root / 'diagnostic'
            command = [sys.executable, str(ROOT / 'examples' / 'l2-standard-trial.py'),
                       '--limits', str(ROOT / 'examples' / 'l2-temporary-limits-high-work.json'),
                       '--output', str(output), '--episode-limit', '3', '--snapshot-every', '2',
                       '--checkpoint-every', '1', '--progress-every', '1']
            with patch.dict(os.environ, {'OPENBLAS_NUM_THREADS': '1'}), redirect_stdout(io.StringIO()):
                code = budget.supervise(ledger, command, {'kind': 'diagnostic'})
            self.assertEqual(code, 0)
            game = json.loads((output / 'summary.json').read_text())
            self.assertTrue(game['game']['truncated'])
            self.assertEqual(game['replay']['checked_ticks'], 3)
            value = budget.read_ledger(ledger)
            self.assertIsNone(value['in_flight'])
            self.assertGreater(value['consumed_seconds'], 0)
            self.assertEqual(len(value['attempts']), 1)
            self.assertEqual(value['attempts'][0]['reason'], 'completed')
            self.assertEqual(value['consumed_seconds'], value['attempts'][0]['elapsed_seconds'])

    def test_cli_routes_one_case_and_one_recovery_without_automatic_batches(self):
        with tempfile.TemporaryDirectory(prefix='l2-budget-cli-') as directory:
            root = Path(directory)
            _, ledger = self.make_ledger(root, 20)
            output = root / 'case'
            with patch.object(budget, 'supervise', return_value=0) as supervisor:
                self.assertEqual(budget.main(['case', str(ledger), 's53-blue-r1', '--output', str(output)]), 0)
                _, command, operation = supervisor.call_args.args
                self.assertEqual(command[command.index('--episode-limit') + 1], '20000')
                self.assertEqual(operation['case'], 's53-blue-r1')
                self.assertFalse(output.exists())
                supervisor.reset_mock()
                self.assertEqual(budget.main(['recover', str(ledger), 's53-blue-r1', str(output)]), 0)
                _, command, operation = supervisor.call_args.args
                self.assertIn('l2-standard-matrix-recover.py', command[2])
                self.assertEqual(operation['kind'], 'recover')
                self.assertEqual(supervisor.call_count, 1)

    def test_timeout_stops_process_and_exhausted_budget_cannot_restart(self):
        with tempfile.TemporaryDirectory(prefix='l2-budget-timeout-') as directory:
            root = Path(directory)
            _, ledger = self.make_ledger(root, 1.0)
            sleeper = [sys.executable, '-c', 'import time; time.sleep(30)']
            with redirect_stdout(io.StringIO()):
                self.assertEqual(budget.supervise(ledger, [sys.executable, '-c', 'pass'], {'kind': 'first'}), 0)
                code = budget.supervise(ledger, sleeper, {'kind': 'test'})
            self.assertEqual(code, 124)
            value = budget.read_ledger(ledger)
            self.assertIsNone(value['in_flight'])
            self.assertGreaterEqual(value['consumed_seconds'], 1.0)
            self.assertEqual([item['reason'] for item in value['attempts']], ['completed', 'budget_exhausted'])
            self.assertEqual(value['consumed_seconds'], sum(item['elapsed_seconds'] for item in value['attempts']))
            with patch.object(budget.subprocess, 'Popen', side_effect=AssertionError('must not restart')):
                with self.assertRaisesRegex(ValueError, 'exhausted'):
                    budget.supervise(ledger, sleeper, {'kind': 'test'})

    def test_unresolved_operation_and_invalid_ledger_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix='l2-budget-unknown-') as directory:
            root = Path(directory)
            _, ledger = self.make_ledger(root, 10)
            value = budget.read_ledger(ledger)
            value['in_flight'] = {'child_pid': 123, 'operation': {'kind': 'case'}}
            budget.write_json(ledger, value)
            with patch.object(budget.subprocess, 'Popen', side_effect=AssertionError('must not start')):
                with self.assertRaisesRegex(ValueError, 'in-flight'):
                    budget.supervise(ledger, [sys.executable, '-c', 'pass'], {'kind': 'test'})
            value['consumed_seconds'] = -1
            budget.write_json(ledger, value)
            with self.assertRaisesRegex(ValueError, 'consumed'):
                budget.read_ledger(ledger)

    def test_failed_termination_keeps_an_unresolved_marker(self):
        with tempfile.TemporaryDirectory(prefix='l2-budget-kill-') as directory:
            root = Path(directory)
            _, ledger = self.make_ledger(root, 10)
            process = Mock(pid=123)
            process.poll.return_value = None
            with patch.object(budget.subprocess, 'Popen', return_value=process), \
                    patch.object(budget, 'wait_with_budget', side_effect=subprocess.TimeoutExpired('test', 10)), \
                    patch.object(budget, 'stop_group', side_effect=OSError('termination failed')):
                with self.assertRaisesRegex(OSError, 'termination failed'):
                    budget.supervise(ledger, ['unused'], {'kind': 'test'})
            value = budget.read_ledger(ledger)
            self.assertTrue(value['in_flight']['termination_unconfirmed'])
            self.assertEqual(value['in_flight']['child_pid'], 123)
            self.assertEqual(value['attempts'][-1]['reason'], 'termination_unconfirmed')
            with self.assertRaisesRegex(ValueError, 'in-flight'):
                budget.supervise(ledger, ['unused'], {'kind': 'test'})

    def test_wall_clock_sleep_or_jump_cannot_silently_extend_budget(self):
        with patch.object(budget.time, 'monotonic', return_value=105), \
                patch.object(budget.time, 'time', return_value=1015):
            self.assertEqual(budget.elapsed_seconds(100, 1000), 15)
        with patch.object(budget.time, 'monotonic', return_value=105), \
                patch.object(budget.time, 'time', return_value=900):
            self.assertEqual(budget.elapsed_seconds(100, 1000), 5)
        process = Mock(args=['fake'])
        process.poll.return_value = None
        process.wait.side_effect = subprocess.TimeoutExpired('fake', 1)
        with patch.object(budget, 'elapsed_seconds', side_effect=[0.1, 20]), \
                self.assertRaises(subprocess.TimeoutExpired):
            budget.wait_with_budget(process, 10, 0, 0)
        process.wait.assert_called_once_with(timeout=1.0)

    def test_sigterm_stops_the_supervised_process_and_records_interruption(self):
        with tempfile.TemporaryDirectory(prefix='l2-budget-signal-') as directory:
            root = Path(directory)
            _, ledger = self.make_ledger(root, 20)
            helper = root / 'helper.py'
            helper.write_text(
                "import importlib.util, sys\n"
                "spec = importlib.util.spec_from_file_location('budget_test', sys.argv[2])\n"
                "module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)\n"
                "raise SystemExit(module.supervise(sys.argv[1], "
                "[sys.executable, '-c', 'import time; time.sleep(30)'], {'kind': 'signal-test'}))\n",
                encoding='utf-8')
            supervisor = subprocess.Popen([sys.executable, str(helper), str(ledger), str(SPEC.origin)],
                                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                          start_new_session=True)
            child_pid = None
            child_stopped = False
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    state = budget.read_ledger(ledger)
                    child_pid = (state['in_flight'] or {}).get('child_pid')
                    if child_pid is not None:
                        break
                    if supervisor.poll() is not None:
                        self.fail(f'Supervisor exited early: {supervisor.stderr.read().decode()}')
                    time.sleep(0.05)
                self.assertIsNotNone(child_pid)
                os.kill(supervisor.pid, signal.SIGTERM)
                self.assertEqual(supervisor.wait(timeout=10), 130)
                state = budget.read_ledger(ledger)
                self.assertIsNone(state['in_flight'])
                self.assertEqual(state['attempts'][-1]['reason'], 'interrupted')
                with self.assertRaises(ProcessLookupError):
                    os.kill(child_pid, 0)
                child_stopped = True
            finally:
                if supervisor.poll() is None:
                    os.killpg(supervisor.pid, signal.SIGKILL)
                    supervisor.wait()
                if child_pid is not None and not child_stopped:
                    try:
                        os.killpg(child_pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                supervisor.stderr.close()


if __name__ == '__main__':
    unittest.main()
