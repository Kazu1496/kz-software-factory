import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from factory.job import Store, WorkflowError


class JobTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'jobs')
        self.plan = self.root / 'plan.md'
        self.plan.write_text('Show a greeting. Verify the output.', encoding='utf-8')
        self.head = patch('factory.job.head', return_value='commit-a').start()
        self.addCleanup(patch.stopall)
        self.store.create('sample', self.root, self.plan)

    def stage(self):
        return self.store.load(self.store.directory('sample'))['stage']

    def ready(self):
        self.store.advance('sample')
        self.store.advance('sample')
        self.store.check('sample', [sys.executable, '-c', 'print("ok")'])
        self.store.advance('sample')

    def report(self, role):
        p = self.root / f'{role}.md'
        marker = 'VERDICT: PASS' if role == 'review' else 'DECISION: APPROVE'
        p.write_text(marker + '\nChecked the agreed greeting and test output.\n', encoding='utf-8')
        self.store.attest('sample', role, p)

    def test_full_flow(self):
        self.ready()
        self.report('review')
        self.store.advance('sample')
        self.report('approval')
        self.store.advance('sample')
        self.assertEqual(self.stage(), 'done')

    def test_missing_or_failed_checks_block(self):
        self.store.advance('sample')
        self.store.advance('sample')
        with self.assertRaises(WorkflowError): self.store.advance('sample')
        self.store.check('sample', [sys.executable, '-c', 'raise SystemExit(3)'])
        with self.assertRaises(WorkflowError): self.store.advance('sample')
        self.store.rework('sample')
        self.assertEqual(self.stage(), 'build')

    def test_questions_invalidate_evidence(self):
        self.ready()
        self.store.question('sample', question='Which greeting?')
        with self.assertRaises(WorkflowError): self.store.advance('sample')
        self.store.question('sample', answer=('Q-1', 'Hello'))
        self.assertEqual(self.stage(), 'build')
        self.store.advance('sample')
        with self.assertRaises(WorkflowError): self.store.advance('sample')

    def test_new_commit_invalidates_checks(self):
        self.ready()
        self.head.return_value = 'commit-b'
        self.report('review')
        with self.assertRaises(WorkflowError): self.store.advance('sample')

    def test_modified_report_is_rejected(self):
        self.ready()
        self.report('review')
        (self.store.directory('sample') / 'review.md').write_text('changed', encoding='utf-8')
        with self.assertRaises(WorkflowError): self.store.advance('sample')

    def test_frozen_plan_is_checked(self):
        (self.store.directory('sample') / 'plan.md').write_text('changed', encoding='utf-8')
        with self.assertRaises(WorkflowError): self.store.advance('sample')

    def test_lock_and_paths(self):
        with self.assertRaises(WorkflowError): self.store.directory('../outside')
        with self.store.lock('sample'):
            with self.assertRaises(WorkflowError): self.store.advance('sample')
        self.assertFalse((self.store.directory('sample') / '.lock').exists())

    def test_missing_review_and_approval_block(self):
        self.ready()
        with self.assertRaises(WorkflowError): self.store.advance('sample')
        self.report('review')
        self.store.advance('sample')
        with self.assertRaises(WorkflowError): self.store.advance('sample')


if __name__ == '__main__':
    unittest.main()
