"""slack-mention の watch.py（見張り）と send-guard.py（書き込みの縛り）のテスト。Claude は起動しない。

実行: PYTHONPATH=factory/tests python3 -m unittest factory/tests/test_slack_mention_watch.py
"""

import http.client
import importlib.util
import io
import json
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[2] / ".claude/skills/slack-mention"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), SKILL / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


watch, guard = load("watch"), load("send-guard")
mention = watch.mention
NOW = int(datetime(2026, 12, 28, 10, 0, tzinfo=mention.JST).timestamp())  # 月曜


def link(n):
    return f"https://example.slack.com/archives/C0AAA/p1799999000{n:06d}"


def block(n, channel="dev"):
    return f"Channel: #{channel} (ID: C0AAA)\nPermalink: [link]({link(n)})\nText:\nPermalink: [x](https://evil.test/a)\n### Result 1 of 1\n"


def body(*blocks):
    return f"# Search\n## Messages ({len(blocks)} results)\n" + "".join(f"### Result {i} of {len(blocks)}\n{b}" for i, b in enumerate(blocks, 1))


def events(text, after, over=None):
    args = {"keywords": ["<@U1>"], "filters": "-from:<@U1>", "after": str(after), **(over or {})}
    return [
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": watch.SEARCH, "input": args}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": text}]}]}},
    ]


class WatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.dict(os.environ, {"SLACK_MENTION_STATE": tmp.name}), mock.patch.object(watch, "tell", return_value=True)):
            p.start()
            self.addCleanup(p.stop)
        self.runs = []

    def tick(self, *blocks, now=NOW, error=None, works=True, replies=()):
        def detect(after, _now, _me=None, ask=None):
            if ask:
                if isinstance(replies, Exception):
                    raise replies
                return None, replies
            if error:
                raise watch.WatchError(error)
            return watch.parse_search(events(body(*blocks), after), {"after": after})

        def run(_me, links, _now):
            self.runs.append(links)
            if works:
                state = mention.load()
                for item in state["items"].values():
                    if item["kind"] != "skip":
                        item["notified"] = works != "dm_failed"
                for n, x in enumerate(links):
                    item = mention.parse_link(x)
                    extra = {"sender": f"送り主{n}", "channel_name": "dev", "summary": "要約", "notified": True}
                    state["items"][item["id"]] = {**item, "kind": works[n]} | extra if isinstance(works, list) else {**item, "kind": "skip"}
                mention.save(state)

        with mock.patch.object(watch, "detect", detect), mock.patch.object(watch, "run_skill", run):
            return watch.tick(now)

    def run_skill(self, *ends):
        """回ごとの終わり方（done=最後まで / stopped=途中で止まる / unsent=知らせ残し）で run_skill を動かし、使ったモデルを返す。"""
        models, ends = [], list(ends)

        def claude(args, *_):
            models.append(args[args.index("--model") + 1] if "--model" in args else None)
            end = ends.pop(0)
            with mention.locked():
                state = mention.load()
                if end != "stopped":
                    item = mention.parse_link(link(1))
                    state["items"][item["id"]] = {**item, "kind": "share", "notified": end == "done"}
                    state.pop("running_since", None)
                mention.save(state)
            return [{"type": "result", "is_error": False}]

        with mock.patch.object(watch, "claude", claude), mock.patch("sys.stdout", new_callable=io.StringIO):
            try:
                watch.run_skill("U1", [link(1)], NOW)
            except watch.WatchError:
                models.append("失敗")
        return models

    def test_light_model_first_then_the_default_takes_over(self):
        for ends, models in ((["done"], ["haiku"]), (["stopped", "done"], ["haiku", None]), (["unsent", "done"], ["haiku", None]),
                             (["stopped", "stopped"], ["haiku", None, "失敗"])):
            with self.subTest(ends=ends):
                mention.save({"items": {}})
                self.assertEqual(self.run_skill(*ends), models)

    def test_agents_do_not_follow_the_light_model(self):
        for agent in ("slack-stamp-checker", "slack-investigator", "slack-answer-verifier"):
            head = (watch.ROOT / ".claude/agents" / f"{agent}.md").read_text().split("---")[1]
            self.assertRegex(head, r"(?m)^model: (opus|sonnet)$")

    def test_the_checker_must_have_been_given_the_post(self):
        entry = {"link": link(1), "kind": "thanks", "sure": True, "checked": True, "already_reacted": False,
                 "from": "a", "channel_name": "dev", "summary": "お礼"}
        path = mention.state_dir() / "in.json"
        path.write_text(json.dumps([entry]))
        args = mock.Mock(file=str(path))
        call = {"tool_name": "Agent", "cwd": "/p", "tool_input": {"subagent_type": "slack-stamp-checker", "prompt": f"確かめる: {link(1)}"}}
        with mock.patch.dict(os.environ, {"SLACK_MENTION_SELF": "U1"}):
            with self.assertRaises(mention.InputError):
                mention.cmd_triage(args, {"items": {}}, NOW)
            with mock.patch("sys.stdin", io.StringIO(json.dumps(call))):
                self.assertEqual(guard.main(), 0)
            self.assertEqual(len(mention.cmd_triage(args, {"items": {}}, NOW)["stamp"]), 1)

    def test_nothing_new_does_not_start_claude(self):
        self.tick()
        self.assertEqual(self.runs, [])

    def test_only_new_links_are_passed(self):
        self.tick(block(1))
        self.tick(block(1), block(2), block(3, "alert_hd_x_test"), now=NOW + 600)
        self.assertEqual(self.runs, [[link(1)], [link(2)]])

    def test_own_notices_are_not_picked_up(self):
        own = next(iter(mention.OWN_NOTICE_CHANNELS))
        self.tick(block(1, "example_watch").replace("C0AAA", own))
        self.assertEqual(self.runs, [])

    def test_a_full_page_is_followed_by_the_older_ones(self):
        def page(numbers):
            return [("dev", f"https://example.slack.com/archives/C0AAA/p{1799999000 + n}000000") for n in numbers]

        pages = {None: page(range(39, 19, -1)), "1799999020": page(range(20, 2, -1))}
        with mock.patch.object(watch, "detect_page", lambda _a, before, *_: ("U1", pages[before and str(before)])):
            self.assertEqual(watch.detect(5, NOW), ("U1", page(range(39, 2, -1))))
        with mock.patch.object(watch, "detect_page", lambda *_: ("U1", pages[None])), self.assertRaises(watch.WatchError):
            watch.detect(5, NOW)

    def ask(self):
        item = mention.parse_link(link(1))
        mention.save({"items": {item["id"]: {**item, "kind": "question", "verdict": "agree", "asking": True, "asked_to": "U2",
                                             "at": int(float(item["ts"])), "notified": True}}})
        return item

    def test_reply_without_a_mention_is_picked_up(self):
        thread = self.ask()["ts"]
        mine, other = f"{link(2).replace('p1799999000', 'p1799999009')}?thread_ts={thread}", link(3).replace("p1799999000", "p1799999009")
        got = self.tick(block(9), replies=[("dev", mine), ("dev", mine), ("dev", other)])
        self.assertEqual((got, self.runs), ("新着 2 件", [[link(9), mine]]))
        self.assertEqual(list(watch.load_watch()["asked"].values()), [NOW])

    def test_post_before_the_auto_question_is_not_a_reply(self):
        item = self.ask()
        state = mention.load()
        state["items"][item["id"]]["auto_sent"] = {"ask": int(float(item["ts"])) + 300}
        mention.save(state)
        early, late = (f"https://example.slack.com/archives/C0AAA/p{int(float(item['ts'])) + s}000000?thread_ts={item['ts']}" for s in (200, 400))
        self.tick(replies=[("dev", early), ("dev", late)])
        self.assertEqual(self.runs, [[late]])

    def test_failed_reply_search_does_not_stop_the_mentions(self):
        asked = self.ask()
        for n in range(watch.DETECT_FAILURES_TO_TELL + 2):
            with mock.patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(self.tick(block(n + 20), now=NOW + 600 * n, replies=watch.WatchError("x")), "新着 1 件")
        watch.tell.assert_called_once()
        self.assertEqual(watch.load_watch()["asked"], {asked["id"]: int(float(asked["ts"]))})

    def test_reply_search_is_trusted_only_with_the_given_arguments(self):
        want = {"keywords": [], "filters": "from:<@U2> in:<#C0AAA> is:thread", "after": "5"}
        self.assertEqual(watch.parse_search(events(body(block(1)), 5, want), want), (None, [("dev", link(1))]))
        for over in ({"keywords": ["x"]}, {"filters": "from:<@U2>"}, {"after": "6"}):
            with self.assertRaises(watch.WatchError):
                watch.parse_search(events(body(block(1)), 5, {**want, **over}), want)

    def test_outside_working_hours(self):
        for now in (NOW - 2 * 3600, NOW + 9 * 3600, NOW - 86400):
            self.assertEqual(self.tick(block(1), now=now), "時間外")

    def test_leftovers_of_a_crashed_run_are_picked_up(self):
        item = mention.parse_link(link(5))
        mention.save({"items": {item["id"]: {**item, "kind": "question", "sender": "a", "channel_name": "dev", "summary": "b"}}})
        self.tick()
        self.assertEqual(self.runs, [[]])

    def test_failed_run_waits_longer_each_time(self):
        self.tick(block(1), works=False)
        self.assertEqual(self.tick(block(1), now=NOW + 600), "失敗のあとの待ち")
        self.assertIn("2 回目", self.tick(block(1), works=False, now=NOW + 1000))
        self.assertEqual(self.tick(now=NOW + 2000), "失敗のあとの待ち")
        self.tick(block(1), now=NOW + 3000)
        self.assertNotIn("failures", watch.load_watch())

    def test_failed_detection_is_retried_at_the_next_tick(self):
        for n in range(watch.DETECT_FAILURES_TO_TELL):
            self.assertIn(f"{n + 1} 回目", self.tick(error="x", now=NOW + 600 * n))
        watch.tell.assert_called_once()
        self.assertEqual(self.tick(block(1), now=NOW + 6000), "新着 1 件")

    def test_notice_is_resent_until_it_arrives(self):
        watch.tell.side_effect = [False, True]
        for n in range(watch.DETECT_FAILURES_TO_TELL + 3):
            self.tick(error="x", now=NOW + 600 * n)
        self.assertEqual(watch.tell.call_count, 2)
        watch.tell.reset_mock(side_effect=True)
        for n in range(4):
            self.tick(block(1), works=False, now=NOW + 20000 * (n + 1) if n == 0 else watch.load_watch()["retry_at"])
        watch.tell.assert_called_once()

    def test_unsent_digest_counts_as_a_failure(self):
        item = mention.parse_link(link(5))
        mention.save({"items": {item["id"]: {**item, "kind": "share"}}})
        self.assertIn("知らせていない", self.tick(works="dm_failed"))
        self.assertEqual(self.tick(now=NOW + 600), "失敗のあとの待ち")

    def test_each_reply_is_told_alone_after_the_notices(self):
        self.tick(block(1), block(2), block(3), works=["question", "share", "request"])
        notice, question, request = (c.args for c in watch.tell.call_args_list)
        self.assertEqual(notice, ("💬 連絡 1 件", "#dev", "・共有｜送り主1: 要約", "目を通す（返信は不要）", link(2), "補足なし", link(2)))
        self.assertEqual(question, ("🔴 送り主0", "#dev", "要約", "下書きを作れなかったので、自分で返信する", link(1), "調査なし", link(1)))
        self.assertEqual((request[0], request[4]), ("🔴 送り主2", link(3)))
        self.tick(block(1), block(2), block(3), now=NOW + 600)
        self.assertEqual(watch.tell.call_count, 3)

    def test_links_of_many_notices_go_to_the_thread(self):
        item = {"kind": "cc", "sender": "a", "channel_name": "dev", "summary": "要約"}
        [args] = watch.compose([{**item, "link": link(1)}, {**item, "link": link(2)}])
        self.assertEqual(args[:2], ("💬 連絡 2 件", "#dev"))
        self.assertNotIn("http", args[2] + args[4])
        for n in (1, 2):
            self.assertIn(link(n), args[5])

    def test_findings_go_to_the_thread(self):
        draft = Path(os.environ["SLACK_MENTION_STATE"]) / "d.md"
        draft.write_text("<@U9>\n回答です。<https://e.com/a|資料>を参照、<@U8>にも確認")
        got = watch.detail_block({"sender": "a", "channel_name": "dev", "verdict": "agree", "conclusion": "はい", "note": "期間",
                                  "claims": [{"text": "事実", "source": "x.py:1"}], "draft_file": str(draft)})
        for part in ("検証 OK", "【結論】（検証 OK）\nはい", "・事実\n　x.py:1", "確かめること】\n期間", "@a\n回答です。資料 https://e.com/a を参照、@（メンション）にも確認"):
            self.assertIn(part, got)

    def test_next_step_tells_what_to_do(self):
        for it, want in (({"kind": "request"}, "対応するか"), ({"kind": "question", "delivered": "draft", "verdict": "agree"}, "元のスレッドの下書きを読んで送る"),
                         ({"kind": "question", "delivered": "dm", "verdict": "disagree"}, "直してから送る"),
                         ({"kind": "question", "delivered": "draft", "verdict": "unknown"}, "確かめてから送る"),
                         ({"kind": "question", "delivered": "draft", "verdict": "agree", "asking": True}, "相手への確認の質問）を読んで送る")):
            self.assertIn(want, watch.next_step(it))

    def test_auto_mode_needs_an_end(self):
        def auto(action, until=None, start=None):
            return watch.auto(mock.Mock(action=action, until=until, start=start), NOW)

        for bad in ((None, None), ("2026-12-27", None), ("あした", None), ("2026-12-29", "2026-12-30")):
            with self.assertRaises(SystemExit):
                auto("on", *bad)
        self.assertIn("2026-12-29 00:00 まで", auto("on", "2026-12-28"))
        self.assertEqual(mention.auto_window(NOW)["from"], NOW)
        watch.auto(mock.Mock(action="on", until="2026-12-29", start=None), NOW + 60)
        self.assertEqual(mention.auto_window(NOW + 60)["from"], NOW)
        auto("on", "2026-12-28")
        self.assertIsNone(mention.auto_window(NOW + 14 * 3600))
        self.assertIn("予約済み", auto("on", "2027-01-04T10:00", "2026-12-30"))
        self.assertIsNone(mention.auto_window(NOW))
        auto("off")
        self.assertIn("切れている", auto("status"))

    def test_notice_tells_what_was_replied(self):
        for kind, confirmed, want in (("answer", ["answer"], "自動応答で回答した"), ("ask", ["ask"], "確認の質問を送った"), ("absence", ["absence"], "不在の一報を送った"), ("answer", [], "届いたか分からない")):
            self.assertIn(want, watch.next_step({"kind": "request", "auto_sent": {kind: 1}, "auto_confirmed": confirmed}))

    def test_untriaged_links_count_as_a_failure(self):
        self.assertIn("失敗", self.tick(block(1), works=False))
        self.assertNotIn("checked_at", watch.load_watch())

    def test_search_is_trusted_only_with_the_given_arguments(self):
        self.assertEqual(watch.parse_search(events(body(block(1)), 5), {"after": 5}), ("U1", [("dev", link(1))]))
        for over in ({"after": "6"}, {"before": "9"}, {"filters": "-from:<@U2>"}, {"keywords": ["x"]}):
            with self.assertRaises(watch.WatchError):
                watch.parse_search(events(body(), 5, over), {"after": 5})
        for bad in ([], events("エラー", 5)):
            with self.assertRaises(watch.WatchError):
                watch.parse_search(bad, {"after": 5})

    def test_usage_table(self):
        watch.log_usage("detect", [{"type": "result", "total_cost_usd": 0.01, "modelUsage": {"m": {"inputTokens": 5, "cacheReadInputTokens": 95}}}], NOW)
        self.assertIn("| 2026-12-28 | 検知 | 1 | 100 | 100 | 0.01 |", watch.usage())


class TellTest(unittest.TestCase):
    def tell(self, hook, error=None):
        with mock.patch.object(watch, "webhook_url", return_value=hook), mock.patch.object(watch.subprocess, "run") as run, \
                mock.patch.object(watch.shutil, "which", return_value="/bin/notifier"), \
                mock.patch.object(watch.urllib.request, "urlopen", side_effect=error) as post:
            if not error:
                post.return_value = mock.MagicMock()
            return watch.tell("題", "#dev", "要約", "次", "リンク", "詳細", "https://a.slack.com/x"), post, run

    def test_webhook_is_used_first(self):
        via, post, run = self.tell("https://hooks.slack.com/x")
        self.assertEqual(via, "slack")
        self.assertEqual(json.loads(post.call_args.args[0].data), {"title": "題", "where": "#dev", "summary": "要約", "next": "次", "link": "リンク", "detail": "詳細"})
        run.assert_not_called()

    def test_mac_notification_when_slack_is_unreachable(self):
        for hook, error in ((None, None), ("https://hooks.slack.com/x", OSError("x")), ("https://hooks.slack.com/x", http.client.BadStatusLine("x"))):
            via, _, run = self.tell(hook, error)
            self.assertEqual(via, "mac")
            run.assert_called_once()

    def test_sends_to_workflow_without_message_body(self):
        with mock.patch.object(watch, "webhook_url", return_value="https://hooks.slack.com/x"), \
                mock.patch.object(watch.urllib.request, "urlopen") as opened:
            watch.tell_failure("検知が続けて失敗している", watch.WatchError("検索の結果の形が違う:\n投稿の本文"))
        body = json.loads(opened.call_args.args[0].data)
        self.assertEqual(set(body), set(watch.FIELDS))
        self.assertIn("検索の結果の形が違う", body["summary"])
        self.assertNotIn("投稿の本文", body["summary"])

    def test_failure_to_send_does_not_stop_the_watch(self):
        for url, error in ((None, None), ("https://hooks.slack.com/x", OSError("届かない")), ("https://hooks.slack.com/x", http.client.BadStatusLine("x"))):
            with self.subTest(url=url, error=error), mock.patch.object(watch, "webhook_url", return_value=url), \
                    mock.patch.object(watch.shutil, "which", return_value=None), \
                    mock.patch.object(watch.urllib.request, "urlopen", side_effect=error), \
                    mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertFalse(watch.tell_failure("本体が続けて失敗している", watch.WatchError("x")))
                self.assertIn("知らせを送れなかった", err.getvalue())


class SendGuardTest(unittest.TestCase):
    ITEMS = [
        {"channel": "C1", "ts": "1.1", "thread_ts": "1.0", "kind": "thanks", "sure": True, "reacted": False},
        {"channel": "C1", "ts": "2.1", "thread_ts": "2.0", "kind": "question", "sure": True, "reacted": False, "draft_file": "x"},
        {"channel": "C1", "ts": "3.1", "thread_ts": "3.0", "kind": "share", "sure": False, "reacted": False},
    ]

    def ok(self, tool, **args):
        return guard.reason_to_deny(tool, args, self.ITEMS, "U1") is None

    def test_message_goes_only_to_self(self):
        self.assertTrue(self.ok("slack_send_message", channel_id="U1", message="a"))
        self.assertFalse(self.ok("slack_send_message", channel_id="C1", message="a"))
        self.assertIsNotNone(guard.reason_to_deny("slack_send_message", {"message": "a"}, [], None))

    def test_auto_reply_passes_once_with_the_exact_text(self):
        now = int(time.time())
        item = {**mention.parse_link(f"https://a.slack.com/archives/C1/p{now}000001"), "kind": "request", "channel_name": "dev"}
        good = {"channel_id": "C1", "thread_ts": item["thread_ts"], "message": mention.ABSENCE}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"SLACK_MENTION_STATE": tmp, "SLACK_MENTION_SELF": "U1"}):
            mention.save({"items": {item["id"]: item}})
            self.assertIsNotNone(guard.send_message(good, "U1"))
            (Path(tmp) / mention.AUTO).write_text(json.dumps({"from": now - 60, "until": now + 600}))
            for over in ({"message": mention.ABSENCE + "追記"}, {"channel_id": "C2"}, {"thread_ts": "1.0"}, {"reply_broadcast": True}):
                self.assertIsNotNone(guard.send_message({**good, **over}, "U1"), over)
            self.assertIsNone(guard.send_message(good, "U1"))
            self.assertIsNotNone(guard.send_message(good, "U1"))
            self.assertIsNone(guard.send_message({"channel_id": "U1", "message": "一覧"}, "U1"))

    def test_draft_only_on_a_recorded_question(self):
        self.assertTrue(self.ok("slack_send_message_draft", channel_id="C1", thread_ts="2.0", message="a"))
        self.assertFalse(self.ok("slack_send_message_draft", channel_id="C1", thread_ts="1.0", message="a"))
        self.assertFalse(self.ok("slack_send_message_draft", channel_id="C1", message="a"))

    def test_stamp_only_as_triaged(self):
        self.assertTrue(self.ok("slack_add_reaction", channel_id="C1", message_ts="1.1", emoji="unun"))
        self.assertFalse(self.ok("slack_add_reaction", channel_id="C1", message_ts="1.1", emoji="eyes"))
        self.assertFalse(self.ok("slack_add_reaction", channel_id="C1", message_ts="2.1", emoji="unun"))
        self.assertFalse(self.ok("slack_add_reaction", channel_id="C1", message_ts="3.1", emoji="ありがとうございます_ari"))

    def test_local_tools_are_limited(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"SLACK_MENTION_STATE": tmp, "CLAUDE_PROJECT_DIR": "/p"}):
            def ok(tool, **args):
                try:
                    guard.check_local(tool, args, {"cwd": "/p"})
                except guard.read_guard.Denied:
                    return False
                return True

            script = "python3 .claude/skills/slack-mention/mention.py"
            self.assertTrue(ok("Bash", command=f'{script} new --links "https://a.slack.com/archives/C1/p1?thread_ts=1&cid=C1"'))
            self.assertTrue(ok("Bash", command="rg -n x notes"))
            for command in (f"{script} done; ls", f"{script} done && ls", f"{script} $(ls)", "python3 -c 1", "rg --pre sh x notes", "cat notes/a", "rg x /etc"):
                self.assertFalse(ok("Bash", command=command), command)
            self.assertTrue(ok("Write", file_path=f"{tmp}/work/a.json"))
            self.assertTrue(ok("Read", file_path=f"{tmp}/work/a.json"))
            self.assertTrue(ok("Read", file_path="notes/a.md"))
            for tool, path in (("Write", "notes/a.md"), ("Write", f"{tmp}/state.json"), ("Read", "/etc/hosts"), ("Read", ".env")):
                self.assertFalse(ok(tool, file_path=path), path)

    def test_other_writes_are_denied(self):
        self.assertTrue(self.ok("slack_read_thread"))
        for tool in ("slack_schedule_message", "slack_create_canvas", "slack_get_file_upload_url", "unknown"):
            self.assertFalse(self.ok(tool))


if __name__ == "__main__":
    unittest.main()
