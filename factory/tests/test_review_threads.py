"""人の PR レビュー（行コメント）と作り直しの結び付け・スレッドへの返信のテスト。

gh は呼ばない: 純粋な部分（review_threads.py）を直接と、PATH の先頭に置いた偽の gh（呼ばれた引数を記録し、用意した JSON を返す）で流す。
実行: factory/tests/run.sh
"""

import json
import os
import stat
import sys
import textwrap
import unittest
from pathlib import Path

from test_factory import JOB_ID, FactoryCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import review_threads as RT  # noqa: E402

PR = "https://github.com/example/sample-product-backend/pull/9999"

COMMENTS = [
    {"id": 101, "in_reply_to_id": None, "pull_request_review_id": 7, "path": "apps/foo/calc.py", "line": 2,
     "original_line": 2, "body": "![nits](https://example.com/nits.png) 型ヒントを付けたい", "html_url": f"{PR}#discussion_r101"},
    {"id": 102, "in_reply_to_id": None, "pull_request_review_id": 7, "path": "apps/foo/__init__.py", "line": 1,
     "original_line": 1, "body": "![imo](https://example.com/imo.png) 再エクスポートは別 PR で", "html_url": f"{PR}#discussion_r102"},
    {"id": 103, "in_reply_to_id": 101, "pull_request_review_id": 7, "path": "apps/foo/calc.py", "line": 2,
     "original_line": 2, "body": "返信", "html_url": f"{PR}#discussion_r103"},
    {"id": 90, "in_reply_to_id": None, "pull_request_review_id": 5, "path": "apps/foo/calc.py", "line": 1,
     "original_line": 1, "body": "前のレビュー", "html_url": f"{PR}#discussion_r90"},
]

RESPONSES = textwrap.dedent("""\
    ## 指摘への対応
    ### C-101 対応
    - `add` の引数と戻り値に int の型ヒントを追加

    ### C-102 見送り
    - 再エクスポートの整理は担当パスの外のため別サブタスク TASK-9003 で対応
    """)

FAKE_GH = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    d = os.environ["FAKE_GH_DIR"]
    args = sys.argv[1:]
    with open(os.path.join(d, "calls.jsonl"), "a") as f:
        f.write(json.dumps(args, ensure_ascii=False) + "\\n")
    path = next((a for a in args if a.startswith("repos/")), "")
    if args[:1] == ["api"] and "-X" in args and path.endswith("/replies"):
        n = sum(1 for _ in open(os.path.join(d, "calls.jsonl")))
        print(5000 + n)
    elif args[:1] == ["api"] and path.endswith("/comments"):
        for c in json.load(open(os.path.join(d, "comments.json"))):
            print(json.dumps(c, ensure_ascii=False))
    elif args[:1] == ["api"] and "/reviews/" in path:
        print(json.dumps({"id": int(path.rsplit("/", 1)[1]), "body": "全体: 小さな指摘だけ", "state": "COMMENTED"}, ensure_ascii=False))
    elif args[:2] == ["api", "graphql"] and any("resolveReviewThread" in a for a in args):
        print(json.dumps({"data": {"resolveReviewThread": {"thread": {"isResolved": True}}}}))
    elif args[:2] == ["api", "graphql"]:
        for cid in (101, 102, 90):
            print(json.dumps({"id": f"PRRT_{cid}", "isResolved": False, "comment": cid}))
    elif args[:2] == ["pr", "edit"]:
        pass
    else:
        sys.exit("fake gh: 知らない呼び出し " + " ".join(args))
    """)


class ThreadsUnitTest(unittest.TestCase):
    def test_select_skips_replies_linked_and_older_reviews(self):
        rid, picked = RT.select_comments(COMMENTS)
        self.assertEqual(rid, 7)
        self.assertEqual([c["id"] for c in picked], [102, 101])  # パス・行の順。103 は返信、90 は前のレビュー
        rid, picked = RT.select_comments(COMMENTS, linked={"101": {}, "102": {}})
        self.assertEqual((rid, [c["id"] for c in picked]), (5, [90]))
        self.assertEqual(RT.select_comments(COMMENTS, review_id=5)[1][0]["id"], 90)
        self.assertEqual(RT.select_comments([c for c in COMMENTS if c["id"] == 103]), (None, []))

    def test_feedback_text_keeps_original_and_ids(self):
        _, picked = RT.select_comments(COMMENTS)
        text = RT.feedback_text(PR, 7, "全体のコメント", picked, note="急ぎ")
        self.assertIn("## C-101 `apps/foo/calc.py:2`", text)
        self.assertIn("![nits](https://example.com/nits.png) 型ヒントを付けたい", text)
        self.assertIn("## 全体コメント\n\n全体のコメント", text)
        self.assertIn("## 補足（設計セッション）\n\n急ぎ", text)

    def test_parse_and_reply_body(self):
        resp = RT.parse_responses("STATUS: READY\n\n" + RESPONSES + "\n## Log\n- x\n")
        self.assertEqual(resp["101"], {"kind": "対応", "items": ["`add` の引数と戻り値に int の型ヒントを追加"]})
        self.assertEqual(RT.reply_body(resp["101"]), "- `add` の引数と戻り値に int の型ヒントを追加\n")
        self.assertEqual(RT.reply_body({"kind": "見送り", "items": ["A のため", "B で対応"]}), "- 見送り: A のため\n- B で対応\n")
        self.assertEqual(RT.parse_responses("## Log\n"), {})

    def test_problems(self):
        threads = {"101": {"path": "apps/foo/calc.py", "line": 2}, "102": {"path": "apps/foo/__init__.py", "line": 1}}
        self.assertEqual(RT.problems(threads, RESPONSES), [])
        missing = RT.problems(threads, "## 指摘への対応\n### C-101 対応\n- 型ヒントを追加\n")
        self.assertEqual(len(missing), 1)
        self.assertIn("C-102", missing[0])
        bad = RT.problems({"101": threads["101"]}, "## 指摘への対応\n### C-101 直した\n- 型ヒントを追加しました。\n- 型を付けた\n")
        self.assertEqual(len(bad), 3)  # 見出しの種類と、体言止めでない 2 点
        self.assertIn("体言止め", bad[1])
        empty = RT.problems({"101": threads["101"]}, "## 指摘への対応\n### C-101 対応\n")
        self.assertIn("箇条書き", empty[0])

    def test_taigen(self):
        for ok in ("型ヒントを追加", "別サブタスク TASK-9003 で対応", "担当パスの外のため見送り", "`foo.py` の import を整理"):
            self.assertFalse(RT.not_taigen(ok), ok)
        for ng in ("追加しました", "追加した。", "直します", "対応する", "必要ない", "仕様だ"):
            self.assertTrue(RT.not_taigen(ng), ng)

    def test_pending_replies_skip_replied(self):
        threads = {"101": {"replied": None}, "102": {"replied": {"id": "1"}}}
        self.assertEqual([cid for cid, *_ in RT.pending_replies(threads, RESPONSES)], ["101"])

    def test_resolve_only_deferrals_to_a_ticket(self):
        pats = [r"TASK-\d+", r"BUG-\d+", r"REQ-\d+"]
        threads = {"101": {"replied": None}, "102": {"replied": None}}
        self.assertEqual([(cid, res) for cid, _, res in RT.pending_replies(threads, RESPONSES, pats)],
                         [("101", False), ("102", True)])
        self.assertTrue(RT.defers_to_ticket({"kind": "見送り", "items": ["BUG-12 で対応"]}, pats))
        self.assertFalse(RT.defers_to_ticket({"kind": "見送り", "items": ["既存の書き方に合わせるため見送り"]}, pats))
        self.assertFalse(RT.defers_to_ticket({"kind": "対応", "items": ["TASK-9003 の仕様どおりに変更"]}, pats))
        self.assertFalse(RT.defers_to_ticket({"kind": "見送り", "items": ["XTASK-1 は別物"]}, pats))
        self.assertTrue(RT.defers_to_ticket({"kind": "見送り", "items": ["DEMO-3 で対応"]}, [r"DEMO-\d+"]))
        done = {"101": {"replied": {"resolve": False}}, "102": {"replied": {"resolve": True}},
                "103": {"replied": {"resolve": True}, "resolved": {"at": "x"}}, "104": {"replied": None}}
        self.assertEqual(RT.to_resolve(done), ["102"])


class ThreadsFlowTest(FactoryCase):
    def setUp(self):
        super().setUp()
        self.gh = Path(self.tmp.name) / "fake-gh"
        self.gh.mkdir()
        (self.gh / "gh").write_text(FAKE_GH)
        (self.gh / "gh").chmod((self.gh / "gh").stat().st_mode | stat.S_IEXEC)
        (self.gh / "comments.json").write_text(json.dumps(COMMENTS, ensure_ascii=False))
        self.env["PATH"] = f"{self.gh}{os.pathsep}{self.env['PATH']}"
        self.env["FAKE_GH_DIR"] = str(self.gh)

    def calls(self):
        log = self.gh / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def to_human_review_with_pr(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"]["calc"]["pr"] = PR  # GitHub に PR がある job に見せる
        path.write_text(json.dumps(job))
        self.restamp()

    def rebuild_until_gate(self, responses):
        """作り直し: builder が直してコミットし、build.md を書く。`task gate` の結果を返す。"""
        r = self.job("task", JOB_ID, "calc", "build")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.rounds = getattr(self, "rounds", 0) + 1
        self.commit({"apps/foo/calc.py": f"def add(a: int, b: int) -> int:  # {self.rounds}\n    return a + b\n"}, "直す")
        self.write_build()
        if responses:
            with open(self.work / "job" / "tasks" / "calc" / "build.md", "a") as f:
                f.write("\n" + responses)
        return self.job("task", JOB_ID, "calc", "gate")

    def back_to_human_review(self):
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"),
                     ("gate-integration",), ("advance", JOB_ID, "reviewing")):
            r = self.job(*args)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.write_review("VERDICT: PASS")
        self.assertIn("advance human-review", self.job("next", JOB_ID).stdout)  # 前の APPROVE を引き継ぐ（spec の版が同じ）
        return self.job("advance", JOB_ID, "human-review")

    def test_link_respond_reply_once(self):
        self.to_human_review_with_pr()
        r = self.job("feedback", JOB_ID, "--from-review", PR, input="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("C-101, C-102", r.stdout.replace("C-102, C-101", "C-101, C-102"))
        job = self.state()
        self.assertEqual(job["stage"], "building")
        self.assertEqual(job["tasks"]["calc"]["stage"], "rework")
        self.assertEqual(sorted(job["review_threads"]), ["101", "102"])
        th = job["review_threads"]["101"]
        self.assertEqual((th["task"], th["pr"], th["review"], th["feedback"], th["replied"]),
                         ("calc", PR, 7, "feedback-1.md", None))
        fb = (self.work / "job" / "feedback-1.md").read_text()
        self.assertIn("## C-101 `apps/foo/calc.py:2`", fb)
        self.assertIn("全体: 小さな指摘だけ", fb)
        self.assertNotIn("前のレビュー", fb)

        # 対応が無い・体言止めでない build.md は gate に進めない
        r = self.rebuild_until_gate("")
        self.assertEqual(r.returncode, 1)
        self.assertIn("C-101", r.stderr)
        self.assertIn("C-102", r.stderr)
        bad = RESPONSES.replace("型ヒントを追加", "型ヒントを追加しました")
        (self.work / "job" / "tasks" / "calc" / "build.md").write_text(
            (self.work / "job" / "tasks" / "calc" / "build.md").read_text() + "\n" + bad)
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 1)
        self.assertIn("体言止め", r.stderr)
        self.write_build()
        with open(self.work / "job" / "tasks" / "calc" / "build.md", "a") as f:
            f.write("\n" + RESPONSES)
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 0, r.stderr)

        # push する job（dry でない）で human-review に戻ると、push のあと各スレッドに返信する
        del self.env["FACTORY_DRY_REMOTE"]
        r = self.back_to_human_review()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("calc のスレッドに返信 2 件・resolve 1 件", r.stdout)
        posts = [c for c in self.calls() if "POST" in c]
        self.assertEqual([c[3] for c in posts], [
            "repos/example/sample-product-backend/pulls/9999/comments/101/replies",
            "repos/example/sample-product-backend/pulls/9999/comments/102/replies"])
        self.assertEqual(posts[0][5], "body=- `add` の引数と戻り値に int の型ヒントを追加\n")
        self.assertEqual(posts[1][5], "body=- 見送り: 再エクスポートの整理は担当パスの外のため別サブタスク TASK-9003 で対応\n")
        edit = next(i for i, c in enumerate(self.calls()) if c[:2] == ["pr", "edit"])
        first_post = next(i for i, c in enumerate(self.calls()) if "POST" in c)
        self.assertLess(edit, first_post)  # push・説明の更新のあとに返信
        # 別のチケットに回した見送り（C-102）だけ、返信のあとにスレッドを resolve する。対応した C-101 はしない
        resolves = [c for c in self.calls() if c[:2] == ["api", "graphql"] and any("resolveReviewThread" in a for a in c)]
        self.assertEqual(len(resolves), 1)
        self.assertIn("id=PRRT_102", resolves[0])
        last_post = max(i for i, c in enumerate(self.calls()) if "POST" in c)
        self.assertLess(last_post, self.calls().index(resolves[0]))
        job = self.state()
        self.assertTrue(all(th["replied"] for th in job["review_threads"].values()))
        self.assertEqual(job["review_threads"]["102"]["resolved"]["thread"], "PRRT_102")
        self.assertNotIn("resolved", job["review_threads"]["101"])
        self.assertEqual(job["stage"], "human-review")

        # 同じ指摘に二重に返信しない: もう一度作り直して戻っても、返信済みのスレッドには投稿しない
        self.assertEqual(self.job("feedback", JOB_ID, "--from-review", PR, "7").returncode, 1)  # もう結び付けた
        self.assertEqual(self.job("feedback", JOB_ID, input="命名をそろえる").returncode, 0)
        r = self.rebuild_until_gate("")  # 返信済みのスレッドの対応は要らない
        self.assertEqual(r.returncode, 0, r.stderr)
        before = len([c for c in self.calls() if "POST" in c or c[:2] == ["api", "graphql"]])
        r = self.back_to_human_review()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("返信", r.stdout)
        self.assertEqual(len([c for c in self.calls() if "POST" in c or c[:2] == ["api", "graphql"]]), before)

    def test_dry_job_writes_replies_but_does_not_post(self):
        self.to_human_review_with_pr()
        self.assertEqual(self.job("feedback", JOB_ID, "--from-review", PR, "7").returncode, 0)
        self.assertEqual(self.rebuild_until_gate(RESPONSES).returncode, 0)
        r = self.back_to_human_review()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dry: 投稿しない", r.stdout)
        self.assertEqual([c for c in self.calls() if "POST" in c], [])
        replies = (self.work / "job" / "tasks" / "calc" / "replies.md").read_text()
        self.assertIn("## C-102", replies)
        self.assertIn("- 見送り: 再エクスポートの整理", replies)
        self.assertIn("## C-102（" + PR + "#discussion_r102）（返信のあと resolve する）", replies)
        self.assertNotIn("C-101（" + PR + "#discussion_r101）（返信のあと resolve する）", replies)
        self.assertEqual([c for c in self.calls() if c[:2] == ["api", "graphql"]], [])
        self.assertTrue(all(th["replied"] is None for th in self.state()["review_threads"].values()))

    def test_refuses_pr_outside_job_and_review_without_comments(self):
        self.to_human_review_with_pr()
        r = self.job("feedback", JOB_ID, "--from-review", "https://github.com/example/sample-product-backend/pull/1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("この job の PR ではない", r.stderr)
        r = self.job("feedback", JOB_ID, "--from-review", PR, "8")
        self.assertEqual(r.returncode, 1)
        self.assertIn("結び付けていない行コメントが無い", r.stderr)
        self.assertFalse((self.work / "job" / "feedback-1.md").exists())
        self.assertEqual(self.job("feedback", JOB_ID, "--from-review").returncode, 2)


if __name__ == "__main__":
    unittest.main()
