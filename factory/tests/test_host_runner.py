"""Integration checks against disposable real Git worktrees."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, call, patch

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


@unittest.skipIf(os.name == 'nt', 'POSIX runner')
class HostedAcceptanceTest(unittest.TestCase):
    def setUp(self):
        runner = self.runner = Supervisor.__new__(Supervisor)
        runner.job = 'TASK-1/demo'
        runner.network = True
        runner.browser = '/local/playwright.mjs'
        runner.folder = Path('/practice')
        runner.state = Mock(return_value=dict(stage='accepting', spec_version=1, shots_round=2))
        runner.jobcmd = Mock(return_value='Job: test')
        runner.worker = Mock()

    def test_capture_runs_the_browser_worker_with_the_complete_brief(self):
        self.runner.dispatch('env before')
        self.runner.dispatch('shots gpt-6-astra')
        self.assertEqual(self.runner.jobcmd.call_args_list,
                         [call('env', 'before', stderr=subprocess.STDOUT), call('shots-start'),
                          call('shots-check', stderr=subprocess.STDOUT)])
        self.runner.worker.assert_called_once_with(
            'factory-pr-shots', 'Job: test Playwright ES module: /local/playwright.mjs.',
            'shots gpt-6-astra', browser=True)

    def test_invalid_manifest_retries_with_feedback_then_escalates(self):
        def jobcmd(verb, *args, **kwargs):
            if verb == 'shots-check':
                raise subprocess.CalledProcessError(1, verb, output='Missing after image')
            return 'Job: test'
        self.runner.jobcmd.side_effect = jobcmd
        with self.assertRaisesRegex(ValueError, 'Missing after image'):
            self.runner.dispatch('resume shots')
        self.runner.jobcmd.assert_called_with('advance', 'needs-human', input='Missing after image')
        self.assertEqual(self.runner.worker.call_count, 2)
        for worker_call in self.runner.worker.call_args_list:
            self.assertIn('Missing after image', worker_call.args[1])

    def test_exited_worker_without_manifest_is_restarted_before_auto_waits(self):
        missing = subprocess.CalledProcessError(1, 'shots-check', output='shots.json missing')
        self.runner.jobcmd.side_effect = ['Job: test', missing, 'Job: retry', 'OK']
        self.runner.dispatch('shots gpt-6-astra')
        self.assertEqual(self.runner.jobcmd.call_args_list, [
            call('shots-start'), call('shots-check', stderr=subprocess.STDOUT),
            call('shots-start', '--again'), call('shots-check', stderr=subprocess.STDOUT)])
        self.assertEqual(self.runner.worker.call_count, 2)
        self.assertIn('Job: retry\nshots.json missing', self.runner.worker.call_args.args[1])

    def test_build_task_named_shots_still_resumes_the_builder(self):
        self.runner.state.return_value['stage'] = 'building'
        with patch.object(self.runner, 'build') as build:
            self.runner.dispatch('resume shots')
            build.assert_called_once_with('resume', 'shots')

    def test_browser_permission_checked_before_start(self):
        self.runner.network = False
        for action in ('shots gpt-6-astra', 'resume shots', 'regress'):
            with self.assertRaisesRegex(ValueError, 'worker-network'):
                self.runner.dispatch(action)
        self.runner.jobcmd.assert_not_called()
        self.runner.worker.assert_not_called()

    @patch('factory.lib.host_runner.execute')
    def test_regression_failure_defers_to_auto_but_missing_setup_stops(self, execute):
        execute.side_effect = subprocess.CalledProcessError(1, 'gate', output='REGRESS: FAIL')
        self.runner.dispatch('regress')
        self.assertEqual(execute.call_args.args[0][1:], [self.runner.job, '--regression'])
        self.runner.jobcmd.assert_not_called()
        execute.side_effect = subprocess.CalledProcessError(2, 'gate', output='Missing adapter')
        with self.assertRaises(subprocess.CalledProcessError):
            self.runner.dispatch('regress')
        self.runner.jobcmd.assert_called_once_with('advance', 'needs-human', input='Missing adapter')

    def test_bugfix_repro_does_not_require_accept_design(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.runner.state.return_value['accept_round'] = 1
            self.runner.folder = Path(tmp)
            (Path(tmp) / 'acceptance').mkdir()
            (Path(tmp) / 'acceptance/viewpoints-repro.md').touch()
            self.runner.jobcmd.return_value = tmp
            (Path(tmp) / 'result.md').touch()
            self.runner.dispatch('accept')
            self.assertIn('viewpoints-repro.md', self.runner.worker.call_args.args[1])

    def test_before_environment_refusal_requires_human_action(self):
        self.runner.jobcmd.side_effect = [subprocess.CalledProcessError(1, 'env', output='No slot'), 'OK']
        with self.assertRaises(subprocess.CalledProcessError):
            self.runner.dispatch('env before')
        self.runner.jobcmd.assert_called_with('advance', 'needs-human', input='No slot')
