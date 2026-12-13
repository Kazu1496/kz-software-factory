"""プランの使用量の上限（factory/lib/usage.py。ダッシュボードのサイドバー）のテスト。

claude は呼ばず、stream-json の出力を偽の run で返す。
実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import usage as U  # noqa: E402

EVENT = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
    "five_hour": {"utilization": 0.104, "resetsAt": 1796292600, "status": "allowed"},
    "seven_day": {"utilization": 0.22, "resetsAt": 1796414400, "status": "allowed"}}}}


def lines(*rows):
    return "\n".join(json.dumps(r) for r in rows) + "\n"


class UsageTest(unittest.TestCase):
    def setUp(self):
        U._state.update(windows=None, fetched_at=None, error=None, tried_at=None, running=False)
        self.env = mock.patch.dict(os.environ, {"FACTORY_CLAUDE_BIN": "/bin/claude-fake"}, clear=False)
        self.env.start()
        os.environ.pop("FACTORY_NO_USAGE", None)
        self.workdir = mock.patch.object(U, "WORKDIR", Path(os.environ.get("TMPDIR", "/tmp")) / "factory-usage-test")
        self.workdir.start()

    def tearDown(self):
        self.env.stop()
        self.workdir.stop()

    def test_parse_reads_unified_windows_as_percent(self):
        out = U.parse(lines({"type": "system"}, EVENT, {"type": "result"}).splitlines())
        self.assertEqual(out, {"five_hour": {"percent": 10, "resets_at": 1796292600},
                               "seven_day": {"percent": 22, "resets_at": 1796414400}})
        self.assertIsNone(U.parse(lines({"type": "result"}).splitlines()))

    def test_fetch_keeps_last_good_value_on_failure(self):
        U.fetch(run=lambda *a, **k: SimpleNamespace(stdout=lines(EVENT)), now=lambda: 100)
        self.assertEqual(U.snapshot()["windows"]["five_hour"]["percent"], 10)

        def boom(*a, **k):
            raise subprocess.TimeoutExpired("claude", 90)
        U.fetch(run=boom, now=lambda: 200)
        snap = U.snapshot()
        self.assertEqual(snap["fetched_at"], 100)  # 前に取れた値は残す
        self.assertIn("claude を呼べない", snap["error"])

    def test_fetch_without_rate_limit_event(self):
        U.fetch(run=lambda *a, **k: SimpleNamespace(stdout=lines({"type": "result"})), now=lambda: 100)
        self.assertIsNone(U.snapshot()["windows"])
        self.assertIn("上限の情報が出力に無い", U.snapshot()["error"])

    def test_command_reads_no_tools_settings_or_session(self):
        cmd = U.command("claude")
        for flag in ("--no-session-persistence", "--strict-mcp-config"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "")

    def test_refresh_only_after_interval_and_not_twice(self):
        started = []
        self.assertTrue(U.refresh_if_due(now=1000, start=lambda: started.append(1)))
        self.assertFalse(U.refresh_if_due(now=1001, start=lambda: started.append(1)))  # 取得中
        U._state.update(running=False, tried_at=1000)
        self.assertFalse(U.refresh_if_due(now=1000 + U.INTERVAL_SEC - 1, start=lambda: started.append(1)))
        self.assertTrue(U.refresh_if_due(now=1000 + U.INTERVAL_SEC, start=lambda: started.append(1)))
        self.assertEqual(len(started), 2)

    def test_disabled_by_env(self):
        with mock.patch.dict(os.environ, {"FACTORY_NO_USAGE": "1"}):
            self.assertFalse(U.refresh_if_due(now=1000, start=lambda: self.fail("呼ばない")))


if __name__ == "__main__":
    unittest.main()
