"""Integration checks against disposable real Git worktrees."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if os.name != 'nt':
    from factory.lib.host_runner import commit_task, git, verify_checkout, Supervisor


@unittest.skipIf(os.name == 'nt', 'POSIX runner')
class HostedGitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.repo = base/'repo'
        self.repo.mkdir()
        self.path = base/'task'
        git(self.repo, 'init', '-q')
        git(self.repo, 'config', 'user.email', 'test@example.invalid')
        git(self.repo, 'config', 'user.name', 'Fixture')
        git(self.repo, 'commit', '-qm', 'base', '--allow-empty')
        git(self.repo, 'worktree', 'add', '-qb', 'feature/demo', str(self.path))
        self.task = dict(branch='feature/demo', owned=['src/*'], ticket='TASK-1', plan='plan.md', round=1)
        self.head = verify_checkout(self.path, self.repo, self.task['branch'])
        (self.path/'src').mkdir()
        (self.path/'src/a file').write_text('demo\n')
        tool = base/'gitleaks'
        tool.write_text('#!/bin/sh\nexit "${TEST_SCAN_EXIT:-0}"\n')
        tool.chmod(0o755)
        env = patch.dict(os.environ, PATH=str(base)+os.pathsep+os.environ['PATH'])
        env.start()
        self.addCleanup(env.stop)

    def commit(self):
        return commit_task(self.path, self.repo, self.task, ['src/private/*'], self.head)

    def test_only_feature_branch_changes(self):
        self.assertNotEqual(self.commit(), self.head)
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD').strip(), self.head)
        self.assertEqual(git(self.path, 'status', '--porcelain'), '')

    def test_scan_failure_prevents_commit(self):
        with patch.dict(os.environ, TEST_SCAN_EXIT='1'), self.assertRaises(subprocess.CalledProcessError):
            self.commit()
        self.assertEqual(git(self.path, 'rev-parse', 'HEAD').strip(), self.head)

    def test_unrelated_or_protected_changes_are_not_staged(self):
        for name in ('unrelated', 'src/private/key'):
            p = self.path/name
            p.parent.mkdir(exist_ok=True)
            p.write_text('example\n')
            with self.assertRaises(ValueError):
                self.commit()
            self.assertFalse(git(self.path, 'diff', '--cached', '--name-only'))
            p.unlink()

    def test_preexisting_index_rejected(self):
        git(self.path, 'add', 'src')
        with self.assertRaises(ValueError):
            self.commit()

    def test_non_practice_job_refused(self):
        runner = Supervisor.__new__(Supervisor)
        runner.folder = self.path
        runner.job = 'TASK-1/demo'
        (self.path/'job.json').write_text('{"id":"TASK-1/demo","practice":false}')
        with self.assertRaises(ValueError):
            runner.state()
