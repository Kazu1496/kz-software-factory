"""slack-mention の mention.py のテスト。

実行: PYTHONPATH=factory/tests python3 -m unittest factory/tests/test_slack_mention.py
"""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

WORKSPACE = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("mention", WORKSPACE / ".claude/skills/slack-mention/mention.py")
mention = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mention)

NOW = 1_800_000_000
DAY = 86400


def link(n, channel="C0AAA", thread=None):
    url = f"https://example.slack.com/archives/{channel}/p1799999000{n:06d}"
    return f"{url}?thread_ts={thread}&cid={channel}" if thread else url


def item_id(n, channel="C0AAA"):
    return f"{channel}:1799999000.{n:06d}"


class MentionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        patcher = mock.patch.dict(os.environ, {"SLACK_MENTION_STATE": str(self.dir / "state")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, *argv, now=NOW, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            got = mention.main(list(argv), now=now)
        self.assertEqual(got, code, err.getvalue())
        if code:
            return err.getvalue()
        return out.getvalue() if argv[0] == "report" else json.loads(out.getvalue())

    def write(self, data):
        path = self.dir / "in.json"
        path.write_text(json.dumps(data) if not isinstance(data, str) else data)
        return str(path)

    def triage(self, n, kind, code=0, **over):
        entry = {"link": link(n), "kind": kind, "sure": True, "checked": True, "already_reacted": False,
                 "from": "送り主", "channel_name": "dev", "summary": f"要約 {n}", **over}
        return self.call("triage", "--file", self.write([entry]), code=code)

    def record(self, n, code=0, **over):
        answer = {"id": item_id(n), "topic": "仕様", "direct": True, "channel_type": "public", "external": False,
                  "verdict": "agree", "conclusion": "結論", "claims": [{"text": "事実", "source": "a.py:1"}], "flags": [], "asking": False, "draft": "回答です", **over}
        return self.call("record", "--file", self.write(answer), code=code)

    def test_link_gives_thread(self):
        got = self.call("new", "--links", link(1, thread="1799990000.000009"))["new"]
        self.assertEqual((got[0]["id"], got[0]["thread_ts"]), (item_id(1), "1799990000.000009"))

    def test_other_hosts_are_rejected(self):
        self.call("new", "--links", "https://slack.com.evil.test/archives/C0AAA/p1799999000000001", code=2)

    def test_own_notices_are_not_new(self):
        self.assertEqual(self.call("new", "--links", link(1).replace("C0AAA", "C0000000000"))["new"], [])

    def test_triaged_links_are_not_new(self):
        self.triage(1, "share")
        got = self.call("new", "--links", f"{link(1)},{link(2)},{link(2)}")["new"]
        self.assertEqual([i["id"] for i in got], [item_id(2)])

    def test_stamp_only_for_sure_notices(self):
        self.assertEqual(self.triage(1, "thanks")["stamp"][0]["emoji"], "unun")
        self.assertEqual(self.triage(2, "cc")["stamp"][0]["emoji"], "ありがとうございます_ari")
        unsure = self.triage(3, "share", sure=False)
        self.assertEqual(unsure["stamp"], [])
        self.assertIn("要約 3", unsure["messages"][0])
        self.assertEqual(self.triage(4, "share", already_reacted=True)["stamp"], [])
        self.assertEqual(self.triage(5, "request")["stamp"], [])
        self.assertEqual(self.triage(6, "question"), {"stamp": [], "investigate": [item_id(6)]})

    def test_digest_waits_for_a_leftover_question(self):
        self.triage(1, "question")
        self.assertNotIn("messages", self.triage(2, "share", already_reacted=True))
        self.record(1)
        self.assertIn("検証 OK", self.triage(3, "share", already_reacted=True)["messages"][0])

    def test_no_reply_needed_must_be_checked(self):
        for kind in ("thanks", "share", "cc", "skip"):
            self.assertIn("slack-stamp-checker", self.triage(1, kind, checked=False, code=2))
        self.assertEqual(self.triage(1, "request", checked=False)["stamp"], [])

    def test_triage_rejects_unknown_kind_and_missing_bool(self):
        self.triage(1, "other", code=2)
        self.triage(1, "share", sure="yes", code=2)

    def test_every_notice_is_listed_even_without_stamp(self):
        self.triage(1, "thanks")
        self.call("stamped", "--ids", item_id(1))
        self.triage(2, "share", sure=False)
        text = "\n".join(self.call("digest")["messages"])
        self.assertIn("お礼・スタンプ済み", text)
        self.assertIn("共有・スタンプなし", text)
        self.assertIn(link(2), text)

    def test_digest_repeats_until_sent(self):
        self.triage(1, "share")
        self.call("digest")
        self.call("done")
        self.assertTrue(self.call("digest")["messages"])
        self.call("done", "--digest-sent")
        self.assertEqual(self.call("digest")["messages"], [])

    def test_done_does_not_hide_items_added_after_digest(self):
        self.triage(1, "share")
        self.call("digest")
        self.triage(2, "share")
        self.call("done", "--digest-sent")
        self.assertIn("要約 2", self.call("digest")["messages"][0])

    def test_window_overlaps_and_survives_a_crashed_run(self):
        self.assertEqual(self.call("start")["after"], str(NOW - DAY))
        self.assertTrue(self.call("start", now=NOW + 60)["skip"])
        self.assertEqual(self.call("start", now=NOW + 7200)["after"], str(NOW + 7200 - DAY))
        self.call("done", now=NOW + 7300)
        self.assertEqual(self.call("start", now=NOW + 9000)["after"], str(NOW + 3600))

    def test_untriaged_mentions_are_searched_again(self):
        self.call("start")
        self.call("done")
        self.call("start", now=NOW + 7200)
        self.call("new", "--links", link(1))
        self.assertEqual(self.call("done", now=NOW + 7300)["untriaged"], [item_id(1)])
        self.assertEqual(self.call("start", now=NOW + 9000)["after"], str(NOW - 3600))
        self.call("new", "--links", link(1))
        self.triage(1, "share")
        self.assertTrue(self.call("done", now=NOW + 9100)["ok"])

    def test_would_auto_needs_every_condition(self):
        self.triage(1, "question")
        self.assertTrue(self.record(1)["would_auto"])
        for over in ({"direct": False}, {"channel_type": "private"}, {"external": True}, {"verdict": "unknown"},
                     {"claims": []}, {"flags": ["money"]}, {"draft": ""}):
            with self.subTest(over):
                self.assertFalse(self.record(1, **over)["would_auto"])
        self.record(1, flags=["okane"], code=2)

    def test_external_answers_go_to_dm(self):
        self.triage(1, "question")
        self.assertEqual(self.record(1)["deliver_as"], "draft")
        self.assertEqual(self.record(1, external=True)["deliver_as"], "dm")
        self.call("delivered", "--id", item_id(1), "--as", "dm")
        self.assertIn("回答です", self.call("digest")["messages"][-1])

    def test_score_compares_with_the_draft(self):
        self.triage(1, "question")
        self.record(1, draft="解約日は月末です。\n根拠は https://example.com/a です")
        self.call("delivered", "--id", item_id(1), "--as", "draft")
        sent = self.write("<@U1|誰か>\n解約日は月末です。 根拠は <https://example.com/a|資料> です")
        self.assertEqual(self.call("score", "--id", item_id(1), "--reply-file", sent)["outcome"], "as_is")
        self.assertIn("| 仕様 | 1 | 1 | 0 | 0 | 0 | 100% | いいえ |", self.call("report"))

    def test_no_reply_becomes_unused_after_five_days(self):
        self.triage(1, "question")
        self.record(1)
        self.call("delivered", "--id", item_id(1), "--as", "draft")
        self.assertIsNone(self.call("score", "--id", item_id(1), "--no-reply", now=NOW + DAY)["outcome"])
        self.assertEqual(self.call("score", "--id", item_id(1), "--no-reply", now=NOW + 6 * DAY)["outcome"], "unused")

    def test_score_due_once_a_day(self):
        self.triage(1, "question")
        self.record(1)
        self.call("delivered", "--id", item_id(1), "--as", "draft")
        self.assertEqual([d["id"] for d in self.call("start")["score_due"]], [item_id(1)])
        self.call("done")
        self.assertEqual(self.call("start", now=NOW + 60)["score_due"], [])

    def test_text_the_slack_hook_would_reject_is_rejected_first(self):
        bad = "確認は、昼に、夕方に、夜に、朝に行う"
        self.assertTrue(mention.writing_lint().lint(bad))
        self.triage(1, "share", summary=bad, code=2)
        self.assertEqual(self.call("digest")["messages"], [])
        self.triage(1, "question")
        self.record(1, draft=bad, code=2)

    def test_unfinished_question_is_resumed(self):
        self.triage(1, "question")
        self.assertEqual([r["id"] for r in self.call("start")["resume"]], [item_id(1)])
        self.record(1)
        self.call("done")
        self.assertEqual(self.call("start", now=NOW + 60)["resume"], [])

    def test_withdrawn_draft_is_not_delivered(self):
        self.triage(1, "question")
        self.record(1)
        self.record(1, draft="")
        self.call("delivered", "--id", item_id(1), "--as", "dm", code=2)

    def test_parallel_records_are_all_kept(self):
        script = WORKSPACE / ".claude/skills/slack-mention/mention.py"
        for n in range(1, 9):
            self.triage(n, "question")
        running = []
        for n in range(1, 9):
            path = self.dir / f"{n}.json"
            path.write_text(json.dumps({"id": item_id(n), "topic": "仕様", "direct": True, "channel_type": "public", "external": False,
                                        "verdict": "agree", "conclusion": "結論", "claims": [{"text": "事実", "source": "a.py:1"}], "flags": [], "asking": False, "draft": "回答です"}))
            running.append(subprocess.Popen(["python3", str(script), "record", "--file", str(path)], stdout=subprocess.DEVNULL))
        self.assertEqual([p.wait() for p in running], [0] * 8)
        self.assertTrue(all(it.get("verdict") for it in mention.load()["items"].values()))

    def test_digest_has_one_style(self):
        self.triage(1, "share", summary="対応が完了しました", code=2)
        self.triage(1, "share", summary="確認した。問題は無い", code=2)
        self.triage(1, "share", summary="対応が完了した")
        self.triage(2, "question")
        self.record(2, note="画面で確かめます", code=2)
        self.record(2, note="画面での確認が要る")
        for text in self.call("digest")["messages"]:
            self.assertEqual(mention.writing_lint().lint(text), [])

    def test_replies_before_the_draft_are_not_scored(self):
        self.triage(1, "question")
        self.record(1)
        self.call("delivered", "--id", item_id(1), "--as", "draft", now=NOW + 500)
        self.assertEqual(self.call("start")["score_due"][0]["after_ts"], f"{NOW + 500}.000000")

    def auto_on(self, start=1_799_998_000, until=NOW + 100):
        mention.save(mention.load())
        (mention.state_dir() / mention.AUTO).write_text(json.dumps({"from": start, "until": until}))
        os.environ["SLACK_MENTION_SELF"] = "U1"
        self.addCleanup(os.environ.pop, "SLACK_MENTION_SELF", None)

    def sent(self, n, kind):
        state = mention.load()
        state["items"][item_id(n)].setdefault("auto_sent", {})[kind] = NOW
        mention.save(state)

    def test_nothing_is_replied_outside_the_window(self):
        for window in (None, (NOW + 1, NOW + 9), (NOW - 9, NOW), (NOW - 9, NOW + 9)):  # 最後は、入れる前に来ていた投稿
            with self.subTest(window=window):
                mention.save({"items": {}})
                if window:
                    self.auto_on(*window)
                self.assertNotIn("replies", self.triage(1, "request"))
                self.triage(2, "question")
                got = self.record(2)
                self.assertNotIn("reply", got)
                self.assertEqual(got["deliver_as"], "draft")

    def test_answer_is_sent_only_when_every_condition_holds(self):
        self.auto_on()
        self.triage(1, "question")
        got = self.record(1)
        self.assertEqual((got["deliver_as"], got["reply"]["kind"]), ("auto", "answer"))
        self.assertTrue(got["reply"]["message"].startswith("自動応答です。"))
        self.assertTrue(got["reply"]["message"].endswith("\n\n回答です"))
        for n, over in enumerate(({"verdict": "unknown"}, {"flags": ["money"]}, {"direct": False}, {"channel_type": "private"}, {"claims": []}), 2):
            self.triage(n, "question")
            got = self.record(n, **over)
            self.assertEqual((got["deliver_as"], got["reply"]["message"]), ("draft", mention.ABSENCE), over)
        self.assertNotIn("回答です", mention.ABSENCE)

    def test_no_reply_from_a_conversation(self):
        self.auto_on()
        del os.environ["SLACK_MENTION_SELF"]
        self.assertNotIn("replies", self.triage(1, "request"))

    def test_draft_is_checked_with_the_head_only_in_auto_mode(self):
        for on in (False, True):
            if on:
                self.auto_on()
            self.triage(1 + on, "question")
            with mock.patch.object(mention, "check_texts") as check:
                self.record(1 + on)
            self.assertEqual(any(mention.AUTO_PREFIX in str(c) for c in check.call_args_list), on)

    def test_external_channels_get_nothing(self):
        self.auto_on()
        self.assertNotIn("replies", self.triage(1, "request", channel_name="ext_a"))
        self.triage(2, "question", channel_name="ext_a")
        got = self.record(2)
        self.assertNotIn("reply", got)
        self.assertEqual(got["deliver_as"], "dm")

    def test_absence_is_told_once_per_thread(self):
        self.auto_on()
        thread = "1799999000.000001"
        self.assertEqual(len(self.triage(1, "request")["replies"]), 1)
        self.sent(1, "absence")
        self.assertNotIn("replies", self.triage(2, "request", link=link(2, thread=thread)))
        self.assertEqual(len(self.triage(3, "request")["replies"]), 1)

    def test_notices_get_no_reply(self):
        self.auto_on()
        (mention.state_dir() / mention.CHECKED).write_text("\n".join(link(n) for n in range(4)))
        for n, kind in enumerate(("thanks", "share", "cc", "skip")):
            self.assertNotIn("replies", self.triage(n, kind))

    def test_digest_waits_for_the_replies(self):
        self.auto_on()
        self.triage(1, "request")
        self.assertIn("replies", self.call("digest", code=2))
        self.sent(1, "absence")
        self.assertIn("届いたか不明", self.call("digest")["messages"][0])
        self.call("replied", "--ids", item_id(1))
        self.assertIn("不在の一報を送信", self.call("digest")["messages"][0])

    def test_answer_left_when_the_window_closes_goes_to_dm(self):
        self.auto_on(until=NOW + 1)
        self.triage(1, "question")
        self.record(1)
        self.assertIn("回答です", self.call("digest", now=NOW + 2)["messages"][-1])

    def test_auto_reply_is_not_scored_as_my_reply(self):
        self.triage(1, "question")
        self.record(1)
        self.call("delivered", "--id", item_id(1), "--as", "draft")
        self.call("score", "--id", item_id(1), "--reply-file", self.write(mention.ABSENCE), code=2)

    def test_auto_texts_pass_the_slack_hook(self):
        mention.check_texts({"answer": f"{mention.ANSWER_HEAD}\n\n回答です。", "ask": f"{mention.ASK_HEAD}\n\n質問です。", "absence": mention.ABSENCE}, voice=True)

    ASK = "<@U2>\n対象の契約番号を教えていただいても良いでしょうか？:pray:"

    def test_asking_back_is_sent_in_auto_mode(self):
        self.auto_on()
        for n in range(1, mention.AUTO_ASKS + 2):
            self.triage(n, "question", link=link(n, thread="1799999000.000001"))
            got = self.record(n, asking=True, claims=[], draft=self.ASK)
            if n > mention.AUTO_ASKS:
                break
            self.assertEqual((got["deliver_as"], got["reply"]["kind"], got["reply"]["message"]), ("auto", "ask", f"{mention.ASK_HEAD}\n\n{self.ASK}"))
            self.sent(n, "ask")
            self.call("replied", "--ids", item_id(n))
            self.assertIn("自動応答で確認の質問を送信", self.call("digest")["messages"][0])
        self.assertEqual((got["deliver_as"], got["reply"]["kind"]), ("draft", "absence"))

    def test_several_questions_need_numbers(self):
        self.triage(1, "question")
        self.record(1, asking=True, draft="<@U2>\n契約番号はどれでしょうか？\n請求は何月分でしょうか？", code=2)
        self.record(1, asking=True, draft="<@U2>\n2点教えてください！\n\n1/ 契約番号はどれでしょうか？\n2/ 請求は何月分でしょうか？")
        self.record(1, asking=True, draft="<@U2>\n> 仕様でしょうか？\n\n契約番号はどれでしょうか？")

    def test_asking_back_falls_to_dm_when_the_mode_ends(self):
        self.auto_on()
        self.triage(1, "question")
        self.record(1, asking=True, draft=self.ASK)
        (mention.state_dir() / mention.AUTO).unlink()
        self.assertIn("契約番号", self.call("digest")["messages"][-1])

    def test_asking_back_is_only_a_draft_unless_every_condition_holds(self):
        self.auto_on()
        self.triage(1, "question")
        self.record(1, asking=True, draft="", code=2)
        got = self.record(1, asking=True, claims=[], flags=["money"], draft=self.ASK)
        self.assertEqual((got["deliver_as"], got["reply"]["kind"]), ("draft", "absence"))
        self.call("delivered", "--id", item_id(1), "--as", "draft")
        self.sent(1, "absence")
        self.call("replied", "--ids", item_id(1))
        self.assertIn("相手への確認の質問", self.call("digest")["messages"][0])

    def test_rally_continues_until_answered(self):
        def thread(n):
            return link(n, thread="1799999000.000001")

        def waiting(now=NOW):
            return [it["id"] for it in mention.waiting_for_reply(mention.load(), now)]

        self.triage(1, "question")
        self.record(1, asking=True, draft="契約番号を教えてください！", code=2)
        self.record(1, asking=True, conclusion="契約番号が要る", draft="<@U2>\n契約番号を教えていただいても良いでしょうか？:pray:")
        self.assertEqual(waiting(), [item_id(1)])
        self.assertEqual(waiting(NOW + mention.WAIT_FOR_REPLY), [])
        new = self.call("new", "--links", f"{thread(2)},{link(3)}")["new"]
        self.assertEqual((new[0]["previous"]["conclusion"], "契約番号を" in new[0]["previous"]["asked"], "previous" in new[1]), ("契約番号が要る", True, False))
        self.triage(4, "share", link=thread(4))
        self.assertEqual(waiting(), [item_id(1)])
        both = [{"link": thread(n), "kind": "question", "sure": True, "already_reacted": False, "from": "送り主", "channel_name": "dev", "summary": f"返事 {n}"} for n in (6, 2)]
        self.assertEqual(self.call("triage", "--file", self.write(both))["investigate"], [item_id(6)])
        self.assertIn("previous", self.call("start")["resume"][0])
        self.record(6)
        self.assertEqual(waiting(), [])
        self.assertNotIn("previous", self.call("new", "--links", thread(7))["new"][0])

    def test_draft_in_dm_starts_with_the_mark_the_hook_knows(self):
        self.triage(1, "question")
        self.record(1, external=True)
        self.call("delivered", "--id", item_id(1), "--as", "dm")
        self.assertTrue(self.call("digest")["messages"][-1].startswith(mention.writing_lint().VOICE_DM))

    def test_messages_fit_the_limit(self):
        parts = mention.pack(["あ" * 3000, "い" * 3000, "う" * 10000])
        self.assertTrue(all(len(p) <= mention.MESSAGE_LIMIT for p in parts))
        self.assertEqual(sum(p.count("う") for p in parts), 10000)

    def test_snapshot_is_the_production_branch(self):
        def run(*args, cwd):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True, capture_output=True)

        origin, root = self.dir / "origin", self.dir / "root"
        origin.mkdir()
        (root / "repos").mkdir(parents=True)
        run("init", "-b", "master", cwd=origin)
        (origin / "a.txt").write_text("本番")
        run("add", ".", cwd=origin)
        run("commit", "-m", "1", cwd=origin)
        run("clone", str(origin), str(root / "repos/backend"), cwd=root)
        run("checkout", "-b", "feature/x", cwd=root / "repos/backend")
        (root / "repos/backend/a.txt").write_text("作業中")
        (root / "repos/backend/.env").write_text("SECRET=1")
        path = Path(self.call("snapshot", "backend", "--root", str(root))["backend"]["path"])
        self.assertEqual((path / "a.txt").read_text(), "本番")
        self.assertFalse((path / ".env").exists())
        (origin / "a.txt").write_text("次のリリース")
        run("commit", "-am", "2", cwd=origin)
        self.call("snapshot", "backend", "--root", str(root))
        self.assertEqual((path / "a.txt").read_text(), "次のリリース")


class ReadGuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in (".dev/slack-mention/repos/backend", "notes", "repos/backend", "s1/tool-results", "s2/tool-results"):
            (self.root / name).mkdir(parents=True)
        (self.root / "notes/out").symlink_to(self.root / "repos")

    def allowed(self, tool, **args):
        data = {"tool_name": tool, "tool_input": args, "cwd": str(self.root), "transcript_path": str(self.root / "s1.jsonl")}
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        r = subprocess.run(["python3", str(WORKSPACE / ".claude/skills/slack-mention/read-guard.py")],
                           input=json.dumps(data), text=True, capture_output=True, env=env)
        self.assertIn(r.returncode, (0, 2), r.stderr)
        return r.returncode == 0

    def test_search_inside_the_snapshot(self):
        for command in ("rg -n 'a|b$' .dev/slack-mention/repos/backend", "rg -il -g '*.py' -e foo notes",
                        "rg --files .dev/slack-mention/repos", "rg -C3 --glob='*.ts' 'x(y)' notes products", 'rg "free rent" notes'):
            with self.subTest(command):
                self.assertTrue(self.allowed("Bash", command=command))

    def test_everything_else_is_denied(self):
        for command in ("cat notes/a.md", "rg x", "rg x repos/backend", "rg x ~/.ssh", "rg x notes/out", "rg x notes; ls", "rg x notes | head",
                        "rg x notes > a", "rg \"$(id)\" notes", "rg `id` notes", "rg x notes\nid", "rg --pre sh x notes", "rg --pre=sh x notes",
                        "rg -f /etc/passwd notes", "rg --follow x notes", "rg -nL x notes", "rg x notes ../..", "rg -- x /etc", "FOO=1 rg x notes", ""):
            with self.subTest(command):
                self.assertFalse(self.allowed("Bash", command=command))

    def test_read_paths(self):
        self.assertTrue(self.allowed("Read", file_path=str(self.root / "notes/a.md")))
        self.assertTrue(self.allowed("Read", file_path=str(self.root / "s1/tool-results/x.txt")))
        for path in ("s2/tool-results/x.txt", "repos/backend/.env", "notes/../repos/backend/a.py", "notes/out/backend/a.py"):
            with self.subTest(path):
                self.assertFalse(self.allowed("Read", file_path=str(self.root / path)))
        self.assertFalse(self.allowed("Read"))


if __name__ == "__main__":
    unittest.main()
