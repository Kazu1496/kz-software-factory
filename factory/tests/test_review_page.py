"""human-review の PR のレビューページ（pr-review）の材料づくり・next の行・片付けのテスト。

実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from factory.tests.test_factory import JOB_ID, WORKSPACE, FactoryCase

sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import review_page as RP  # noqa: E402

PLAN_BODY = textwrap.dedent("""\
    # plan-be: sample

    ## やること（要約）

    CS が `タスク優先度` を
    登録できるようにする。

    ```mermaid
    flowchart LR
    ```

    ## やらないこと

    - **通知**は送らない
    - Console の編集は変えない
      （上書きのまま）

    ## 受け入れ条件

    | AC | 受け入れ条件 |
    |---|---|
    | AC-1 | 属性を <b>登録</b> できる |
    | AC-2 | 別のタスクの条件 |
    """)

LEDGER = textwrap.dedent("""\
    # 未確定事項

    | ID | 問い | 仮決定 | 根拠 | 状態 | 決定 |
    |---|---|---|---|---|---|
    | P-1 | URL をどうするか | 固定 | 理由 | 確定 | 固定 URL で進める |
    | P-2 | 名義を出すか | 出す | 理由 | 取り下げ | — |
    """)

REVIEW = textwrap.dedent("""\
    VERDICT: PASS

    ## Summary
    - 見た

    ## Findings
    なし

    ## Notes
    - `apps/foo/calc.py:2` の名前は
      `add_numbers` の方が読みやすい
    - ルール同士の食い違いは見当たらない

    ## 波及の範囲
    - 安全の根拠: `add` を呼ぶのは `apps/foo/views.py` だけ（確度 4）
      - 確かめ方: 絞ったテストが通った
    - 問題なしと確かめたもの: API の JSON の形は変わらない（確度 2）
    """)


class RequirementsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.jd = self.root / "work" / "job"
        (self.jd / "spec-v2").mkdir(parents=True)
        (self.jd / "spec-v2" / "plan-be.md").write_text(PLAN_BODY)
        (self.jd / "answers").mkdir()
        (self.jd / "answers" / "A-1.md").write_text(
            "ANSWERED spec-v2\nQUESTIONS: Q-1, Q-2\nMATCHES-PROVISIONAL: yes\nCHANGED: なし\n\n## 答え\n仮決定どおり（空は <ダミー> 扱いしない）\n")
        (self.root / "work" / "open-questions.md").write_text(LEDGER)
        self.job = {"spec_version": 2, "review_round": 3, "reviewers": {"code": "opus", "ux": "sonnet"},
                    "tasks": {"api": {"plan": "plan-be.md", "ac": ["AC-1"]}}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_requirements_come_from_spec_answers_and_ledger(self):
        req = RP.requirements(self.job, "api", self.jd, self.root / "work", fallback_goal="PR のタイトル")
        self.assertEqual(req["goal"], "CS が <code>タスク優先度</code> を 登録できるようにする。")
        # タスクの AC だけ。HTML はエスケープする
        self.assertEqual(req["done"], [{"text": "属性を &lt;b&gt;登録&lt;/b&gt; できる", "src": "plan-be AC-1"}])
        self.assertEqual(req["not_doing"], ["<b>通知</b>は送らない", "Console の編集は変えない （上書きのまま）"])
        self.assertEqual(req["context"], [{"text": "仮決定どおり（空は &lt;ダミー&gt; 扱いしない）", "src": "A-1（Q-1, Q-2）"}])
        self.assertEqual(req["quotes"], [{"label": "台帳 P-1「URL をどうするか」", "text": "固定 URL で進める"}])

    def test_goal_falls_back_to_pr_title(self):
        (self.jd / "spec-v2" / "plan-be.md").write_text("# plan-be\n\n## 受け入れ条件\n\n| AC | 条件 |\n|---|---|\n| AC-1 | x |\n")
        req = RP.requirements(self.job, "api", self.jd, self.root / "work", fallback_goal="足し算を足す")
        self.assertEqual(req["goal"], "足し算を足す")
        self.assertEqual(req["not_doing"], [])

    def test_refactor_plan_without_ac_table_uses_invariants_as_done(self):
        (self.jd / "spec-v2" / "plan-be.md").write_text(
            "# plan-be\n\n## やること\n\n読み込みを速くする。\n\n## 不変条件\n\n"
            "- 画面に出るものは <b>変えない</b>\n- 公開の関数の形は変えない\n\n## 回帰の範囲\n\n- 全体\n")
        self.job["tasks"]["api"]["ac"] = []
        req = RP.requirements(self.job, "api", self.jd, self.root / "work")
        self.assertEqual(req["done"], [{"text": "画面に出るものは &lt;b&gt;変えない&lt;/b&gt;", "src": "plan-be 不変条件"},
                                       {"text": "公開の関数の形は変えない", "src": "plan-be 不変条件"}])

    def test_ac_tables_under_subheadings_are_read(self):
        """「## 受け入れ条件」の下を ### で分け、AC の表を小見出しごとに置いた plan（設計ゲートは通る形）。"""
        (self.jd / "spec-v2" / "plan-be.md").write_text(textwrap.dedent("""\
            # plan: 移行

            ## 受け入れ条件

            書き出し（AC-1）は別の work に切り出した

            ### 変換して入れる（手元のコマンド）

            | AC | 受け入れ条件 |
            |---|---|
            | AC-7 | 数と、入れない行の一覧が出る |
            | AC-8 | 1 つの報告になる |

            ### 突き合わせ（手元のコマンド）

            | AC | 受け入れ条件 |
            |---|---|
            | AC-18 | 両方の数が出る |
            | AC-21 | 時刻に直して入れる |

            ## 外部前提の確認

            | 前提 | 確かめた場所 |
            |---|---|
            | AC-7 | 節の外の行は拾わない |
            """))
        self.job["tasks"] = {"import": {"plan": "plan-be.md", "ac": ["AC-7", "AC-8", "AC-21"]},
                             "verify": {"plan": "plan-be.md", "ac": ["AC-18"]}}
        done = {tid: RP.requirements(self.job, tid, self.jd, self.root / "work")["done"] for tid in self.job["tasks"]}
        self.assertEqual(done["import"], [{"text": "数と、入れない行の一覧が出る", "src": "plan-be AC-7"},
                                          {"text": "1 つの報告になる", "src": "plan-be AC-8"},
                                          {"text": "時刻に直して入れる", "src": "plan-be AC-21"}])
        self.assertEqual(done["verify"], [{"text": "両方の数が出る", "src": "plan-be AC-18"}])

    def test_invariants_and_not_doing_under_subheadings_are_read(self):
        (self.jd / "spec-v2" / "plan-be.md").write_text(
            "# plan-be\n\n## やらないこと\n\n### 画面\n\n- 文言は変えない\n\n"
            "## 不変条件\n\n### API\n\n- 応答の形は変えない\n\n### 画面\n\n- 並びは変えない\n\n## 回帰の範囲\n\n- 全体\n")
        self.job["tasks"]["api"]["ac"] = []
        req = RP.requirements(self.job, "api", self.jd, self.root / "work")
        self.assertEqual([d["text"] for d in req["done"]], ["応答の形は変えない", "並びは変えない"])
        self.assertEqual(req["not_doing"], ["文言は変えない"])

    def test_section_written_as_subheading_ends_at_next_subheading(self):
        (self.jd / "spec-v2" / "plan-be.md").write_text(
            "# plan-be\n\n## やること\n\n口座を登録する。\n\n### やらないこと\n\n- 通知は送らない\n\n### 進め方\n\n- 1 つずつ\n")
        req = RP.requirements(self.job, "api", self.jd, self.root / "work")
        self.assertEqual(req["not_doing"], ["通知は送らない"])

    def test_seeds_read_last_round_and_mark_missing_reviews(self):
        d = self.jd / "review" / "round-3"
        d.mkdir(parents=True)
        (d / "review-code.md").write_text(REVIEW)
        s = RP.seeds(self.job, "api", self.jd, approver_enabled=True)
        code = s["reviews"][0]
        self.assertEqual(code["verdict"], "VERDICT: PASS")
        self.assertEqual(code["findings"], [])
        self.assertEqual(code["notes"][0], "`apps/foo/calc.py:2` の名前は `add_numbers` の方が読みやすい")
        self.assertEqual(code["notes"][-1], "ルール同士の食い違いは見当たらない")  # 次の見出しで Notes が切れる
        self.assertEqual(code["blast_radius"], [
            "安全の根拠: `add` を呼ぶのは `apps/foo/views.py` だけ（確度 4） - 確かめ方: 絞ったテストが通った",
            "問題なしと確かめたもの: API の JSON の形は変わらない（確度 2）"])
        self.assertEqual(s["missing_reviews"], ["ux"])
        self.assertTrue(s["full_pass"])  # 揃っていないときだけ差分全体から指摘を出す
        self.assertIsNone(s["approve"])
        (d / "review-ux.md").write_text(REVIEW)
        self.assertFalse(RP.seeds(self.job, "api", self.jd, approver_enabled=True)["full_pass"])

    def test_previous_head_comes_from_last_post(self):
        d = RP.page_dir(self.jd, "api")
        d.mkdir(parents=True)
        (d / "review.posted.json").write_text(json.dumps({"posts": [{"head": "aaa"}, {"head": "bbb"}]}))
        self.assertEqual(RP.seeds(self.job, "api", self.jd, approver_enabled=False)["previous_head"], "bbb")

    def test_previous_head_falls_back_to_other_job_on_same_pr(self):
        pr = "https://github.com/example/sample-product-backend/pull/17548"
        self.job["tasks"]["api"]["pr"] = pr
        self.assertIsNone(RP.seeds(self.job, "api", self.jd, approver_enabled=False)["previous_head"])
        for slug, head, at, url in (("old", "aaa", "2026-12-02T10:00:00+09:00", pr + "#pullrequestreview-1"),
                                    ("old2", "bbb", "2026-12-03T10:00:00+09:00", pr + "#pullrequestreview-2"),
                                    ("other", "ccc", "2026-12-04T10:00:00+09:00",
                                     "https://github.com/example/sample-product-backend/pull/1#pullrequestreview-3")):
            d = self.root / slug / "job" / "review-page" / "be"
            d.mkdir(parents=True)
            (d / "review.posted.json").write_text(json.dumps({"posts": [{"head": head, "at": at, "url": url}]}))
        # 同じ PR への最後の投稿。別の PR の投稿は見ない
        self.assertEqual(RP.seeds(self.job, "api", self.jd, approver_enabled=False)["previous_head"], "bbb")

    def test_seeds_point_to_decision_logs_that_exist(self):
        self.assertEqual(RP.seeds(self.job, "api", self.jd, approver_enabled=True)["decisions"], [])
        task = self.jd / "tasks" / "api" / "decisions.tsv"
        task.parent.mkdir(parents=True)
        task.write_text("ts\tphase\tdecision\twhy\tevidence\tresult\n")
        approve = self.jd / "approve" / "round-3" / "decisions.tsv"
        approve.parent.mkdir(parents=True)
        approve.write_text(task.read_text())
        (self.jd / "tasks" / "other").mkdir()
        (self.jd / "tasks" / "other" / "decisions.tsv").write_text(task.read_text())  # 別のタスクの分は入れない
        self.assertEqual(RP.seeds(self.job, "api", self.jd, approver_enabled=True)["decisions"],
                         [str(task), str(approve)])

    def test_parse_pr(self):
        self.assertEqual(RP.parse_pr("https://github.com/example/sample-product-backend/pull/17472"),
                         ("example/sample-product-backend", 17472))
        self.assertIsNone(RP.parse_pr("dry-run:release/x→master"))
        self.assertIsNone(RP.parse_pr(None))


class ReviewPageFlowTest(FactoryCase):
    PR = "https://github.com/example/sample-product-backend/pull/9999"

    def setUp(self):
        super().setUp()
        self.pages = Path(self.tmp.name) / "pages"
        self.env["PR_REVIEW_PAGES_DIR"] = str(self.pages)
        os.environ["PR_REVIEW_PAGES_DIR"] = str(self.pages)
        self.procs = []

    def tearDown(self):
        os.environ.pop("PR_REVIEW_PAGES_DIR", None)
        for p in self.procs:
            p.kill()
            p.wait()
        super().tearDown()

    def to_human_review_with_pr(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        # テストは push しないので、GitHub に PR がある job に見せる
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"]["calc"]["pr"] = self.PR
        job["ci"] = {"round": job["review_round"], "failed": {}}  # PR の CI は通った（job ci のテストは test_ci_wait.py）
        path.write_text(json.dumps(job))
        self.restamp()

    def fake_server(self, html):
        """serve-review-page.py の代わり: 生きているプロセスと、その登録。"""
        p = subprocess.Popen(["sleep", "60"])
        self.procs.append(p)
        self.pages.mkdir(exist_ok=True)
        (self.pages / "example__sample-product-backend__9999.json").write_text(json.dumps(
            {"repo": "example/sample-product-backend", "pr": 9999, "url": "http://127.0.0.1:1/", "pid": p.pid, "html": str(html)}))
        return p

    def test_dry_run_pr_gets_no_page(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        self.job("approve-and-open")
        out = self.job("next", JOB_ID).stdout
        self.assertNotIn("review-page", out)
        self.assertIn("wait human", out)
        r = self.job("review-page", JOB_ID, "calc")
        self.assertEqual(r.returncode, 1)
        self.assertIn("GitHub の PR が無い", r.stderr)

    def test_page_data_is_built_and_no_server_is_started(self):
        self.to_human_review_with_pr()
        self.assertIn("review-page calc sonnet", self.job("next", JOB_ID).stdout)

        r = self.job("review-page", JOB_ID, "calc")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Job folder:", r.stdout)  # コストの集計（job cost）が拾う目印
        page = self.work / "job" / "review-page" / "calc"
        # factory はページ（review.html）を書かせず、画面用のデータだけを組み立てさせる
        self.assertIn(f"build-review-page.py --data-only {page / 'content.json'} {page / 'review.html'}", r.stdout)
        self.assertIn(f"Out: {page / 'review.data.json'}", r.stdout)
        self.assertEqual(json.loads((page / "content.json").read_text()),
                         {"overview": {}, "steps": [], "ai_findings": []})  # エージェントが書く欄の雛形だけ（self_pr は factory が入れる）
        content = json.loads((page / "factory.json").read_text())  # factory が入れる欄（組み立てで上に重なる）
        self.assertEqual((content["repo"], content["pr"]), ("example/sample-product-backend", 9999))
        self.assertEqual(content["requirements_source"], "factory_spec")
        self.assertEqual(content["factory_job"], JOB_ID)  # Comment のとき「このあと」（直す / OK）を選ばせる
        self.assertEqual(content["requirements"]["done"], [{"text": "足し算ができる", "src": "plan-be AC-1"}])
        self.assertEqual(content["requirements"]["goal"], "TASK-9002 計算&gt;足し算&gt;足し算を足す")  # plan に要約が無ければ PR のタイトル
        self.assertEqual((content["title"], content["ticket"]), ("TASK-9002 計算>足し算>足し算を足す", "TASK-9002"))  # job のチケットではなく PR の
        seeds = json.loads((page / "seeds.json").read_text())
        self.assertFalse(seeds["full_pass"])
        self.assertEqual(seeds["approve"]["decision"], "APPROVE")
        self.assertEqual(self.job("review-page", JOB_ID, "calc").returncode, 1)  # 二重に頼まない

        out = self.job("next", JOB_ID).stdout
        self.assertIn("wait review-page calc", out)
        self.assertIn("wait human", out)

        (page / "review.html").write_text("<html></html>")  # 単体のページは見ない
        self.assertIn("wait review-page calc", self.job("next", JOB_ID).stdout)

        (page / "review.data.json").write_text("{}")
        out = self.job("next", JOB_ID).stdout
        self.assertNotIn("review-page", out)
        self.assertNotIn("serve-page", out)  # PR ごとのサーバは立てない（ダッシュボードが画面を出す）
        self.assertIn("wait human", out)

    def fake_gh(self, author, me):
        """PR の author と `gh api user` の login を返す偽の gh を PATH の先頭に置く。"""
        d = Path(self.tmp.name) / "fake-gh"
        d.mkdir(exist_ok=True)
        gh = d / "gh"
        gh.write_text('#!/bin/sh\nif [ "$1" = api ]; then echo "%s"; else echo "%s"; fi\n' % (me, author))
        gh.chmod(0o755)
        self.env["PATH"] = f"{d}{os.pathsep}{os.environ['PATH']}"

    def self_pr_of_page(self, author, me):
        self.to_human_review_with_pr()
        self.fake_gh(author, me)
        self.assertEqual(self.job("review-page", JOB_ID, "calc").returncode, 0)
        page = self.work / "job" / "review-page" / "calc"
        return json.loads((page / "factory.json").read_text()).get("self_pr")

    def test_self_pr_is_decided_by_factory_from_author_and_login(self):
        """BOARD-51: author と login が同じなのに self_pr が false のまま残った（#425）。factory.json に factory が入れる。"""
        self.assertIs(self.self_pr_of_page("example", "example"), True)

    def test_self_pr_is_false_when_author_differs(self):
        self.assertIs(self.self_pr_of_page("someone", "example"), False)

    def test_again_keeps_agent_content_and_refreshes_factory_fields(self):
        """同じ round の --again は factory.json だけを入れ直し、エージェントが書いた content.json に触らない。"""
        self.to_human_review_with_pr()
        self.assertEqual(self.job("review-page", JOB_ID, "calc").returncode, 0)
        page = self.work / "job" / "review-page" / "calc"
        written = json.dumps({"self_pr": False, "overview": {"request": {"text": "要約"}}, "steps": [{"label": "calc"}],
                              "ai_findings": [{"title": "指摘"}], "order_note_html": "<p>順</p>"}, ensure_ascii=False)
        (page / "content.json").write_text(written)
        factory = json.loads((page / "factory.json").read_text())
        factory["requirements"] = {"goal": "古い", "done": []}
        (page / "factory.json").write_text(json.dumps(factory, ensure_ascii=False))

        r = self.job("review-page", JOB_ID, "calc", "--again")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((page / "content.json").read_text(), written)
        self.assertEqual(json.loads((page / "factory.json").read_text())["requirements"]["done"],
                         [{"text": "足し算ができる", "src": "plan-be AC-1"}])

    def test_again_in_a_new_round_starts_from_the_skeleton(self):
        """round が変わったあとの --again は、前の round の指摘を残さず雛形から作り直す。"""
        self.to_human_review_with_pr()
        self.assertEqual(self.job("review-page", JOB_ID, "calc").returncode, 0)
        page = self.work / "job" / "review-page" / "calc"
        (page / "content.json").write_text(json.dumps({"ai_findings": [{"title": "前の round の指摘"}]}, ensure_ascii=False))
        path = self.work / "job" / "job.json"
        state = json.loads(path.read_text())
        state["review_round"] += 1
        path.write_text(json.dumps(state, ensure_ascii=False))
        self.restamp()

        r = self.job("review-page", JOB_ID, "calc", "--again")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads((page / "content.json").read_text())["ai_findings"], [])

    def test_done_stops_page_served_before_the_switch(self):
        """移行前に serve-review-page.py で配信していたページは、done で止める。"""
        self.to_human_review_with_pr()
        self.assertEqual(self.job("review-page", JOB_ID, "calc").returncode, 0)
        page = self.work / "job" / "review-page" / "calc"
        server = self.fake_server(page / "review.html")
        self.finish_steps()
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("レビューページを止めた: example/sample-product-backend#9999", r.stdout)
        self.assertIsNotNone(server.wait(timeout=5))

    def test_feedback_round_rebuilds_page_data(self):
        self.to_human_review_with_pr()
        self.assertEqual(self.job("review-page", JOB_ID, "calc").returncode, 0)
        page = self.work / "job" / "review-page" / "calc"
        (page / "review.data.json").write_text("{}")
        server = self.fake_server(page / "review.html")
        # 新しい round（人の指摘で作り直して戻ってきた）を、round を進めて再現する
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["review_round"] += 1
        job["ci"]["round"] = job["review_round"]
        path.write_text(json.dumps(job))
        self.restamp()
        self.assertIn("review-page calc", self.job("next", JOB_ID).stdout)
        r = self.job("review-page", JOB_ID, "calc")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNotNone(server.wait(timeout=5))  # 移行前のサーバが残っていれば止める（古い head は投稿できない）
        self.assertIn("wait review-page calc", self.job("next", JOB_ID).stdout)  # 前の round の data.json は使わない

    def test_cleanup_stops_only_this_jobs_pages(self):
        self.to_human_review_with_pr()
        other = self.fake_server(Path(self.tmp.name) / "elsewhere" / "review.html")  # 人が /pr-review で開いたページ
        self.finish_steps()
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 0)
        r = self.job("cleanup", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(other.poll())


if __name__ == "__main__":
    unittest.main()
