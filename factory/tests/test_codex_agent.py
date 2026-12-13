"""Codex adapter contracts, without API calls or Unix-only dependencies."""

import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory.lib import codex_agent as adapter

ROOT = Path(__file__).resolve().parents[2]


class PromptTest(unittest.TestCase):
    def test_every_shared_role_can_be_used_without_claude_frontmatter(self):
        for path in (ROOT / ".claude" / "agents").glob("*.md"):
            with self.subTest(role=path.stem):
                brief = "Job: TASK-1/example.\nRules: unchanged\n"
                result = adapter.prompt(ROOT, path.stem, brief)
                self.assertTrue(result.startswith(brief.rstrip() + "\n"))
                self.assertIn(adapter.role_body(ROOT, path.stem), result)
                self.assertIn("Codex runtime adaptation", result)
                self.assertNotIn("\nhooks:\n", result)
                self.assertNotIn("\nmodel: sonnet\n", result)

    def test_rejects_path_traversal_and_empty_brief(self):
        for role in ("../CLAUDE", "/etc/passwd", "factory-builder.md"):
            with self.subTest(role=role), self.assertRaises(ValueError):
                adapter.prompt(ROOT, role, "Job: example")
        with self.assertRaises(ValueError):
            adapter.prompt(ROOT, "factory-builder", " \n")

    def test_malformed_role_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            role = root / ".claude" / "agents" / "broken.md"
            role.parent.mkdir(parents=True)
            for content in ("no frontmatter", "---\nname: broken\n"):
                role.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    adapter.role_body(root, "broken")

    def test_prompt_entrypoint_runs_without_codex(self):
        result = subprocess.run([sys.executable, str(ROOT / "factory/bin/codex-agent"),
                                 "prompt", "factory-builder"], input="Job: 日本語の案件.\n",
                                text=True, encoding="utf-8", capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Job: 日本語の案件."))


class CommandTest(unittest.TestCase):
    def test_browser_network_access_is_opt_in(self):
        self.assertNotIn("sandbox_workspace_write.network_access=true", adapter.command("codex", ROOT, "out.txt"))
        cmd=adapter.command("codex", ROOT, "out.txt", network=True)
        self.assertIn("sandbox_workspace_write.network_access=true", cmd)
        self.assertEqual(cmd[cmd.index("--sandbox")+1], "workspace-write")
    def test_defaults_and_paths_are_individual_arguments(self):
        command = adapter.command("codex", Path("root with spaces"), Path("out file"),
                                  add_dirs=["task space", "task;literal"])
        self.assertEqual(command, ["codex", "exec", "--cd", "root with spaces", "--sandbox",
                                   "workspace-write", "--ephemeral", "--output-last-message", "out file",
                                   "-c", "sqlite_home="+json.dumps(str(Path('out file').resolve().parent)),
                                   "-c", "log_dir="+json.dumps(str(Path('out file').resolve().parent)),
                                   "--model", "gpt-6-astra", "--add-dir", "task space", "--add-dir", "task;literal", "-"])

    def test_claude_and_gemini_models_are_not_sent_to_codex(self):
        for model in ("sonnet", "opus", "haiku", "claude-example", "gemini:example"):
            with self.subTest(model=model), self.assertRaises(ValueError):
                adapter.command("codex", ROOT, Path("out"), model=model)
        self.assertIn("configured-codex-model", adapter.command("codex", ROOT, Path("out"),
                                                                model="configured-codex-model"))


class RunTest(unittest.TestCase):
    def invoke(self, worker, binary="codex"):
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(sys, "stdin", io.StringIO("Job: TASK-1/example.\n")), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), \
                patch.object(adapter.shutil, "which", return_value=binary), \
                patch.object(adapter.subprocess, "run", side_effect=worker) as run:
            code = adapter.main(["run", "factory-builder"])
        return code, output.getvalue(), errors.getvalue(), run

    def test_final_message_only_after_success(self):
        def worker(args, **kwargs):
            self.assertNotIn("shell", kwargs)
            self.assertTrue(kwargs["input"].startswith("Job:"))
            self.assertEqual(kwargs["cwd"], ROOT)
            Path(args[args.index("--output-last-message") + 1]).write_text("STATUS: READY\n", encoding="utf-8")
            return subprocess.CompletedProcess(args, 0)
        code, out, _, _ = self.invoke(worker)
        self.assertEqual((code, out), (0, "STATUS: READY\n"))

    def test_failure_never_returns_a_ready_message(self):
        def worker(args, **kwargs):
            Path(args[args.index("--output-last-message") + 1]).write_text("STATUS: READY", encoding="utf-8")
            return subprocess.CompletedProcess(args, 7)
        code, out, _, _ = self.invoke(worker)
        self.assertEqual((code, out), (7, ""))

    def test_success_without_final_message_is_an_error(self):
        code, out, errors, _ = self.invoke(lambda args, **kwargs: subprocess.CompletedProcess(args, 0))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("without a final message", errors)

    def test_missing_cli_is_actionable_and_does_not_launch(self):
        code, out, errors, run = self.invoke(None, binary=None)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("CLI not found", errors)
        run.assert_not_called()

    def test_launch_error_is_not_success(self):
        code, out, errors, _ = self.invoke(OSError("permission denied"))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("permission denied", errors)


class SkillReferencesTest(unittest.TestCase):
    def test_all_shared_skills_have_resolvable_codex_entries(self):
        source = ROOT / ".claude" / "skills"
        wrappers = ROOT / ".agents" / "skills"
        self.assertEqual({p.parent.name for p in source.glob("*/SKILL.md")},
                         {p.parent.name for p in wrappers.glob("*/SKILL.md")})
        for path in wrappers.glob("*/SKILL.md"):
            text = path.read_text(encoding="utf-8")
            self.assertIn("name: " + path.parent.name + "\n", text)
            for target in re.findall(r"\]\(([^)]+)\)", text):
                self.assertTrue((path.parent / target).is_file(), f"{path}: {target}")


if __name__ == "__main__":
    unittest.main()
