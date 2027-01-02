"""Execute the real Mac wrapper in a clean master fixture; mock external stages."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


MOCK_PIPELINE = '''#!/usr/bin/env python
import json, os, pathlib, sys
root = pathlib.Path.cwd()
if os.environ.get('TOOLCHAIN') != str(root / '.toolchain'):
    sys.exit(8)
if pathlib.Path(sys.executable).resolve() != (root / '.toolchain/bin/python').resolve():
    sys.exit(9)
args = sys.argv[1:]
calls = root / 'calls.json'
prior = json.loads(calls.read_text()) if calls.exists() else []
prior.append(args)
calls.write_text(json.dumps(prior))
if args[:1] == ['--fresh-job']:
    job = args[1]
    if os.environ.get('MOCK_BEFORE_JOB') == '1':
        sys.exit(17)
    path = root / 'jobs' / job
    sys.path.insert(0, str(root / 'scripts/core'))
    from jobs import acquire, recover_private_job
    lock = acquire()
    if not recover_private_job(path):
        path.mkdir(parents=True)
    print('JOB_CREATED: ' + job, flush=True)
    if os.environ.get('MOCK_BEFORE_EXPORT') == '1':
        sys.exit(17)
    (path / 'studio').mkdir()
    (path / 'studio/manifest.json').write_text(json.dumps({'job': job, 'privacy': 'private'}))
    sys.exit(0)
if args[:1] == ['--resume']:
    job = args[1]
    ledger = root / 'state' / 'mock-upload.json'
    state = json.loads(ledger.read_text()) if ledger.exists() else {}
    if job not in state:
        state[job] = 'pending'
        ledger.write_text(json.dumps(state))
        insert = root / 'insert-count'
        insert.write_text(str(int(insert.read_text()) + 1 if insert.exists() else 1))
        if os.environ.get('MOCK_PENDING') == '1':
            sys.exit(17)
        state[job] = 'confirmed'
        ledger.write_text(json.dumps(state))
    elif state[job] == 'pending':
        sys.exit(17)
    print('private insert confirmed or already recorded')
    sys.exit(0)
sys.exit(2)
'''


class PrivateFreshLauncher(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir='.')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for dirname in ('scripts/core', 'scripts/release', '.git', '.toolchain/bin', 'state',
                        '.local/bin', '.nvm/versions/node/v20.19.3/bin'):
            (self.root / dirname).mkdir(parents=True, exist_ok=True)
        for name in ('private_fresh_test.sh', 'core/private_trial_state.py',
                     'toolchain.sh', 'command_path.sh', 'core/jobs.py', 'core/prepared_inputs.py'):
            shutil.copy(Path('scripts') / name, self.root / 'scripts' / name)
        (self.root / '.toolchain/bin/python').symlink_to(sys.executable)
        (self.root / '.toolchain/bin/git').write_text('#!/bin/sh\ncase "$1" in branch) echo master;; diff) exit 0;; *) exit 2;; esac\n')
        (self.root / '.toolchain/bin/git').chmod(0o700)
        for path in (self.root / '.local/bin/claude',
                     self.root / '.nvm/versions/node/v20.19.3/bin/codex'):
            path.write_text('#!/bin/sh\nexit 0\n')
            path.chmod(0o700)
        launcher = self.root / 'run_pipeline.sh'
        launcher.write_text(MOCK_PIPELINE)
        launcher.chmod(0o700)
        (self.root / 'scripts/release/studio.py').write_text('''import json\ndef verify(bundle, info):\n    if json.loads((bundle / 'manifest.json').read_text()) != info: raise ValueError('changed')\n''')
        (self.root / 'scripts/release/export_checks.py').write_text('''from pathlib import Path\nimport os\ndef check_export(job, info):\n    if os.getenv('MOCK_FAIL_CHECK') == '1': raise ValueError('media check failed')\n    count = Path('check-count')\n    count.write_text(str(int(count.read_text()) + 1 if count.exists() else 1))\n''')

    def run_trial(self, **extra):
        env = {**os.environ, 'PATH': '/opt/homebrew/bin:/usr/bin:/bin',
               'HOME': str(self.root), **extra}
        return subprocess.run(['/bin/bash', 'scripts/private_fresh_test.sh'], cwd=self.root,
                              env=env, capture_output=True, text=True, timeout=20)

    def identity(self):
        return json.loads((self.root / 'state/private-test.json').read_text())['job']

    def test_master_resolver_stays_inside_project(self):
        result = subprocess.run(['/bin/bash', '-c',
            'PROJECT_DIR="$PWD"; unset TOOLCHAIN; source scripts/toolchain.sh; printf "%s" "$TOOLCHAIN"'],
            cwd=self.root, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout, str(self.root / '.toolchain'))

    def test_project_tools_precede_owner_cli_locations(self):
        result = subprocess.run(['/bin/bash', '-c',
            'PROJECT_DIR="$PWD"; source scripts/toolchain.sh; '
            'source scripts/command_path.sh; '
            'printf "%s\n%s\n%s\n" "$PATH" "$(command -v claude)" "$(command -v codex)"'],
            cwd=self.root, env={**os.environ, 'HOME': str(self.root),
                                'PATH': '/opt/homebrew/bin:/usr/bin:/bin'},
            capture_output=True, text=True, check=True)
        path, claude, codex = result.stdout.splitlines()
        self.assertTrue(path.startswith(str(self.root / '.toolchain/bin') + ':'))
        self.assertNotIn('/opt/homebrew', path)
        self.assertEqual(claude, str(self.root / '.local/bin/claude'))
        self.assertEqual(codex, str(self.root / '.nvm/versions/node/v20.19.3/bin/codex'))

    def test_missing_cli_fails_before_persisting_identity(self):
        (self.root / '.nvm/versions/node/v20.19.3/bin/codex').unlink()
        result = self.run_trial()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('codex CLI missing', result.stderr)
        self.assertFalse((self.root / 'state/private-test.json').exists())
        self.assertFalse((self.root / 'calls.json').exists())

    def test_success_and_rerun_use_one_job_and_insert(self):
        first = self.run_trial()
        self.assertEqual(first.returncode, 0, first.stderr)
        job = self.identity()
        self.assertIn('PRIVATE_TEST_JOB=' + job, first.stdout)
        second = self.run_trial()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.identity(), job)
        self.assertEqual((self.root / 'insert-count').read_text(), '1')
        self.assertEqual((self.root / 'check-count').read_text(), '2')
        self.assertEqual([c[0] for c in json.loads((self.root / 'calls.json').read_text())],
                         ['--fresh-job', '--resume', '--resume'])

    def test_interrupted_before_export_archives_and_reuses_identity(self):
        first = self.run_trial(MOCK_BEFORE_EXPORT='1')
        self.assertNotEqual(first.returncode, 0)
        job = self.identity()
        (self.root / 'jobs' / job / 'trending.json').write_text('[]')
        second = self.run_trial()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.identity(), job)
        archive, = (self.root / 'state/abandoned').glob(f'{job}-interrupted-*Z')
        self.assertEqual((archive / 'trending.json').read_text(), '[]')
        self.assertEqual((self.root / 'insert-count').read_text(), '1')

    def test_interrupted_before_creation_retries_same_identity(self):
        self.assertNotEqual(self.run_trial(MOCK_BEFORE_JOB='1').returncode, 0)
        job = self.identity()
        self.assertEqual(self.run_trial().returncode, 0)
        self.assertEqual(self.identity(), job)
        calls = json.loads((self.root / 'calls.json').read_text())
        self.assertEqual(calls[:2], [['--fresh-job', job, '--recover-private-job']] * 2)
        self.assertEqual((self.root / 'insert-count').read_text(), '1')

    def test_pending_insert_retry_never_inserts_twice(self):
        first = self.run_trial(MOCK_PENDING='1')
        self.assertNotEqual(first.returncode, 0)
        job = self.identity()
        second = self.run_trial()
        self.assertNotEqual(second.returncode, 0)
        self.assertEqual(self.identity(), job)
        self.assertEqual((self.root / 'insert-count').read_text(), '1')
        self.assertEqual(json.loads((self.root / 'calls.json').read_text())[-1], ['--resume', job])

    def test_failed_exact_export_check_prevents_insert(self):
        self.assertNotEqual(self.run_trial(MOCK_FAIL_CHECK='1').returncode, 0)
        job = self.identity()
        self.assertFalse((self.root / 'insert-count').exists())
        self.assertEqual(self.run_trial().returncode, 0)
        self.assertEqual(self.identity(), job)
        self.assertEqual((self.root / 'insert-count').read_text(), '1')


if __name__ == '__main__':
    unittest.main()
