"""動いている Claude Code のセッションの一覧（factory/lib/sessions.py。ダッシュボードの「セッション」）のテスト。

~/.claude/sessions/<pid>.json の登録と、~/.claude/projects/<cwd>/<sessionId>.jsonl のトランスクリプトを、
一時フォルダに最小限の形で作る。
実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import sessions as S  # noqa: E402

PRICES = {"claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_write_5m": 5.0, "cache_write_1h": 8.0, "cache_read": 0.2}}
CWD = "/work/repo"


def user(text, at="2026-12-02T09:00:00Z", **extra):
    return {"type": "user", "timestamp": at, "gitBranch": "feature/x", "message": {"role": "user", "content": text}, **extra}


def assistant(blocks, at="2026-12-02T09:01:00Z", mid="m1", out=1000):
    return {"type": "assistant", "timestamp": at, "message": {"id": mid, "model": "claude-opus-5-5", "content": blocks,
                                                              "usage": {"input_tokens": 0, "output_tokens": out}}}


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.reg = root / "sessions"
        self.proj = root / "projects"
        self.reg.mkdir()
        (self.proj / "-work-repo").mkdir(parents=True)
        self.desktop = root / "claude_desktop_config.json"  # 無ければセクション無し
        self.patches = [mock.patch.object(S, "SESSIONS_DIR", self.reg), mock.patch.object(S, "PROJECTS_DIR", self.proj),
                        mock.patch.object(S, "DESKTOP_CONFIG", self.desktop),
                        mock.patch.object(S, "DESKTOP_SESSIONS_DIR", root / "desktop-sessions")]
        self.dsess = root / "desktop-sessions" / "acct" / "org"
        self.dsess.mkdir(parents=True)
        for p in self.patches:
            p.start()
        S._scans.clear()
        S._job_cache.clear()
        S._desktop.update(mtime=None, value=None)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def register(self, sid, name, status="idle", pid=None, host=None):
        pid = pid or os.getpid()
        (self.reg / f"{sid}.json").write_text(json.dumps({
            "pid": pid, "sessionId": sid, "cwd": CWD, "name": name, "status": status, "hostSessionId": host,
            "statusUpdatedAt": 1, "startedAt": 1, "entrypoint": "claude-desktop"}))

    def transcript(self, sid, rows, mode="w"):
        with open(self.proj / "-work-repo" / f"{sid}.jsonl", mode) as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def test_lists_only_live_sessions(self):
        self.register("a", "live")
        self.register("b", "dead", pid=999999)
        self.assertEqual([s["name"] for s in S.list_sessions()], ["live"])

    def test_last_human_skips_injected_and_tool_results(self):
        self.register("a", "s")
        self.transcript("a", [
            user([{"type": "text", "text": "<system-reminder>\nnoise\n</system-reminder>"}, {"type": "text", "text": "ここを直して"}]),
            assistant([{"type": "text", "text": "直します"}, {"type": "tool_use", "name": "Bash", "input": {"description": "テストを流す"}}]),
            user([{"type": "tool_result", "content": "ok"}], at="2026-12-02T09:02:00Z"),
            user("<system-reminder>\nThe session X finished\n</system-reminder>", at="2026-12-02T09:03:00Z"),
        ])
        s = S.list_sessions(PRICES)[0]
        self.assertEqual(s["last_human"], "ここを直して")
        self.assertEqual(s["last_reply"], "直します")
        self.assertEqual(s["last_tool"], "Bash: テストを流す")
        self.assertEqual(s["branch"], "feature/x")
        self.assertAlmostEqual(s["cost_usd"], 1000 * 20.0 / 1_000_000)

    def test_reads_only_appended_lines_and_counts_message_once(self):
        self.register("a", "s")
        self.transcript("a", [user("一つめ"), assistant([{"type": "text", "text": "途中"}], out=10)])
        S.list_sessions(PRICES)
        offset = S._scans[self.proj / "-work-repo" / "a.jsonl"].offset
        # 同じ message id の続き（出力トークンが増えた行）と、新しい人のメッセージ
        self.transcript("a", [assistant([{"type": "text", "text": "最後"}], out=1000), user("二つめ", at="2026-12-02T09:05:00Z")], mode="a")
        s = S.list_sessions(PRICES)[0]
        self.assertGreater(S._scans[self.proj / "-work-repo" / "a.jsonl"].offset, offset)
        self.assertEqual(s["last_human"], "二つめ")
        self.assertIsNone(s["last_reply"])  # 人が書いたあと、まだ返していない
        self.assertAlmostEqual(s["cost_usd"], 1000 * 20.0 / 1_000_000)

    def test_job_from_factory_run_or_name(self):
        self.register("a", "factory: TASK-1/x")
        self.register("b", "なにか TASK-2/y")
        self.transcript("a", [user("/factory run TASK-1/x")])
        by = {s["session_id"]: s["job"] for s in S.list_sessions(job_ids={"TASK-1/x"})}
        self.assertEqual(by, {"a": "TASK-1/x", "b": None})  # 無い job には紐付けない

    def test_ask_user_question_shows_question(self):
        self.register("a", "s", status="waiting")
        self.transcript("a", [user("やって"), assistant([{"type": "tool_use", "name": "AskUserQuestion",
                                                           "input": {"questions": [{"question": "回してよい？"}]}}])])
        self.assertEqual(S.list_sessions()[0]["last_tool"], "AskUserQuestion: 回してよい？")

    def test_recent_messages_are_conversation_only(self):
        self.register("a", "s")
        self.transcript("a", [user("やって"), assistant([{"type": "text", "text": "はい"},
                                                        {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]),
                              user([{"type": "tool_result", "content": "ok"}]), assistant([{"type": "text", "text": "できた"}], mid="m2")])
        self.assertEqual([(m["role"], m["text"]) for m in S.recent_messages("a")],
                         [("human", "やって"), ("claude", "はい"), ("claude", "できた")])
        self.assertIsNone(S.recent_messages("missing"))

    def test_recent_messages_reach_back_past_tool_output(self):
        self.register("a", "s")
        noise = [user([{"type": "tool_result", "content": "x" * 300}]) for _ in range(20)]
        self.transcript("a", [user("最初の依頼"), assistant([{"type": "text", "text": "はい"}])] + noise)
        with mock.patch.object(S, "TAIL_BYTES", 512):
            self.assertEqual([m["text"] for m in S.recent_messages("a", limit=2)], ["最初の依頼", "はい"])

    def desktop_session(self, host, **fields):
        (self.dsess / f"{host}.json").write_text(json.dumps({"sessionId": host, **fields}, ensure_ascii=False))

    def test_detail_has_desktop_summary(self):
        self.register("a", "s", host="local_a")
        self.transcript("a", [user("やって")])
        self.desktop_session("local_a", postTurnSummary={"status_category": "review_ready", "status_detail": "PR を出した",
                                                         "needs_action": "PR を見る"},
                             postTurnSummaryFor="u1", lastAssistantUuid="u1", turnWrapUp={"description": "まとめ"})
        d = S.detail("a")
        self.assertEqual(d["summary"], {"category": "review_ready", "state": "PR を出した", "needs": "PR を見る",
                                        "recap": "まとめ", "stale": False})
        self.assertEqual([m["text"] for m in d["messages"]], ["やって"])

    def test_summary_is_stale_after_a_newer_turn(self):
        self.desktop_session("local_a", postTurnSummary={"status_detail": "前の状態"}, postTurnSummaryFor="u1", lastAssistantUuid="u2")
        self.assertTrue(S.desktop_summary("local_a")["stale"])

    def test_summary_absent(self):
        self.desktop_session("local_a", title="まだターンが終わっていない")
        self.assertIsNone(S.desktop_summary("local_a"))
        self.assertIsNone(S.desktop_summary("local_missing"))
        self.assertIsNone(S.desktop_summary(None))
        self.assertIsNone(S.desktop_summary("../x"))

    def test_section_follows_desktop_sidebar(self):
        scope = "acct/org"
        self.desktop.write_text(json.dumps({"preferences": {"epitaxyPrefs": {
            "dframe-code-sections": {scope: {"sections": [
                {"id": "pinned", "kind": "pinned", "name": "", "order": 0},
                {"id": "cg-1", "kind": "manual", "name": "factory tasks", "order": 2},
                {"id": "sessions", "kind": "sessions", "name": "", "order": 5}]}},
            "dframe-group-scopes": {scope: {"assignments": {"code:local_g": "cg-1", "code:local_x": "cg-gone"}}},
            "starred-local-code-sessions": ["local_p"]}}}))
        self.register("g", "grouped", host="local_g")
        self.register("p", "pinned", host="local_p")
        self.register("n", "none", host="local_n")
        self.register("x", "消えたセクション", host="local_x")
        self.register("c", "cli")
        by = {s["session_id"]: (s["section"]["name"], s["section"]["order"]) for s in S.list_sessions()}
        self.assertEqual(by, {"g": ("factory tasks", 2), "p": ("ピン留め", 0), "n": ("セッション", 5),
                              "x": ("セッション", 5), "c": ("Desktop の外", 10_000)})

    def test_section_without_desktop_config(self):
        self.register("a", "s", host="local_a")
        self.register("c", "cli")
        by = {s["session_id"]: s["section"]["name"] for s in S.list_sessions()}
        self.assertEqual(by, {"a": "セッション", "c": "Desktop の外"})


if __name__ == "__main__":
    unittest.main()
