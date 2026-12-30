"""ダッシュボードのテスト。問いに答える（POST /api/answer）・人待ちの出来事（attention）・favicon は、
サーバを別プロセスで立てて HTTP で叩く。macOS の通知を出すかの判断（Notifier）は関数として確かめる。

実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import importlib.machinery
import importlib.util
import json
import os
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
from pathlib import Path
import unittest
from datetime import datetime
from unittest import mock
import urllib.request

from factory.tests.test_factory import JOB_ID, WORKSPACE
from factory.tests.test_questions import QuestionCase
from factory.tests.test_review_posts import RP, PostedCase, post

DASHBOARD = WORKSPACE / "factory" / "bin" / "dashboard"


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class DashboardServer:
    """ダッシュボードを別プロセスで立てる（テストの job フォルダを見るよう self.env を渡す）。"""

    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.server = subprocess.Popen(["python3", str(DASHBOARD), str(self.port)], env={**self.env, "FACTORY_NO_NOTIFY": "1"},
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    break
            time.sleep(0.1)

    def tearDown(self):
        self.server.terminate()
        self.server.wait()
        super().tearDown()

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=30) as res:
            return res.headers.get("Content-Type"), res.read().decode()

    def jobs(self):
        return json.loads(self.get("/api/jobs")[1])

    def attention(self):
        return [e for j in self.jobs() for e in j["attention"]]


class DashboardAnswerTest(DashboardServer, QuestionCase):
    def post(self, body, origin="same", ctype="application/json"):
        headers = {"Content-Type": ctype}
        if origin == "same":
            headers["Origin"] = f"http://localhost:{self.port}"
        elif origin:
            headers["Origin"] = origin
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/answer", method="POST",
                                     data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as e:
            with e:
                raw = e.read().decode()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {"message": raw}

    def test_matches_answers_question_with_provisional(self):
        self.start()
        self.ask_via_hook()
        code, body = self.post({"job": JOB_ID, "qid": "Q-1", "mode": "matches"})
        self.assertEqual(code, 200, body)
        q = self.state()["questions"]["Q-1"]
        self.assertEqual(q["status"], "ANSWERED")
        self.assertIn("| 確定 | A-1: 仮決定どおり（ダッシュボードから） |", (self.work / "open-questions.md").read_text())

    def test_matches_from_dashboard_is_watched_once(self):
        # 設計セッションの外で答えたので、job を進める人（設計セッション）に知らせる
        self.start()
        self.ask_via_hook("blocking")
        self.job("watch", "--once")  # 問いの起票の知らせは済ませておく
        self.post({"job": JOB_ID, "qid": "Q-1", "mode": "matches"})
        out = self.job("watch", "--until-event").stdout  # 出したら抜ける（張りっぱなしにならない）
        self.assertIn(f"{JOB_ID} A-1 ANSWERED Q-1（ダッシュボードから仮決定どおり）", out)
        self.assertEqual(self.job("watch", "--once").stdout, "")  # 1 度だけ

    def test_reply_hands_answer_to_design_session(self):
        self.start()
        self.ask_via_hook()
        code, body = self.post({"job": JOB_ID, "qid": "Q-1", "mode": "reply", "text": "0 に丸める"})
        self.assertEqual(code, 200, body)
        q = self.state()["questions"]["Q-1"]
        self.assertEqual((q["status"], q["reply"]["summary"]), ("OPEN", "0 に丸める"))
        self.assertIn("REPLY", self.job("watch", "--once").stdout)

    def test_reply_reaches_design_session_and_then_builder(self):
        # 仮決定と違う答えを書いて渡す → 設計セッションに届く → plan を直して answer → builder に届く、を端から端まで
        self.start()
        self.ask_via_hook("blocking")
        self.job("watch", "--once")
        code, body = self.post({"job": JOB_ID, "qid": "Q-1", "mode": "reply", "text": "0 に丸める\n負の数は全部 0 として足す"})
        self.assertEqual(code, 200, body)
        out = self.job("watch", "--until-event").stdout  # 設計セッションの見張りが抜けて知らせる
        self.assertIn(f"{JOB_ID} Q-1 REPLY（plan を直して job answer）: 0 に丸める", out)
        reply = (self.work / "job" / "questions" / "Q-1.reply.md").read_text()
        self.assertIn("負の数は全部 0 として足す", reply)  # 2 行目以降も設計セッションに渡る
        self.assertEqual(self.attention(), [])  # 人の番は終わり、画面の通知から消える
        # 渡したあとに書き直したら、もう一度知らせる
        self.assertEqual(self.post({"job": JOB_ID, "qid": "Q-1", "mode": "reply", "text": "1 に丸める"})[0], 200)
        self.assertIn("Q-1 REPLY（plan を直して job answer）: 1 に丸める", self.job("watch", "--until-event").stdout)
        # 設計セッションが plan を直して答える
        self.change_plan()
        r = self.answer("Q-1", text="1 に丸める。AC-1 を直した")
        self.assertEqual(r.returncode, 0, r.stderr)
        job = self.state()
        self.assertEqual((job["questions"]["Q-1"]["status"], job["tasks"]["calc"]["pending"]), ("ANSWERED", ["A-1"]))
        self.assertEqual(self.job("watch", "--once").stdout, "")  # 設計セッション自身の答えは知らせ返さない
        self.assertIn("1 に丸める", self.job("inbox", JOB_ID, "calc").stdout)  # builder に届く

    def test_refusal_from_job_is_returned(self):
        self.start()
        self.ask_via_hook()
        self.post({"job": JOB_ID, "qid": "Q-1", "mode": "matches"})
        code, body = self.post({"job": JOB_ID, "qid": "Q-1", "mode": "reply", "text": "x"})
        self.assertEqual(code, 409)
        self.assertIn("もう答えてある", body["message"])

    def test_rejects_other_origin_and_non_json(self):
        self.start()
        self.ask_via_hook()
        for origin, ctype in (("https://evil.example", "application/json"), (None, "application/json"),
                              ("same", "text/plain")):
            code, _ = self.post({"job": JOB_ID, "qid": "Q-1", "mode": "matches"}, origin=origin, ctype=ctype)
            self.assertEqual(code, 403, (origin, ctype))
        self.assertEqual(self.state()["questions"]["Q-1"]["status"], "OPEN")

    def test_rejects_unknown_job_and_bad_mode(self):
        self.start()
        self.ask_via_hook()
        self.assertEqual(self.post({"job": "TASK-1/none", "qid": "Q-1", "mode": "matches"})[0], 400)
        self.assertEqual(self.post({"job": JOB_ID, "qid": "Q-1; rm", "mode": "matches"})[0], 400)
        self.assertEqual(self.post({"job": JOB_ID, "qid": "Q-1", "mode": "delete"})[0], 400)

    def test_favicon_is_served_as_svg(self):
        ctype, body = self.get("/favicon.svg")
        self.assertEqual(ctype, "image/svg+xml")
        self.assertIn("<svg", body)

    def test_installable_as_app(self):
        # Chrome・Safari でアプリとしてインストールできる: manifest と、そこに書いた大きさの PNG のアイコン
        _, page = self.get("/")
        self.assertIn('<link rel="manifest" href="/manifest.webmanifest">', page)
        ctype, body = self.get("/manifest.webmanifest")
        self.assertTrue(ctype.startswith("application/manifest+json"))
        manifest = json.loads(body)
        self.assertEqual((manifest["display"], manifest["start_url"]), ("standalone", "/"))
        for icon in manifest["icons"]:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{icon['src']}", timeout=30) as res:
                self.assertEqual(res.headers.get("Content-Type"), "image/png")
                data = res.read()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            w, h = struct.unpack(">II", data[16:24])  # IHDR の幅・高さ
            self.assertEqual(f"{w}x{h}", icon["sizes"])

    def test_attention_lists_open_question_until_human_answers(self):
        self.start()
        self.assertEqual(self.attention(), [])
        self.ask_via_hook("blocking")
        [event] = self.attention()
        self.assertEqual((event["kind"], event["qid"], event["urgent"]), ("question", "Q-1", True))
        self.assertEqual(event["key"], f"{JOB_ID}|Q-1")
        # 違う答えを設計セッションへ渡したら、人の番ではない
        self.post({"job": JOB_ID, "qid": "Q-1", "mode": "reply", "text": "0 に丸める"})
        self.assertEqual(self.attention(), [])

    def test_attention_skips_questions_of_abandoned_job(self):
        self.start()
        self.ask_via_hook("blocking")
        self.assertEqual(self.job("abandon", JOB_ID, input="設計からやり直す").returncode, 0)
        self.assertEqual(self.attention(), [])

    def test_attention_has_needs_human(self):
        self.start()
        self.assertEqual(self.job("task", JOB_ID, "calc", "blocked", input="gate が 3 回落ちた").returncode, 0)
        [event] = self.attention()
        self.assertEqual((event["kind"], event["urgent"]), ("needs-human", True))
        self.assertIn("gate が 3 回落ちた", event["body"])
        self.assertTrue(event["key"].startswith(f"{JOB_ID}|needs-human@"))


class ReviewFixLaneTest(DashboardServer, PostedCase):
    """人の PR レビューが「直す」で終わった job は review_fix（画面の「修正待ち（エージェント）」の列）になり、
    作り直して human-review に戻ったら PR レビューに戻る。"""

    def summary(self):
        [job] = self.jobs()
        return job

    def back_to_human_review(self):
        """作り直しが終わって approver から PR に戻ったところ（ログは advance と同じ形）。"""
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["stage"] = "human-review"
        job["history"].append({"at": now(), "event": f"approving → human-review（PR: calc {self.PR}）"})
        path.write_text(json.dumps(job))
        self.restamp()

    def test_waiting_human_review_is_not_fix(self):
        self.to_human_review_with_pr()
        job = self.summary()
        self.assertIsNone(job["review_fix"])
        self.assertTrue(job["tasks"][0]["review_turn"])  # まだ投稿していない
        self.assertEqual([e["kind"] for e in job["attention"]], ["human-review"])

    def test_untaken_fix_post_waits_for_agent(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), at=now()))
        job = self.summary()
        self.assertEqual(job["review_fix"], {"phase": "take", "tasks": ["calc"]})
        self.assertEqual(job["attention"], [])  # 人はもう投稿した。次はエージェントの番
        self.assertFalse(job["tasks"][0]["review_turn"])

    def test_untaken_ok_post_stays_in_pr_review(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", review=False))
        self.assertIsNone(self.summary()["review_fix"])

    def test_rework_after_take_review_until_back_to_human_review(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head()))
        self.assertEqual(self.job("take-review", JOB_ID).returncode, 0)
        job = self.summary()
        self.assertEqual(job["stage"], "building")
        self.assertEqual(job["review_fix"], {"phase": "rework", "feedback": "feedback-1.md"})
        self.back_to_human_review()
        job = self.summary()
        self.assertIsNone(job["review_fix"])
        self.assertEqual([e["kind"] for e in job["attention"]], ["human-review"])
        self.assertTrue(job["tasks"][0]["review_turn"])  # 作り直して戻ってきた

    def test_rework_after_job_feedback(self):
        self.to_human_review_with_pr()
        self.assertEqual(self.job("feedback", JOB_ID, "calc", input="名前をそろえる").returncode, 0)
        self.assertEqual(self.summary()["review_fix"], {"phase": "rework", "feedback": "feedback-1.md"})

    def test_first_build_and_ai_review_rework_are_not_fix(self):
        self.to_reviewing()
        self.assertIsNone(self.summary()["review_fix"])
        self.write_review("VERDICT: CHANGES")
        r = self.job("advance", JOB_ID, "building")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.summary()["review_fix"])  # AI のレビューの差し戻しは「実装」の列のまま



class ReviewOkLaneTest(DashboardServer, PostedCase):
    """人の PR レビューが全 PR で OK になり（take-review で記録済み）、before-done がまだの job は review_ok
    （画面の「done 前の工程待ち」の列）になる。before-done を done・skip にするか、作り直しになったら外れる。"""

    def summary(self):
        [job] = self.jobs()
        return job

    def take_ok(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", at=now(), review=False))
        r = self.job("take-review", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("全 PR が OK。before-done", r.stdout)

    def test_taken_ok_waits_for_before_done(self):
        self.take_ok()
        job = self.summary()
        step = next(s for s in job["steps"] if s["name"] == "before-done")  # 最初の工程（テストチケット）を待つ
        self.assertEqual(job["review_ok"], {"label": step["label"], "command": step["command"], "state": "pending"})
        self.assertIsNone(job["review_fix"])
        self.assertEqual(job["attention"], [])  # PR を見る番は終わった
        self.assertFalse(job["tasks"][0]["review_turn"])  # レビューボードでも番にしない

    def test_taken_ok_is_not_review_turn_while_before_done_runs(self):
        self.take_ok()
        self.assertEqual(self.job("step", JOB_ID, "before-done", "start").returncode, 0)
        self.assertFalse(self.summary()["tasks"][0]["review_turn"])
        self.finish_steps()
        self.assertFalse(self.summary()["tasks"][0]["review_turn"])  # advance done を待つ間も、PR を見る番ではない

    def test_running_before_done_stays(self):
        self.take_ok()
        self.assertEqual(self.job("step", JOB_ID, "before-done", "start").returncode, 0)
        self.assertEqual(self.summary()["review_ok"]["state"], "running")

    def test_untaken_ok_post_stays_in_pr_review(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", review=False))
        self.assertIsNone(self.summary()["review_ok"])

    def test_before_done_done_or_skipped_leaves_lane(self):
        self.take_ok()
        self.finish_steps()
        job = self.summary()
        self.assertIsNone(job["review_ok"])  # advance done を待つ PR レビューの列に戻る
        self.assertEqual([e["kind"] for e in job["attention"]], ["human-review"])
        r = self.job("step", JOB_ID, "before-done", "skip", input="テストは別チケットで\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.summary()["review_ok"])

    def test_rework_after_ok_leaves_lane(self):
        self.take_ok()
        self.assertEqual(self.job("feedback", JOB_ID, "calc", input="名前をそろえる").returncode, 0)
        job = self.summary()
        self.assertIsNone(job["review_ok"])
        self.assertEqual(job["review_fix"], {"phase": "rework", "feedback": "feedback-1.md"})

    def test_rework_by_feedback_after_ok_is_review_turn_again(self):
        self.take_ok()
        self.assertEqual(self.job("feedback", JOB_ID, "calc", input="名前をそろえる").returncode, 0)
        self.assertFalse(self.summary()["tasks"][0]["review_turn"])  # 作り直している間は番ではない
        time.sleep(1)  # 時刻は秒まで。反映した OK より後に human-review へ戻る
        ReviewFixLaneTest.back_to_human_review(self)
        self.assertTrue(self.summary()["tasks"][0]["review_turn"])  # 最後の投稿は OK でも、作り直した PR は見る番

class FakeGhPosted(PostedCase):
    """投稿の gh を偽物にする（pr view は head と OPEN、api --input は payload を写して URL を返す）。サーバより先に PATH を差し替える。"""

    def setUp(self):
        super().setUp()
        self.calls = Path(self.tmp.name) / "gh-calls"
        self.calls.mkdir()
        bindir = Path(self.tmp.name) / "fakebin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text("#!/bin/sh\n"
                      f"calls={self.calls}\n"
                      'if [ "$1" = pr ]; then cat "$calls/head"; echo " OPEN"; exit 0; fi\n'
                      'while [ $# -gt 0 ]; do if [ "$1" = --input ]; then cp "$2" "$calls/payload.json"; fi; shift; done\n'
                      "echo https://github.com/example/sample-product-backend/pull/9999#pullrequestreview-1\n")
        gh.chmod(0o755)
        self.env["PATH"] = f"{bindir}:{self.env.get('PATH', '')}"
        self.env["PR_REVIEW_METRICS_DB"] = str(Path(self.tmp.name) / "metrics.sqlite")


class ReviewApiTest(DashboardServer, FakeGhPosted):
    """レビュー画面の API（/api/review・/api/review/save・/api/review/post）。ページの作業フォルダはビルドが書いた形を置く。"""
    HEAD = "h1"

    def page(self, data=True):
        self.to_human_review_with_pr()
        self.assertEqual(self.job("review-page", JOB_ID, "calc").returncode, 0)
        d = self.work / "job" / "review-page" / "calc"
        if data:
            (d / "review.data.json").write_text(json.dumps({"h1": "足し算", "page": {"head": self.HEAD, "factoryJob": JOB_ID}, "steps": [], "findings": []}))
        (d / "review.meta.json").write_text(json.dumps({
            "repo": "example/sample-product-backend", "pr": 9999, "head": self.HEAD, "factory_job": JOB_ID, "self_pr": False,
            "files": ["apps/foo/calc.py"], "diff_lines": {"apps/foo/calc.py": {"R": [1, 2], "L": []}}, "findings": []}))
        (self.calls / "head").write_text(self.HEAD)
        return d

    def request(self, path, body, origin="same", ctype="application/json", host=None):
        headers = {"Content-Type": ctype}
        if origin == "same":
            headers["Origin"] = f"http://localhost:{self.port}"
        elif origin:
            headers["Origin"] = origin
        if host:
            headers["Host"] = host
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method="POST", data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read().decode() or "{}")

    def review(self, job=JOB_ID, task="calc"):
        q = urllib.parse.urlencode({"job": job, "task": task})
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/review?{q}", timeout=30) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read().decode() or "{}")

    def save(self, kind, doc_id, value, **kw):
        return self.request("/api/review/save", {"job": JOB_ID, "task": "calc", "kind": kind, "id": doc_id, "value": value}, **kw)

    def test_card_has_review_data_and_screen_is_served(self):
        self.page()
        [task] = self.jobs()[0]["tasks"]
        self.assertTrue(task["review_data"])
        self.assertIsNone(task["review_page"])
        self.assertEqual(task["review_title"], "足し算")  # サイドバーの「レビュー」の一覧に出す
        ctype, body = self.get("/dashboard-review.js")
        self.assertIn("javascript", ctype)
        self.assertIn("/api/review/save", body)
        self.assertIn('src="/dashboard-review.js"', self.get("/")[1])

    def test_get_returns_data_state_and_posts(self):
        d = self.page()
        self.write_posts(post(self.HEAD))
        code, body = self.review()
        self.assertEqual(code, 200, body)
        self.assertEqual(body["data"]["h1"], "足し算")
        self.assertEqual(body["state"], {"lines": {}, "notes": {}, "ai": {}, "submit": {}})
        self.assertEqual([p["head"] for p in body["posts"]], [self.HEAD])
        (d / "review.data.json").unlink()
        code, body = self.review()
        self.assertEqual(code, 404)
        self.assertIn("review.data.json", body["error"])

    def edit_job(self, **changes):
        path = self.work / "job" / "job.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), **changes}, ensure_ascii=False))
        self.restamp()

    def test_get_refuses_data_of_an_older_round_until_rebuilt(self):
        d = self.page()
        old = (d / "review.data.json").read_text()
        rnd = json.loads((self.work / "job" / "job.json").read_text())["review_round"]
        self.edit_job(review_round=rnd + 1)  # 作り直して human-review に戻り、データは前の round のまま（#455）
        code, body = self.review()
        self.assertEqual(code, 404)
        self.assertIn("組み直し待ち", body["error"])
        self.assertEqual(self.job("review-page", JOB_ID, "calc").returncode, 0)
        self.assertEqual(self.review()[0], 404)  # 頼んだだけで、まだ書かれていない
        (d / "review.data.json").write_text(old)
        self.assertEqual(self.review()[0], 200)

    def test_get_keeps_serving_when_the_branch_moves_without_rework(self):
        """組み直しが来ない状態（作り直しを通らないコミット・完了した job）では画面を止めない。"""
        self.page()
        wt = json.loads((self.work / "job" / "job.json").read_text())["tasks"]["calc"]["worktree"]
        before = self.wt_head()
        subprocess.run(["git", "-C", wt, "commit", "-q", "--allow-empty", "-m", "TASK-9002 あとから足した"], check=True)
        self.assertNotEqual(self.wt_head(), before)
        self.assertEqual(self.review()[0], 200)
        rnd = json.loads((self.work / "job" / "job.json").read_text())["review_round"]
        self.edit_job(stage="done", review_round=rnd + 1)
        self.assertEqual(self.review()[0], 200)

    def test_take_review_fix_sets_aside_review_data(self):
        d = self.page()
        self.write_posts(post(self.wt_head()))
        self.assertEqual(self.job("take-review", JOB_ID).returncode, 0)
        self.assertFalse((d / "review.data.json").exists())
        self.assertTrue((d / "review.data.prev.json").exists())
        self.assertEqual(self.review()[0], 404)

    def test_unknown_job_task_and_paths_are_refused(self):
        self.page()
        for job, task in (("TASK-1/none", "calc"), (JOB_ID, "nope"), (JOB_ID, "../calc"), (JOB_ID, "calc/../../x"), ("../job", "calc")):
            self.assertEqual(self.review(job, task)[0], 404, (job, task))
            code, _ = self.request("/api/review/save", {"job": job, "task": task, "kind": "notes", "id": "s01", "value": {"text": "x"}})
            self.assertEqual(code, 404, (job, task))

    def test_login_files_are_not_served(self):
        d = self.work / "job" / "acceptance" / "round-1"
        d.mkdir(parents=True)
        for name, code in (("env.md", 200), ("login-url.txt", 404), (".login-url.txt.state.json", 404)):
            (d / name).write_text("x")
            url = f"http://127.0.0.1:{self.port}/api/file?job={JOB_ID}&path=acceptance/round-1/{name}"
            try:
                got = urllib.request.urlopen(url).status
            except urllib.error.HTTPError as e:
                got = e.code
            self.assertEqual(got, code, name)

    def test_save_survives_restart(self):
        d = self.page()
        self.assertEqual(self.save("notes", "s01", {"text": "自分用"})[0], 200)
        self.assertEqual(self.save("lines", "s01_3", {"step": "s01", "idx": 3, "file": "apps/foo/calc.py", "line": 2, "side": "R", "badge": "must", "text": "直す"})[0], 200)
        self.assertEqual(self.save("lines", "s01_3", None)[0], 200)
        self.assertEqual(self.save("ai", "a01", {"fid": "a01", "decision": "accept", "badge": "imo", "text": "本文"})[0], 200)
        state = json.loads((d / "review.state.json").read_text())
        self.assertEqual((state["notes"]["s01"]["text"], state["lines"], state["ai"]["a01"]["decision"]), ("自分用", {}, "accept"))
        # ダッシュボードを再起動しても、書いたものはそのまま読める
        self.server.terminate()
        self.server.wait()
        self.restart()
        self.assertEqual(self.review()[1]["state"]["notes"]["s01"]["text"], "自分用")

    def restart(self):
        self.server = subprocess.Popen(["python3", str(DASHBOARD), str(self.port)], env={**self.env, "FACTORY_NO_NOTIFY": "1"},
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.1)

    def test_writes_need_same_origin_json(self):
        d = self.page()
        for origin, ctype in (("https://evil.example", "application/json"), (None, "application/json"), ("same", "text/plain")):
            self.assertEqual(self.save("notes", "s01", {"text": "x"}, origin=origin, ctype=ctype)[0], 403, (origin, ctype))
        self.assertEqual(self.save("bogus", "s01", {"text": "x"})[0], 400)
        self.assertEqual(self.save("notes", "../x", {"text": "x"})[0], 400)
        self.assertFalse((d / "review.state.json").exists())

    def test_post_needs_loopback_host_and_records(self):
        d = self.page()
        self.save("lines", "s01_3", {"step": "s01", "idx": 3, "file": "apps/foo/calc.py", "line": 2, "side": "R", "badge": "must", "text": "直す"})
        self.save("submit", "main", {"event": "COMMENT", "intent": "fix", "body": "全体"})
        req = {"job": JOB_ID, "task": "calc", "event": "COMMENT", "intent": "fix", "comments": 1, "body": True}
        code, body = self.request("/api/review/post", req, host=f"evil.example:{self.port}")
        self.assertEqual((code, body["error"]), (403, "loopback only"))
        self.assertEqual(self.request("/api/review/post", req, origin="https://evil.example")[0], 403)
        self.assertEqual(self.request("/api/review/post", {**req, "comments": 2})[0], 409)  # 画面の件数と合わない
        self.assertFalse((self.calls / "payload.json").exists())

        code, rec = self.request("/api/review/post", req)
        self.assertEqual(code, 200, rec)
        self.assertEqual((rec["event"], rec["intent"], rec["comments"]), ("COMMENT", "fix", 1))
        payload = json.loads((self.calls / "payload.json").read_text())
        self.assertEqual((payload["commit_id"], payload["body"]), (self.HEAD, "全体"))
        # 記録は job take-review がこれまでどおり読める
        self.assertEqual([p["intent"] for p in RP.posts(self.work / "job", "calc")], ["fix"])
        self.assertEqual(self.review()[1]["state"]["lines"], {})  # 投稿したものは state から外れる
        r = self.job("take-review", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["stage"], "building")


def load_dashboard():
    loader = importlib.machinery.SourceFileLoader("factory_dashboard", str(DASHBOARD))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("factory_dashboard", loader))
    loader.exec_module(module)
    return module


class JobLabelTest(unittest.TestCase):
    """plan の見出しから、work に付けたラベル（S1・A2 など）を取る。"""

    def label(self, specs):
        with tempfile.TemporaryDirectory() as tmp:
            for name, heads in specs.items():
                (Path(tmp) / name).mkdir()
                for i, head in enumerate(heads):
                    (Path(tmp) / name / f"plan-{i}.md").write_text(head + "\n\n## 種別\n（Z9）\n")
            return load_dashboard().job_label(Path(tmp))

    def test_label_at_the_start_of_the_parentheses(self):
        for head, want in (("# plan-be: 依頼の送信（S1・TASK-1）", "S1"), ("# plan-be: 依頼者（A6）", "A6"),
                           ("# plan-be: もとの値を返す（L1 の前・TASK-1）", ""), ("# plan-be: 名前（TASK-1）", ""), ("# plan: 名前", "")):
            with self.subTest(head):
                self.assertEqual(self.label({"spec-v1": [head]}), want)

    def test_uses_the_latest_spec_and_joins_different_labels(self):
        self.assertEqual(self.label({"spec-v2": ["# plan-be: 旧（A1）"], "spec-v10": ["# plan-be: 新（A2）", "# plan-fe: 新（F1）", "# plan-x: 新（A2）"]}), "A2・F1")

    def test_no_spec(self):
        self.assertEqual(self.label({}), "")


class SharedTest(unittest.TestCase):
    """重い計算の使い回し。遅い計算の途中に来た取得が、同じ計算を並べて走らせない。"""

    def setUp(self):
        self.d = load_dashboard()

    def test_concurrent_gets_share_one_computation(self):
        calls = []

        def make():
            calls.append(1)
            time.sleep(0.2)
            return len(calls)

        shared, got = self.d.Shared(make, 60), []
        threads = [threading.Thread(target=lambda: got.append(shared.get())) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(got, [1] * 5)

    def test_recomputes_after_ttl(self):
        make = mock.Mock(side_effect=["a", "b"])
        shared = self.d.Shared(make, 60)
        with mock.patch.object(self.d.time, "monotonic", return_value=100.0) as clock:
            self.assertEqual(shared.get(), "a")
            clock.return_value = 159.0
            self.assertEqual(shared.get(), "a")
            clock.return_value = 161.0
            self.assertEqual(shared.get(), "b")

    def test_zero_ttl_never_returns_a_computation_started_before_the_request(self):
        state, started, calls = {"v": "書く前"}, threading.Event(), []

        def make():
            calls.append(1)
            v = state["v"]
            started.set()
            time.sleep(0.3)
            return v

        shared, late = self.d.Shared(make, 0), []
        first = threading.Thread(target=shared.get)
        first.start()
        started.wait()
        state["v"] = "書いたあと"
        threads = [threading.Thread(target=lambda: late.append(shared.get())) for _ in range(4)]
        for t in threads:
            t.start()
        for t in [first, *threads]:
            t.join()
        self.assertEqual(late, ["書いたあと"] * 4)
        self.assertEqual(len(calls), 2)

    def test_failed_computation_is_retried(self):
        shared = self.d.Shared(mock.Mock(side_effect=[OSError("読めない"), "ok"]), 60)
        with self.assertRaises(OSError):
            shared.get()
        self.assertEqual(shared.get(), "ok")


class NotifierTest(unittest.TestCase):
    """タブが見ていないあいだに新しく起きた出来事だけ、1 回ずつ macOS の通知に出す。"""

    def setUp(self):
        self.d = load_dashboard()
        self.sent = []
        self.n = self.d.Notifier(send=self.sent.append)

    @staticmethod
    def ev(key):
        return {"key": key, "title": key, "body": ""}

    def test_events_present_at_start_are_not_notified(self):
        self.assertEqual(self.n.tick([self.ev("a")]), [])
        self.assertEqual(self.n.tick([self.ev("a")]), [])
        self.assertEqual(self.sent, [])

    def test_new_event_is_notified_once_when_no_browser(self):
        self.n.tick([])
        self.assertEqual([e["key"] for e in self.n.tick([self.ev("a")])], ["a"])
        self.assertEqual(self.n.tick([self.ev("a")]), [])
        self.assertEqual([e["key"] for e in self.sent], ["a"])

    def test_browser_watching_takes_the_event(self):
        self.n.tick([])
        self.n.browser_seen()
        self.assertEqual(self.n.tick([self.ev("a")]), [])
        # タブを閉じたあとも、画面が知らせた出来事は出し直さない
        self.n.last_browser = 0
        self.assertEqual(self.n.tick([self.ev("a"), self.ev("b")]), [self.ev("b")])


class EnsureOpenTest(DashboardServer, QuestionCase):
    """--ensure --open は、もう動いていて見ているタブがあればブラウザを開かない（job のたびにタブを増やさない）。"""

    def status(self):
        return json.loads(self.get("/api/status")[1])

    def test_status_does_not_count_as_a_watching_tab(self):
        self.assertEqual(self.status(), {"dashboard": True, "browser_active": False})
        self.assertEqual(self.status()["browser_active"], False)  # 確かめ自体は印を付けない
        self.get("/api/jobs")  # タブのポーリング
        self.assertEqual(self.status()["browser_active"], True)

    def test_should_open_only_when_started_or_no_tab(self):
        d = load_dashboard()
        env = {k: v for k, v in os.environ.items() if k != "FACTORY_NO_BROWSER"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(d.should_open(True, True, {"browser_active": True}))
            self.assertTrue(d.should_open(True, False, {"browser_active": False}))
            self.assertFalse(d.should_open(True, False, {"browser_active": True}))
            self.assertFalse(d.should_open(False, True, None))
