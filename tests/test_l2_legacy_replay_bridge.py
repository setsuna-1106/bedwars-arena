"""Replay a record through an explicitly selected, different runtime."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv

import bedwars_arena
from bedwars_arena.core.world_state import runtime_info


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = Path(bedwars_arena.__file__).resolve().parent


class LegacyReplayBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='l2-legacy-replay-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        legacy_env = cls.root / 'legacy-env'
        venv.EnvBuilder(with_pip=False).create(legacy_env)
        cls.python = legacy_env / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        cls.env = dict(os.environ, PYTHONPATH=str(PACKAGE.parent), PYTHONNOUSERSITE='1',
                       OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1')
        purelib = Path(cls.run_ok([cls.python, '-I', '-c',
                                  'import sysconfig; print(sysconfig.get_paths()["purelib"])']).strip()).resolve()
        if legacy_env.resolve() not in purelib.parents:
            raise ValueError('The temporary Python does not own its package directory')
        legacy_package = purelib / 'bedwars_arena'
        shutil.copytree(PACKAGE, legacy_package,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))
        cli = legacy_package / 'cli.py'
        cli.write_bytes(cli.read_bytes() + b'\n# synthetic older runtime for compatibility test\n')
        code = ('import json; from bedwars_arena.core.world_state import runtime_info; '
                'print(json.dumps(runtime_info()))')
        legacy = json.loads(cls.run_ok([cls.python, '-I', '-c', code]))
        if legacy['code_sha256'] == runtime_info()['code_sha256']:
            raise ValueError('Synthetic older runtime did not acquire a distinct identity')
        output = cls.root / 'legacy-short'
        cls.run_ok([cls.python, '-I', '-m', 'bedwars_arena', 'run-l2', '--diagnostic',
                    '--output', output, '--episode-limit', '2', '--snapshot-every', '1'])
        cls.trace = output / 'trace'
        if json.loads((cls.trace / 'trace.json').read_text())['runtime'] != legacy:
            raise ValueError('Short record was not produced by the selected legacy runtime')

    @classmethod
    def run_ok(cls, command):
        result = subprocess.run([str(x) for x in command], cwd=ROOT, env=cls.env,
                                capture_output=True, text=True, timeout=90)
        if result.returncode:
            raise RuntimeError(f'Command failed: {result.stderr}')
        return result.stdout

    def candidate(self, record, *args):
        return subprocess.run([sys.executable, '-m', 'bedwars_arena', 'replay-l2', str(record), *map(str, args)],
                              cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=90)

    def test_legacy_trace_requires_and_accepts_the_explicit_matching_runtime(self):
        local = self.candidate(self.trace, '--json')
        self.assertNotEqual(local.returncode, 0)
        delegated = self.candidate(self.trace, '--runtime-python', self.python, '--json')
        self.assertEqual(delegated.returncode, 0, delegated.stderr)
        direct = json.loads(self.run_ok([self.python, '-I', '-m', 'bedwars_arena', 'replay-l2', self.trace, '--json']))
        self.assertEqual(json.loads(delegated.stdout), direct)
        self.assertEqual((direct['verified_from_tick'], direct['checked_ticks']), (0, 2))

    def test_suffix_and_html_use_the_selected_runtime(self):
        html = self.root / 'legacy-viewer.html'
        result = self.candidate(self.trace, '--runtime-python', self.python, '--from-tick', '1',
                                '--html', html, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report['verified_from_tick'], report['checked_ticks']), (1, 1))
        self.assertEqual(report['html_verified_from_tick'], 0)
        self.assertTrue(html.is_file())
        self.assertGreater(html.stat().st_size, 0)

    def test_corrupted_or_incompatible_trace_never_exports_html(self):
        original = json.loads((self.trace / 'trace.json').read_text())
        for mode in ('boundary', 'runtime'):
            record = self.root / f'tampered-{mode}'
            record.mkdir()
            data = json.loads(json.dumps(original))
            if mode == 'boundary': data['frames'][0]['match_sha256'] = '0' * 64
            else: data['runtime']['code_sha256'] = '0' * 64
            (record / 'trace.json').write_text(json.dumps(data), encoding='utf-8')
            html = self.root / f'tampered-{mode}.html'
            with self.subTest(mode=mode):
                result = self.candidate(record, '--runtime-python', self.python, '--html', html, '--json')
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(html.exists())

    def test_existing_html_and_invalid_interpreter_are_safe(self):
        html = self.root / 'existing.html'
        html.write_text('keep', encoding='utf-8')
        result = self.candidate(self.trace, '--runtime-python', self.python, '--html', html)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(html.read_text(), 'keep')
        result = self.candidate(self.trace, '--runtime-python', self.root / 'missing-python')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('L2 重放失败', result.stderr)


if __name__ == '__main__':
    unittest.main()
