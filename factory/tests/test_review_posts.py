"""人がレビューページ（pr-review）から投稿したものを factory に反映するテスト（job take-review・watch・next・done）。
ページのサーバ（serve-review-page.py）が投稿を組み立てて記録する部分も見る。

実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import http.server
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from factory.tests.test_factory import JOB_ID, WORKSPACE, FactoryCase, sh

sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import review_page as RP  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "serve_review_page", WORKSPACE / ".claude" / "skills" / "pr-review" / "serve-review-page.py")
SERVE = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SERVE)

MUST = "![must](https://img.shields.io/badge/review-must-red.svg)"
ASK = "![ask-badge](https://img.shields.io/badge/review-ask-yellowgreen.svg)"


def post(head, event="COMMENT", intent="fix", at="2026-11-29T10:00:00+09:00", review=True):
    rec = {"head": head, "event": event, "url": f"https://github.com/example/sample-product-backend/pull/9999#review-{at[-14:-6]}",
           "comments": 2, "general": 0, "has_body": True, "undecided": 0, "badges": {"must": 1, "ask": 1},
           "at": at, "jira_done": False, "self_pr": True, "factory_job": JOB_ID, "intent": intent}
    if review:
        rec["review"] = {"body": "全体: 名前をそろえたい", "comments": [
            {"path": "apps/foo/calc.py", "line": 2, "side": "RIGHT", "body": f"{MUST}\n\n負の数で壊れる。`abs` を使わない"},
            {"path": "apps/bar/repo.py", "start_line": 3, "line": 5, "side": "RIGHT", "body": f"{ASK}\n\nここは repo 層に置く？"},
        ]}
    return rec


class PostedCase(FactoryCase):
    """human-review で GitHub に PR がある job（テストは push しないので PR の URL だけ入れる）と、ページの投稿の記録。"""
    PR = "https://github.com/example/sample-product-backend/pull/9999"

    def setUp(self):
        super().setUp()
        self.env["PR_REVIEW_PAGES_DIR"] = str(Path(self.tmp.name) / "pages")

    def to_human_review_with_pr(self, plan=True):
        if not plan:
            self.write_plan = lambda *a, **k: None  # 書いた plan のまま進める
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"]["calc"]["pr"] = self.PR
        job["ci"] = {"round": job["review_round"], "failed": {}}  # PR の CI は通った（job ci のテストは test_ci_wait.py）
        path.write_text(json.dumps(job))
        self.restamp()
        if not plan:
            del self.write_plan

    def write_posts(self, *posts):
        d = RP.page_dir(self.work / "job", "calc")
        d.mkdir(parents=True, exist_ok=True)
        (d / "review.posted.json").write_text(json.dumps({"posts": list(posts)}, ensure_ascii=False))

    def wt_head(self):
        return sh("git", "-C", self.state()["tasks"]["calc"]["worktree"], "rev-parse", "HEAD").stdout.strip()


class TakeReviewTest(PostedCase):
    def test_fix_post_becomes_feedback_with_original_text(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head()))
        nxt = self.job("next", JOB_ID).stdout
        self.assertIn("wait take-review calc", nxt)
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 1)  # 反映するまで done にしない
        r = self.job("take-review", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("calc: Comment（直す）: must 1 / ask 1", r.stdout)
        self.assertIn("WARN calc: 担当パスの外のファイルへの行コメント: apps/bar/repo.py", r.stdout)
        st = self.state()
        self.assertEqual(st["stage"], "building")
        self.assertEqual(st["tasks"]["calc"]["stage"], "rework")
        fb = (self.work / "job" / "feedback-1.md").read_text()
        # 原文のまま（バッジは見出しに移す）。直し方を添える
        self.assertIn("### [must] apps/foo/calc.py:2\n\n負の数で壊れる。`abs` を使わない", fb)
        self.assertIn("### [ask] apps/bar/repo.py:3-5", fb)
        self.assertIn("全体: 名前をそろえたい", fb)
        self.assertIn("ask はコードで答える", fb)
        self.assertNotIn("img.shields.io", fb)
        rec = st["review_posts"]["calc"][0]
        self.assertEqual((rec["verdict"], rec["feedback"]), ("fix", "feedback-1.md"))
        self.assertNotIn("take-review", self.job("next", JOB_ID).stdout)  # 一度反映したものは出ない

    def test_ok_post_is_recorded_and_done_stays_human(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", review=False))
        r = self.job("take-review", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("全 PR が OK。before-done", r.stdout)
        self.assertEqual(self.state()["stage"], "human-review")  # done は人が決める
        self.assertIn("全 PR が OK", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("take-review", JOB_ID).returncode, 1)  # もう反映するものは無い
        self.finish_steps()
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_comment_without_intent_needs_human_choice(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), intent=None))
        r = self.job("take-review", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("calc=fix|ok", r.stderr)
        self.assertEqual(self.job("take-review", JOB_ID, "calc=maybe").returncode, 2)
        r = self.job("take-review", JOB_ID, "calc=ok")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["review_posts"]["calc"][0]["verdict"], "ok")

    def next_only_post(self, intent="fix"):
        p = post(self.wt_head(), intent=intent)
        p["badges"] = {"next": 1}
        p["review"]["comments"] = [{"path": "apps/foo/calc.py", "line": 2, "side": "RIGHT",
                                    "body": "![next](https://img.shields.io/badge/review-next-blue.svg)\n\n大文字も拾いたい"}]
        return p

    def test_next_only_fix_is_refused_until_human_chooses(self):
        """Generic regression contract; fixtures are fictional."""
        self.to_human_review_with_pr()
        self.write_posts(self.next_only_post())
        r = self.job("take-review", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("calc=fix|ok", r.stderr)
        self.assertEqual(self.state()["stage"], "human-review")

    def test_post_without_badges_is_refused_until_human_chooses(self):
        self.to_human_review_with_pr()
        p = post(self.wt_head())
        del p["badges"]
        self.write_posts(p)
        self.assertEqual(self.job("take-review", JOB_ID).returncode, 1)

    def assert_fixes_next_too(self, *args):
        r = self.job("take-review", JOB_ID, *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["stage"], "building")
        fb = (self.work / "job" / "feedback-1.md").read_text()
        self.assertIn("next も直す", fb)
        self.assertNotIn("next は直さない", fb)

    def test_fix_next_on_page_fixes_next_too(self):
        self.to_human_review_with_pr()
        self.write_posts(self.next_only_post("fix_next"))
        self.assert_fixes_next_too()

    def test_fix_override_fixes_next_too(self):
        self.to_human_review_with_pr()
        self.write_posts(self.next_only_post())
        self.assert_fixes_next_too("calc=fix")

    def test_next_only_ok_override_is_recorded_as_ok(self):
        self.to_human_review_with_pr()
        self.write_posts(self.next_only_post())
        r = self.job("take-review", JOB_ID, "calc=ok")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["review_posts"]["calc"][0]["verdict"], "ok")

    def test_ok_override_keeps_a_decided_fix_post_of_the_same_task(self):
        """人の答えは聞いた投稿（next だけ）にだけ当たり、同じタスクの must 付きの「直す」は直すのまま。"""
        self.to_human_review_with_pr()
        nxt = self.next_only_post()
        nxt["at"] = "2026-11-29T11:00:00+09:00"
        self.write_posts(post(self.wt_head()), nxt)
        r = self.job("take-review", JOB_ID, "calc=ok")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([x["verdict"] for x in self.state()["review_posts"]["calc"]], ["fix", "ok"])
        self.assertEqual(self.state()["stage"], "building")

    def test_watch_tells_each_post_once(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head()))
        out = self.job("watch", "--once").stdout
        self.assertIn(f"{JOB_ID} calc POSTED Comment（直す）: must 1 / ask 1", out)
        self.assertIn(f"job take-review {JOB_ID} で反映", out)
        self.assertNotIn("POSTED", self.job("watch", "--once").stdout)

    def test_watch_tells_review_ok_once_until_before_done(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", review=False))
        self.assertNotIn("REVIEW-OK", self.job("watch", "--once").stdout)  # 反映するまでは知らせない
        self.assertEqual(self.job("take-review", JOB_ID).returncode, 0)
        out = self.job("watch", "--once").stdout
        self.assertIn(f"{JOB_ID} REVIEW-OK（before-done: ", out)
        self.assertNotIn("REVIEW-OK", self.job("watch", "--once").stdout)

    def test_watch_tells_review_ok_again_only_in_a_new_round(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", review=False))
        self.assertEqual(self.job("take-review", JOB_ID).returncode, 0)
        self.assertIn("REVIEW-OK", self.job("watch", "--once").stdout)
        # 同じ round で OK をもう一度反映しても知らせ直さない
        again = post(self.wt_head(), event="APPROVE", intent="ok", review=False)
        again["at"] = "2026-12-01T12:00:00+09:00"
        again["url"] += "-2"
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", review=False), again)
        r = self.job("take-review", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("REVIEW-OK", self.job("watch", "--once").stdout)
        # 作り直して round が上がったら、OK になり直したところでもう一度知らせる
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["review_round"] += 1
        path.write_text(json.dumps(job))
        self.assertIn("REVIEW-OK", self.job("watch", "--once").stdout)

    def test_watch_does_not_tell_review_ok_while_before_done_runs(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", review=False))
        self.assertEqual(self.job("take-review", JOB_ID).returncode, 0)
        self.assertEqual(self.job("step", JOB_ID, "before-done", "start").returncode, 0)
        self.assertNotIn("REVIEW-OK", self.job("watch", "--once").stdout)

    def test_watch_tells_the_next_step_after_the_first_is_done(self):
        """テストチケットを済ませると、feature 環境を回すよう知らせる（1 回だけ）。"""
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", review=False))
        self.assertEqual(self.job("take-review", JOB_ID).returncode, 0)
        self.assertIn("REVIEW-OK（before-done: テストチケット）", self.job("watch", "--once").stdout)
        self.assertEqual(self.job("step", JOB_ID, "before-done", "done", input="TEST REVIEW\n").returncode, 0)
        out = self.job("watch", "--once").stdout
        self.assertIn(f"REVIEW-OK（before-done: feature 環境）: /sample-feature-env {JOB_ID}", out)
        self.assertNotIn("REVIEW-OK", self.job("watch", "--once").stdout)

    def test_watch_does_not_tell_review_ok_after_before_done(self):
        self.to_human_review_with_pr()
        self.write_posts(post(self.wt_head(), event="APPROVE", intent="ok", review=False))
        self.assertEqual(self.job("take-review", JOB_ID).returncode, 0)
        self.finish_steps()
        self.assertNotIn("REVIEW-OK", self.job("watch", "--once").stdout)

    def test_take_review_only_in_human_review(self):
        self.to_reviewing()
        r = self.job("take-review", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("human-review の job だけ", r.stderr)


class WidenOwnedTest(PostedCase):
    def test_feedback_accepts_added_owned_path_and_gate_uses_it(self):
        self.to_human_review_with_pr()
        self.write_plan(owned="apps/foo/*, apps/bar/repo.py")
        r = self.job("feedback", JOB_ID, "calc", input="repo 層の関数も直す\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("calc の担当パスに apps/bar/repo.py を足した", r.stdout)
        st = self.state()
        self.assertEqual(st["tasks"]["calc"]["owned"], ["apps/foo/*", "apps/bar/repo.py"])
        self.assertEqual(st["spec_version"], 2)

    def test_feedback_refuses_removed_owned_path(self):
        self.write_plan(owned="apps/foo/*, apps/baz/*")
        self.to_human_review_with_pr(plan=False)
        self.write_plan(owned="apps/foo/*")
        r = self.job("feedback", JOB_ID, "calc", input="x\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("担当パスの追加", r.stderr)


class ServePostTest(unittest.TestCase):
    META = {"repo": "example/sample-product-backend", "pr": 9999, "head": "abc", "factory_job": JOB_ID, "self_pr": True,
            "findings": [{"id": "a01", "path": "apps/foo/calc.py", "line": 2, "side": "R", "badge": "must", "body": "AI の本文"}]}

    def test_comment_on_factory_page_keeps_chosen_intent(self):
        state = {"ai": {"a01": {"decision": "accept", "text": "直した本文"}}, "submit": {"main": {"event": "APPROVE", "intent": "ok"}}}
        built = SERVE.build_review(self.META, state)
        self.assertEqual(built["payload"]["event"], "COMMENT")  # 自分の PR は Comment だけ
        self.assertEqual(built["intent"], "ok")
        self.assertEqual(built["payload"]["comments"][0]["body"], f"{MUST}\n\n直した本文")

    def test_intent_follows_event_and_is_none_outside_factory(self):
        meta = {**self.META, "self_pr": False}
        self.assertEqual(SERVE.build_review(meta, {"submit": {"main": {"event": "REQUEST_CHANGES", "intent": "ok"}}})["intent"], "fix")
        self.assertEqual(SERVE.build_review(meta, {"submit": {"main": {"event": "APPROVE"}}})["intent"], "ok")
        self.assertIsNone(SERVE.build_review(meta, {"submit": {"main": {"event": "COMMENT"}}})["intent"])
        plain = {k: v for k, v in meta.items() if k != "factory_job"}
        self.assertIsNone(SERVE.build_review(plain, {"submit": {"main": {"event": "COMMENT", "intent": "fix"}}})["intent"])


class ServeRoundsTest(unittest.TestCase):
    """作り直しをまたぐ投稿: 投稿したものは state から外れ、差分に無い行への行コメントは GitHub に送る前に止まる。
    gh は偽物（PR は open・head は meta と同じ・投稿は payload を記録して URL を返す）"""
    REPO = "example/sample-product-backend"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.html = d / "review.html"
        self.html.write_text("<html></html>")
        self.calls = d / "gh-calls"
        self.calls.mkdir()
        bindir = d / "bin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text(
            "#!/bin/sh\n"
            f"calls={self.calls}\n"
            'if [ "$1" = pr ]; then cat "$calls/head"; echo " OPEN"; exit 0; fi\n'
            'while [ $# -gt 0 ]; do if [ "$1" = --input ]; then n=$(ls "$calls" | grep -c payload); cp "$2" "$calls/payload$n.json"; fi; shift; done\n'
            'echo https://github.com/example/sample-product-backend/pull/9999#pullrequestreview-1\n')
        gh.chmod(0o755)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{bindir}:{old_path}"
        self.addCleanup(os.environ.__setitem__, "PATH", old_path)
        self.server = None

    def serve(self, head, diff_lines):
        """ページを（作り直して）配信し直す。state のファイルはそのまま読み直す"""
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        (self.calls / "head").write_text(head)
        meta = {"repo": self.REPO, "pr": 9999, "head": head, "factory_job": JOB_ID, "self_pr": True,
                "files": sorted(diff_lines), "diff_lines": diff_lines, "findings": []}
        handler = type("H", (SERVE.Handler,), {"html_path": self.html, "meta": meta,
                                               "state": SERVE.State(self.html.with_suffix(".state.json"))})
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.server_address[1]}{path}",
                                     data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def line(self, key, file, line, text):
        status, _ = self.call("/save", {"kind": "lines", "id": key, "value": {
            "step": key.split("_")[0], "idx": 1, "file": file, "line": line, "side": "R", "badge": "must", "text": text}})
        self.assertEqual(status, 200)

    def submit(self, body="全体", comments=1):
        self.call("/save", {"kind": "submit", "id": "main", "value": {"event": "COMMENT", "intent": "fix", "body": body}})
        return self.call("/post", {"event": "COMMENT", "intent": "fix", "comments": comments, "body": bool(body)})

    def payloads(self):
        return [json.loads(p.read_text()) for p in sorted(self.calls.glob("payload*.json"))]

    def test_posted_line_comments_are_not_resent_after_rebuild(self):
        self.serve("h1", {"apps/a.py": {"R": [1, 2], "L": []}, "apps/sukima/repo_impl.py": {"R": [3], "L": []}})
        self.line("s02_1", "apps/sukima/repo_impl.py", 3, "ここは消す")
        status, rec = self.submit()
        self.assertEqual(status, 200, rec)
        state = json.loads(self.html.with_suffix(".state.json").read_text())
        self.assertEqual((state["lines"], state["ai"], state["submit"]), ({}, {}, {}))
        self.assertEqual(state["archived"][0]["lines"]["s02_1"]["text"], "ここは消す")
        self.assertEqual(state["archived"][0]["head"], "h1")

        # 作り直しで repo_impl.py が差分から消えた。次の投稿には今回の行コメントだけが載る
        self.serve("h2", {"apps/a.py": {"R": [1, 2], "L": []}})
        self.line("s01_1", "apps/a.py", 2, "OK")
        status, rec = self.submit(body="セルフレビューOK")
        self.assertEqual(status, 200, rec)
        second = self.payloads()[1]
        self.assertEqual([c["path"] for c in second["comments"]], ["apps/a.py"])
        self.assertEqual(second["body"], "セルフレビューOK")
        self.assertEqual(second["commit_id"], "h2")

    def test_line_not_in_diff_is_stopped_before_github(self):
        self.serve("h2", {"apps/a.py": {"R": [1, 2], "L": [5]}})
        self.line("s02_1", "apps/sukima/repo_impl.py", 3, "前のラウンドの must")
        self.line("s01_1", "apps/a.py", 7, "行がずれた")
        self.line("s01_2", "apps/a.py", 2, "これは差分にある")
        status, res = self.submit(comments=3)
        self.assertEqual(status, 409)
        self.assertIn("差分に無い行への行コメントが 2 件", res["error"])
        self.assertEqual(sorted(x["id"] for x in res["stale"]), ["s01_1", "s02_1"])
        self.assertIn("ファイルが PR の差分にありません", next(x for x in res["stale"] if x["id"] == "s02_1")["reason"])
        self.assertEqual(self.payloads(), [])  # GitHub には送っていない

        # ページの「消す」と同じ: 消せば投稿できる
        for key in ("s01_1", "s02_1"):
            self.assertEqual(self.call("/save", {"kind": "lines", "id": key, "value": None})[0], 200)
        status, rec = self.submit(comments=1)
        self.assertEqual(status, 200, rec)
        self.assertEqual([c["line"] for c in self.payloads()[0]["comments"]], [2])

    def test_old_page_without_diff_lines_checks_files_only(self):
        meta = {"files": ["apps/a.py"]}
        state = {"lines": {"x": {"file": "apps/a.py", "line": 99, "text": "t"}, "y": {"file": "apps/b.py", "line": 1, "text": "t"},
                           "z": {"file": "apps/b.py", "line": 1, "text": "  "}}}
        self.assertEqual([x["id"] for x in SERVE.stale_lines(meta, state)], ["y"])

    def test_archive_keeps_what_changed_while_posting(self):
        st = SERVE.State(Path(self.tmp.name) / "s.state.json")
        st.put("lines", "a", {"text": "投稿した"})
        posted = st.snapshot()
        st.put("lines", "b", {"text": "投稿中に書いた"})
        st.put("notes", "s01", {"text": "メモ"})
        st.archive_posted({"head": "h1"}, posted)
        snap = st.snapshot()
        self.assertEqual(list(snap["lines"]), ["b"])
        self.assertEqual(list(snap["notes"]), ["s01"])
        self.assertEqual(list(SERVE.State(st.path).snapshot()["archived"][0]["lines"]), ["a"])


class PostTextTest(unittest.TestCase):
    def test_verdict_and_summary(self):
        self.assertEqual(RP.verdict_of({"event": "APPROVE"}), "ok")
        self.assertEqual(RP.verdict_of({"event": "REQUEST_CHANGES"}), "fix")
        self.assertIsNone(RP.verdict_of({"event": "COMMENT"}))
        self.assertEqual(RP.verdict_of({"event": "COMMENT", "intent": "ok"}), "ok")
        self.assertEqual(RP.post_summary({"event": "COMMENT", "badges": {"imo": 2, "must": 1}}), "Comment（未選択）: must 1 / imo 2")

    def test_feedback_text_without_recorded_review(self):
        text = RP.feedback_text("calc", "https://x/pull/1", post("abcdef0", review=False), ["apps/foo/*"])
        self.assertIn("投稿の URL を開いて読む", text)


if __name__ == "__main__":
    unittest.main()
