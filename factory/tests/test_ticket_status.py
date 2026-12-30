"""パックの対応表（product.json の ticket_status）に沿って、job の時点ごとにチケットのステータスを進めるテスト。

本物の sample-product のパックで流す。Jira は叩かない（job は対象と遷移名を出し、進めたら --synced で記録する）。
PR の Approve・マージは、PATH の先頭に置いた偽の gh が返す。
"""

import json
import os
import shutil
import stat
from pathlib import Path

from factory.lib import product as P
from factory.tests.test_factory import JOB_ID, PLAN, FactoryCase

FAKE_GH = """#!/bin/sh
# gh pr view <url> --json ... → $FAKE_GH_DIR/pr-<番号>.json（無ければ pr.json）。fail があれば失敗する
if [ -f "$FAKE_GH_DIR/fail" ]; then echo "To get started with GitHub CLI, please run:  gh auth login" >&2; exit 1; fi
n=$(echo "$3" | sed 's#.*/##')
if [ -f "$FAKE_GH_DIR/pr-$n.json" ]; then cat "$FAKE_GH_DIR/pr-$n.json"; else cat "$FAKE_GH_DIR/pr.json"; fi
"""


class TicketStatusTest(FactoryCase):
    def setUp(self):
        super().setUp()
        self.env.pop("FACTORY_SKIP_TICKET_SYNC")
        gh = Path(self.tmp.name) / "fake-gh"
        gh.mkdir()
        (gh / "gh").write_text(FAKE_GH)
        (gh / "gh").chmod((gh / "gh").stat().st_mode | stat.S_IEXEC)
        self.env["PATH"] = f"{gh}{os.pathsep}{self.env['PATH']}"
        self.env["FAKE_GH_DIR"] = str(gh)
        self.gh = gh
        self.set_pr("OPEN", "")
        # 設計チケットは扱わない work にする（設計チケットを進めるテストは下の test_design_ticket_*・test_done_is_refused_until_the_design_ticket_*）
        self.write_design_records({"none": "テストの work", "at": "t"})

    def write_design_records(self, design):
        (self.work / "design-records.json").write_text(json.dumps(
            {"設計チケット": design, "[DEV] バグ原因": {"ticket": "TASK-9000", "at": "t"}}, ensure_ascii=False))

    def set_pr(self, state, decision, number=None, base="master"):
        (self.gh / (f"pr-{number}.json" if number else "pr.json")).write_text(
            json.dumps({"state": state, "reviewDecision": decision, "baseRefName": base}))

    def write_plan(self, task="calc", owned="apps/foo/*", extra=""):
        # サブタスク TASK-9002 の PR。案件は TASK-9001
        plan = PLAN.format(task=task, owned=owned).replace("| AC | テストチケット |", "| AC | 案件 | テストチケット |") \
            .replace("|---|---|---|---|---|---|---|---|\n", "|---|---|---|---|---|---|---|---|---|\n").replace("| AC-1 | TASK-9100 |", "| AC-1 | TASK-9001 | TASK-9100 |")
        (self.work / "plan-be.md").write_text(plan + extra)

    def write_build(self, status="STATUS: READY"):
        super().write_build(status)
        pr = self.work / "job" / "tasks" / "calc" / "pr.md"
        if "| TASK-9001 |" in (self.work / "plan-be.md").read_text():  # 案件のリンクも「チケット」に
            pr.write_text(pr.read_text().replace("browse/TASK-9002\n", "browse/TASK-9002\nhttps://tickets.example.com/browse/TASK-9001\n", 1))

    def status(self):
        r = self.job("ticket-status", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def to_human_review(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)

    def fake_pr_url(self):
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"]["calc"]["pr"] = "https://github.com/o/backend/pull/42"
        job["ci"] = {"round": job["review_round"], "failed": {}}  # PR の CI は通った（job ci のテストは test_ci_wait.py）
        path.write_text(json.dumps(job, ensure_ascii=False))
        self.restamp()

    def test_create_shows_the_transitions_and_next_waits_for_the_record(self):
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("TASK-9002 → IMPLEMENTATION", r.stdout)
        out = self.status()
        # 親の案件が着手していないとサブタスクを動かせないので、案件を先に出す（パックの order）
        self.assertLess(out.index("TASK-9001（案件"), out.index("TASK-9002（サブタスク"))
        self.assertIn("TASK-9002（サブタスク。タスク calc）: IMPLEMENTATION まで", out)
        self.assertIn("To Do →「着手開始」→ IMPLEMENTATION", out)
        self.assertIn("TASK-9001（案件。タスク calc）: IMPLEMENTATION まで", out)
        # 案件はデザインに進めたら、Jira の自動化が設計チケットを作って IMPLEMENTATION まで進める（遷移させずに待つ）
        self.assertIn("To Do →「設計開始」→ デザイン →（Jira の自動化が進める。遷移させずに待って確かめる: 案件を IMPLEMENTATION まで進める）→ IMPLEMENTATION", out)
        self.assertIn("TASK-9100（テストチケット）: 工程 before-done の skill が進める", out)
        self.assertIn("sync-tickets TASK-9001 TASK-9002", self.job("next", JOB_ID).stdout)
        r = self.job("ticket-status", JOB_ID, "--synced", "TASK-9001")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sync-tickets TASK-9002", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("ticket-status", JOB_ID, "--synced").returncode, 0)
        self.assertNotIn("sync-tickets", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.state()["ticket_sync"]["TASK-9001"]["status"], "IMPLEMENTATION")
        self.assertEqual(self.job("ticket-status", JOB_ID, "--synced").returncode, 1)  # もう無い

    def test_done_is_refused_until_created_targets_are_recorded_then_asks_for_waiting_review(self):
        self.to_human_review()
        self.finish_steps()
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 1)
        self.assertIn("チケットのステータスを進めていない", r.stderr)
        self.job("ticket-status", JOB_ID, "--synced")
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 0, r.stderr)
        # 人の OK: サブタスクは Waiting Review まで。案件は変えない
        self.assertIn("TASK-9002 → Waiting Review", r.stdout)
        out = self.status()
        self.assertIn("IMPLEMENTATION →「レビュー依頼中」→ Waiting Review", out)
        self.assertNotIn("WAITING MERGE", out)

    def test_done_does_not_need_the_task_worktree(self):
        # #462: PR のマージのあとにタスクの worktree が片付けられていても、advance done は Traceback にならない
        self.to_human_review()
        self.finish_steps()
        self.job("ticket-status", JOB_ID, "--synced")
        self.fake_pr_url()
        self.env.pop("FACTORY_DRY_REMOTE")
        wt = self.wt()
        shutil.rmtree(wt)
        self.assertFalse(wt.exists())
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.state()["stage"], "done")

    def test_review_and_merge_come_only_from_github_facts(self):
        self.to_human_review()
        self.finish_steps()
        self.job("ticket-status", JOB_ID, "--synced")
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 0)
        self.job("ticket-status", JOB_ID, "--synced")
        self.fake_pr_url()
        self.set_pr("OPEN", "REVIEW_REQUIRED")
        self.assertNotIn("未反映", self.status())
        self.set_pr("OPEN", "APPROVED")
        out = self.status()
        self.assertIn("TASK-9002（サブタスク。タスク calc）: WAITING MERGE まで", out)
        self.assertIn("TASK-9001（案件。タスク calc）: Waiting Review まで（PR がほかの人のレビューで Approve された）  済み", out)
        self.job("ticket-status", JOB_ID, "--synced")
        self.set_pr("MERGED", "APPROVED")
        out = self.status()
        self.assertIn("TASK-9002（サブタスク。タスク calc）: 完了 まで", out)
        self.assertIn("TASK-9001（案件。タスク calc）: Waiting Review まで（PR がマージされた）  済み", out)  # 先は人が動かす
        # job を省くと、全 job の進めていないチケットを出す
        r = self.job("ticket-status")
        self.assertIn(f"{JOB_ID}  TASK-9002（サブタスク", r.stdout)
        self.assertNotIn("TASK-9001（案件", r.stdout)

    def test_pr_on_the_anken_itself_uses_the_anken_workflow(self):
        PLAN_ANKEN = PLAN  # 案件の欄が無い（空） = PR のチケットが案件
        (self.work / "plan-be.md").write_text(PLAN_ANKEN.format(task="calc", owned="apps/foo/*"))
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        out = self.status()
        self.assertIn("TASK-9002（案件。タスク calc）", out)
        self.assertNotIn("サブタスク", out)

    def done_with_prs(self, prs, sync=True):
        """done の job にして、タスクに PR の URL（{タスク: 番号}）を入れ、done までの行き先を記録したことにする。"""
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["stage"] = "done"
        if sync:
            job.setdefault("ticket_sync", {})  # この仕組みのあとに作った job
        for tid, n in prs.items():
            job["tasks"][tid]["pr"] = f"https://github.com/o/backend/pull/{n}"
        path.write_text(json.dumps(job, ensure_ascii=False))
        self.restamp()
        if sync:
            r = self.job("ticket-status", JOB_ID, "--synced")
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_shared_anken_waits_for_every_pr(self):
        self.write_plan()
        row = "| calc | backend | release/TASK-9002 | origin/master | — | apps/foo/* | AC-1 | TASK-9001 | TASK-9100 |\n"
        plan = (self.work / "plan-be.md").read_text()
        (self.work / "plan-be.md").write_text(plan.replace(row, row + row.replace("calc", "calc2").replace("9002", "9003")
                                                            .replace("apps/foo/*", "apps/bar/*")))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.done_with_prs({"calc": 1})  # calc2 はまだ PR が無い
        out = self.status()
        self.assertIn("TASK-9002（サブタスク。タスク calc）: Waiting Review まで", out)
        self.assertIn("TASK-9001（案件。タスク calc, calc2）: IMPLEMENTATION まで（job create（設計ゲートを通した））  済み", out)
        self.done_with_prs({"calc": 1, "calc2": 2}, sync=False)
        self.assertIn("TASK-9001（案件。タスク calc, calc2）: Waiting Review まで（人の OK（job done））  未反映",
                      self.status())

    def test_pr_stacked_on_the_anken_branch_moves_only_the_subtask(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.done_with_prs({"calc": 1})
        self.set_pr("MERGED", "APPROVED", number=1, base="release/TASK-9001")
        out = self.status()
        self.assertIn("TASK-9002（サブタスク。タスク calc）: 完了 まで", out)
        self.assertIn("TASK-9001（案件。タスク calc）: IMPLEMENTATION まで（job create（設計ゲートを通した））  済み", out)

    def test_gh_failure_does_not_move_ahead_and_is_reported(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.done_with_prs({"calc": 1})
        self.set_pr("MERGED", "APPROVED", number=1)
        (self.gh / "fail").write_text("")
        out = self.status()
        self.assertIn("TASK-9002（サブタスク。タスク calc）: Waiting Review まで", out)
        self.assertIn("PR の状態を見られない（calc: To get started with GitHub CLI", out)
        self.assertNotIn("完了", out)
        r = self.job("ticket-status")
        self.assertIn("PR の状態を見られなかったチケットが", r.stdout)
        self.assertNotIn("進めていないチケットは無い", r.stdout)

    def test_watch_tells_once_when_a_done_job_pr_is_merged(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.done_with_prs({"calc": 1})
        self.assertNotIn("TICKETS", self.job("watch", "--once").stdout)
        self.set_pr("MERGED", "APPROVED", number=1)
        out = self.job("watch", "--once").stdout
        self.assertIn(f"{JOB_ID} TICKETS（job ticket-status {JOB_ID} で進めて --synced）: TASK-9002 → 完了", out)
        self.assertNotIn("TASK-9001 →", out)  # 案件は Waiting Review まで（記録済み）
        self.assertNotIn("TICKETS", self.job("watch", "--once").stdout)  # 1 回だけ

    def test_old_done_jobs_without_records_are_ignored(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.done_with_prs({"calc": 1}, sync=False)
        self.set_pr("MERGED", "APPROVED", number=1)
        self.assertIn("扱う前に done にした job", self.status())
        self.assertIn("進めていないチケットは無い", self.job("ticket-status").stdout)
        self.assertNotIn("TICKETS", self.job("watch", "--once").stdout)

    def test_synced_needs_a_job(self):
        r = self.job("ticket-status", "--synced")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--synced には job が要る", r.stderr)

    def test_practice_jobs_have_no_ticket_status(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID, "--practice").returncode, 0)
        self.assertIn("今進めるチケットは無い", self.status())

    # ---- 設計チケット（job design-record で記録したもの）も、対応表に沿って進める ----
    def test_design_ticket_comes_first_and_goes_to_design_review_at_create(self):
        self.write_design_records({"ticket": "TASK-9050", "at": "t"})
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        out = self.status()
        self.assertLess(out.index("TASK-9050（設計"), out.index("TASK-9001（案件"))
        self.assertIn("TASK-9050（設計。タスク calc）: Design Review まで", out)
        self.assertIn("To Do →「設計着手」→ デザイン →「デザインレビュー」→ Design Review", out)

    def test_design_ticket_is_not_taken_past_design_review_when_the_pr_is_opened(self):
        # PR を出した時点で設計チケットが完了にされ、DD のレビュー前に閉じた。
        # DD のレビュー結果は factory から見えないので、完了は設計セッションが確かめて進める
        self.write_design_records({"ticket": "TASK-9050", "at": "t"})
        self.to_human_review()
        out = self.status()
        self.assertIn("TASK-9050（設計。タスク calc）: Design Review まで（PR を出した（human-review））", out)
        self.assertNotIn("TASK-9050（設計。タスク calc）: 完了", out)


class TicketStatusPackTest(FactoryCase):
    def test_real_packs_are_well_formed(self):
        for prod in P.all_products():
            self.assertEqual(prod.ticket_status_problems(), [], prod.name)

    def test_pack_problems_are_reported(self):
        prod = P.by_name("sample-product")
        prod.ticket_status = {"roles": {"pr": "X", "無い欄": "サブタスク"},
                              "workflows": {"サブタスク": [{"status": "To Do", "next": "着手", "auto": "自動化"},
                                                          {"status": "完了", "next": "先"}]},
                              "direct_prs_only": ["無い役"],
                              "order": ["順番の無い役"],
                              "targets": {"later": {}, "created": {"サブタスク": "Done"}},
                              "by_step": {"テストチケット": "after-done"}}
        problems = "\n".join(prod.ticket_status_problems())
        for expected in ("役 'X' に workflows が無い", "欄 '無い欄' が無い", "最後の段 完了 に next か auto がある",
                         "段 To Do に next と auto の両方がある",
                         "direct_prs_only の役 '無い役'", "order の役 '順番の無い役'", "知らない時点 'later'",
                         "'Done' が workflows.サブタスク に無い", "知らない工程 'after-done'"):
            self.assertIn(expected, problems)

    def test_target_carries_over_milestones_without_one(self):
        prod = P.by_name("sample-product")
        self.assertEqual(prod.ticket_target("サブタスク", "pr-opened"), "IMPLEMENTATION")
        self.assertEqual(prod.ticket_target("案件", "pr-opened"), "IMPLEMENTATION")
        self.assertEqual(prod.ticket_target("案件", "human-ok"), "Waiting Review")
        # 案件は Waiting Review から先を人が動かす
        self.assertEqual(prod.ticket_target("案件", "merged"), "Waiting Review")
        self.assertEqual(prod.ticket_target("サブタスク", "merged"), "完了")
        self.assertEqual(prod.ticket_target("設計", "pr-opened"), "Design Review")
        self.assertEqual(prod.ticket_target("設計", "merged"), "Design Review")
        self.assertIsNone(P.by_name("sample-secondary").ticket_target("サブタスク", "created"))
