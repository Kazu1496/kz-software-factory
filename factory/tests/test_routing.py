import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from factory import orchestrate
from factory.lib import codex_agent


class RoutingTest(unittest.TestCase):
    def test_orchestrator_uses_sol_and_codex_arguments(self):
        args = orchestrate.command('codex', 'sample')
        self.assertEqual(args[args.index('--model') + 1], 'gpt-6-sol')
        self.assertEqual(args[args.index('--sandbox') + 1], 'workspace-write')
        self.assertEqual(args[args.index('--cd') + 1], str(orchestrate.ROOT))
        self.assertIn('GPT-6 Astra', args[-1])
        self.assertIn('Coordinate job sample.', args[-1])
        self.assertNotIn('--append-system-prompt-file', args)

    def test_every_worker_defaults_to_astra(self):
        roles = (codex_agent.WORKSPACE / '.claude/agents').glob('*.md')
        for role in roles:
            prompt = codex_agent.prompt(codex_agent.WORKSPACE, role.stem, 'Job: sample')
            self.assertIn('Job: sample', prompt)
            cmd = codex_agent.command('codex', codex_agent.WORKSPACE, 'output.txt')
            self.assertEqual(cmd[cmd.index('--model') + 1], 'gpt-6-astra')

    def test_missing_codex_does_not_fallback(self):
        with patch('factory.job.Store.load', return_value={}), patch.object(orchestrate.shutil, 'which', return_value=None), \
             patch.object(orchestrate.subprocess, 'run') as run, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(orchestrate.main(['sample']), 2)
            run.assert_not_called()

    def test_dry_run_does_not_launch(self):
        output = io.StringIO()
        with patch('factory.job.Store.load', return_value={}), patch.object(orchestrate.subprocess, 'run') as run, \
             contextlib.redirect_stdout(output):
            self.assertEqual(orchestrate.main(['sample', '--dry-run']), 0)
            self.assertIn('gpt-6-sol', json.loads(output.getvalue()))
            run.assert_not_called()

    def test_utf8_brief_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'brief.md'
            path.write_text('Job: 日本語', encoding='utf-8')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(codex_agent.main(['prompt', 'factory-builder', '--brief', str(path)]), 0)
            self.assertTrue(output.getvalue().startswith('Job: 日本語'))
