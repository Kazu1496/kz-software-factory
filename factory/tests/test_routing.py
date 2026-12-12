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
    def test_orchestrator_uses_opus_and_disables_claude_subagents(self):
        args = orchestrate.command('claude', 'sample')
        self.assertEqual(args[args.index('--model') + 1], 'claude-opus-5-5')
        self.assertEqual(args[args.index('--disallowedTools') + 1], 'Agent,Task')
        self.assertNotIn('--fallback-model', args)

    def test_every_worker_defaults_to_astra(self):
        roles = (codex_agent.WORKSPACE / '.claude/agents').glob('*.md')
        for role in roles:
            prompt = codex_agent.prompt(codex_agent.WORKSPACE, role.stem, 'Job: sample')
            self.assertIn('Job: sample', prompt)
            cmd = codex_agent.command('codex', codex_agent.WORKSPACE, 'output.txt')
            self.assertEqual(cmd[cmd.index('--model') + 1], 'gpt-6-astra')

    def test_missing_claude_does_not_fallback(self):
        with patch('factory.job.Store.load', return_value={}), patch.object(orchestrate.shutil, 'which', return_value=None), \
             patch.object(orchestrate.subprocess, 'run') as run, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(orchestrate.main(['sample']), 2)
            run.assert_not_called()

    def test_dry_run_does_not_launch(self):
        output = io.StringIO()
        with patch('factory.job.Store.load', return_value={}), patch.object(orchestrate.subprocess, 'run') as run, \
             contextlib.redirect_stdout(output):
            self.assertEqual(orchestrate.main(['sample', '--dry-run']), 0)
            self.assertIn('claude-opus-5-5', json.loads(output.getvalue()))
            run.assert_not_called()

    def test_utf8_brief_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'brief.md'
            path.write_text('Job: 日本語', encoding='utf-8')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(codex_agent.main(['prompt', 'factory-builder', '--brief', str(path)]), 0)
            self.assertTrue(output.getvalue().startswith('Job: 日本語'))
