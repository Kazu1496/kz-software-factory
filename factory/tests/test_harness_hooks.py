"""scripts/harness/ の hook が .claude/settings.json に登録されていること（登録の無い hook は、テストが通っても何も止めない。#325）。"""

import json
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK_OUTPUT = re.compile(r"hookSpecificOutput|stop_hook_active|[\"']decision[\"']\s*:")


def registered():
    """settings.json の hook が動かす scripts/harness/ のファイル名。"""
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text())
    commands = [h["command"] for groups in settings["hooks"].values() for g in groups for h in g["hooks"]]
    return {m for c in commands for m in re.findall(r"scripts/harness/([\w.-]+)", c)}


class HarnessHooksTest(unittest.TestCase):
    def test_every_hook_script_is_registered(self):
        hooks = {p.name for p in (ROOT / "scripts/harness").iterdir()
                 if p.suffix in (".py", ".sh") and HOOK_OUTPUT.search(p.read_text())}
        self.assertIn("commit-guard.py", hooks)
        self.assertEqual(hooks - registered(), set(), "hook を .claude/settings.json の hooks に登録する")

    def test_registered_hooks_can_run(self):
        for name in registered():
            with self.subTest(name):
                self.assertTrue(os.access(ROOT / "scripts/harness" / name, os.X_OK), "ファイルが無いか、実行権限が無い")


if __name__ == "__main__":
    unittest.main()
