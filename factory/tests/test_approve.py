"""P4: 影響面での振り分け・approver・PR の出し方・コスト、と手順書との照合のテスト。

実行: python3 -m unittest factory.tests.test_approve（ワークスペースのルートで）
"""

import json
import re
import shutil
import textwrap
import unittest

from factory.tests.test_factory import JOB, JOB_ID, PLAN, WORKSPACE, FactoryCase

SKILL = WORKSPACE / ".claude" / "skills" / "factory" / "SKILL.md"


class SkillMatchesNextTest(unittest.TestCase):
    """`job next` が出しうる動詞が、すべて SKILL.md の表にある（手順書どおりに打って詰まらない）。"""

    def test_every_next_verb_is_in_skill_table(self):
        src = JOB.read_text()
        body = src[src.index("def cmd_next("):src.index("\ndef ", src.index("def cmd_next(") + 1)]
        emitted = set()
        for m in re.finditer(r'lines\.append\(\(?f?"([^"]*)', body):
            words = []
            for w in m.group(1).split():
                if "{" in w or w == "#":
                    break
                words.append(w)
            if words:
                emitted.add(" ".join(words))
        rows = re.findall(r"^\| `([^`]+)` \|", SKILL.read_text(), re.M)
        table = [" ".join(w for w in r.split() if not w.startswith("<")) for r in rows]
        # 完全一致で照らす。`advance <stage>` だけは advance で始まる動詞すべてを受ける
        missing = [e for e in sorted(emitted) if e not in table and not (e.startswith("advance ") and "advance" in table)]
        self.assertEqual(missing, [], f"SKILL.md の表に無い next の動詞: {missing}")


class ApproveTest(FactoryCase):
    def plan_with(self, surfaces="none", risk="low"):
        self.write_plan()
        plan = (self.work / "plan-be.md").read_text().replace("## リスク\n\nlow", f"## リスク\n\n{risk}")
        if surfaces is None:
            plan = plan.replace("## 影響面\n\nnone\n", "")
        else:
            plan = plan.replace("## 影響面\n\nnone", f"## 影響面\n\n{surfaces}")
        (self.work / "plan-be.md").write_text(plan)

    def decision(self, text):
        d = self.work / "job" / "approve" / f"round-{self.state()['review_round']}"
        (d / "decision.md").write_text(text)

    def to_approving(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        self.assertIn("advance approving", self.job("next", JOB_ID).stdout)
        r = self.job("advance", JOB_ID, "approving")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("approve sonnet", self.job("next", JOB_ID).stdout)

    # ---- 振り分け ----

    def test_surfaces_add_reviewers(self):
        self.plan_with("money, ui", risk="medium")
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        job = self.state()
        self.assertEqual(job["surfaces"], ["money", "ui"])
        self.assertEqual(job["reviewers"], {"code": "opus", "security": "opus", "adversarial": "opus", "ux": "sonnet", "comments": "sonnet"})

    def test_code_reviewer_is_opus_only_for_money(self):
        for risk in ("low", "medium", "high"):
            for surfaces, model in (("none", "sonnet"), ("auth, pii, ui", "sonnet"), ("money", "opus"), ("money, ui", "opus")):
                with self.subTest(risk=risk, surfaces=surfaces):
                    self.plan_with(surfaces, risk=risk)
                    self.assertEqual(self.job("create", JOB_ID).returncode, 0)
                    self.assertEqual(self.state()["reviewers"]["code"], model)
                    shutil.rmtree(self.work / "job")

    def test_builder_model_follows_risk(self):
        self.plan_with(risk="low")
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertIn("start calc sonnet", self.job("next", JOB_ID).stdout)

    def test_builder_model_is_opus_from_medium_risk(self):
        self.plan_with(risk="medium")
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertIn("start calc opus", self.job("next", JOB_ID).stdout)

    def test_unknown_surface_is_refused(self):
        self.plan_with("payment")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("影響面", r.stderr)

    # ---- approver ----

    def test_approve_opens_prs_with_the_pr_md_body(self):
        self.to_approving()
        self.decision("APPROVE\n\n## Summary\n- よい\n")
        self.assertIn("advance human-review", self.job("next", JOB_ID).stdout)
        r = self.job("advance", JOB_ID, "human-review")
        self.assertEqual(r.returncode, 0, r.stderr)
        body = (self.work / "job" / "tasks" / "calc" / "pr-body.md").read_text()
        self.assertTrue(body.startswith("## チケット"), body[:40])  # タイトルは --title で渡し、本文には入れない
        self.assertNotIn("# TASK-9002 計算>足し算>足し算を足す", body)

    def test_escalate_goes_to_human_with_question_and_is_watched(self):
        self.to_approving()
        self.decision("ESCALATE\n\n## Summary\n- 金額\n\n## 人に確かめること\n端数を切り捨てでよいか\n")
        self.assertEqual(self.job("advance", JOB_ID, "human-review").returncode, 1)
        self.assertIn("advance needs-human", self.job("next", JOB_ID).stdout)
        r = self.job("advance", JOB_ID, "needs-human")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["needs_human"]["reason"], "端数を切り捨てでよいか")
        out = self.job("watch", "--once").stdout
        self.assertIn(f"{JOB_ID} NEEDS-HUMAN（approving から）: 端数を切り捨てでよいか", out)
        self.assertEqual(self.job("watch", "--once").stdout, "")  # 1 度だけ

    def test_done_requires_spec_changes_reflected(self):
        self.to_approving()
        self.decision("APPROVE\n")
        self.job("advance", JOB_ID, "human-review")
        self.finish_steps()
        changes = self.root / "notes" / "sample-product" / "design-docs" / "TASK-9001" / "spec-changes.md"
        changes.write_text("# 仕様の変更\n\n## 変更ログ\n\n| 日付 | 変更 | 根拠 | SRS | plan |\n|---|---|---|---|---|\n"
                           "| 2026-11-28 | 丸める | Q-1 | 未 | 済 |\n")
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 1)
        self.assertIn("spec-sync", r.stderr)
        changes.write_text(changes.read_text().replace("| 未 | 済 |", "| 済 v3 | 済 |"))
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 0)

    def test_done_ignores_other_works_pending_rows(self):
        """#326: 別の work の行の「未」で done が止まらない。自分の行の「未」では止まる。"""
        self.to_approving()
        self.decision("APPROVE\n")
        self.job("advance", JOB_ID, "human-review")
        self.finish_steps()
        changes = self.root / "notes" / "sample-product" / "design-docs" / "TASK-9001" / "spec-changes.md"
        head = "# 仕様の変更\n\n## 変更ログ\n\n| 日付 | 変更 | 根拠 | work | SRS | plan |\n|---|---|---|---|---|---|\n"
        changes.write_text(head + "| 2026-12-06 | 別の画面 | Q-2 | redesign | 未 | 済 |\n"
                           "| 2026-12-06 | 丸める | Q-1 | sample-work | 済 | 済 |\n")
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_done_refuses_own_work_pending_row(self):
        self.to_approving()
        self.decision("APPROVE\n")
        self.job("advance", JOB_ID, "human-review")
        self.finish_steps()
        changes = self.root / "notes" / "sample-product" / "design-docs" / "TASK-9001" / "spec-changes.md"
        head = "# 仕様の変更\n\n## 変更ログ\n\n| 日付 | 変更 | 根拠 | work | SRS | plan |\n|---|---|---|---|---|---|\n"
        changes.write_text(head + "| 2026-12-06 | 別の画面 | Q-2 | redesign | 済 | 済 |\n"
                           "| 2026-12-06 | 丸める | Q-1 | sample-work | 未 | 済 |\n"
                           "| 2026-12-06 | DD 全体 | Q-3 |  | 未 | 済 |\n")
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 1)
        self.assertIn("丸める", r.stderr)
        self.assertIn("DD 全体", r.stderr)
        self.assertNotIn("別の画面", r.stderr)

    def test_surfaces_are_case_insensitive_and_required(self):
        self.plan_with("UI, Money")
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.state()["surfaces"], ["money", "ui"])

    def test_missing_surface_section_is_refused(self):
        self.plan_with(None)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("影響面」が無い", r.stderr)

    def test_resolve_escalation_opens_prs_without_rework(self):
        self.to_approving()
        self.decision("ESCALATE\n\n## 人に確かめること\n端数を切り捨てでよいか\n")
        self.job("advance", JOB_ID, "needs-human")
        r = self.job("resolve", JOB_ID, input="切り捨てでよい")
        self.assertEqual(r.returncode, 0, r.stderr)
        job = self.state()
        self.assertEqual((job["stage"], job["tasks"]["calc"]["stage"]), ("human-review", "done"))
        self.assertTrue(job["tasks"]["calc"]["pr"])

    def test_resolve_waives_review_changes_and_goes_to_approver(self):
        # TASK-6674 の形: 担当パスの外を指摘する CHANGES が続き、人が見送ると決めた
        self.to_reviewing()
        self.write_review("VERDICT: CHANGES", "- apps/foo/tests/test_prev.py:1 消す — 前の PR のコメント")
        r = self.job("resolve", JOB_ID, input="前の PR の範囲なので見送る")
        self.assertEqual(r.returncode, 0, r.stderr)
        job = self.state()
        self.assertEqual(job["stage"], "approving")
        self.assertEqual(job["review_waived"]["reviewers"], ["code"])
        human = self.work / "job" / "review" / f"round-{job['review_round']}" / "human.md"
        self.assertTrue(human.read_text().startswith("WAIVED: code"))
        self.assertIn("Waived:", self.job("brief", JOB_ID, "review", "approve").stdout)
        self.decision("APPROVE\n\n## Summary\n- よい\n")
        r = self.job("advance", JOB_ID, "human-review")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.state()["tasks"]["calc"]["pr"])

    def test_resolve_waives_review_changes_from_needs_human(self):
        self.to_reviewing()
        self.write_review("VERDICT: CHANGES", "- apps/foo/calc.py:1 バグ — 直す")
        self.assertEqual(self.job("advance", JOB_ID, "needs-human", input="周回の上限").returncode, 0)
        r = self.job("resolve", JOB_ID, input="見送る")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["stage"], "approving")

    def test_resolve_refuses_when_reviews_all_pass(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        r = self.job("resolve", JOB_ID, input="見送る")
        self.assertEqual(r.returncode, 1)
        self.assertIn("全員 PASS", r.stderr)

    def test_resolve_only_after_escalation(self):
        self.start()
        self.build_good()
        self.job("task", JOB_ID, "calc", "gate")
        self.set_checks("#!/bin/sh\nexit 1\n")
        self.gate()
        self.job("task", JOB_ID, "calc", "blocked", input="直せない")
        r = self.job("resolve", JOB_ID, input="よい")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ESCALATE", r.stderr)

    def test_blocked_task_is_watched_as_needs_human(self):
        self.start()
        self.build_good()
        self.job("task", JOB_ID, "calc", "gate")
        self.set_checks("#!/bin/sh\nexit 1\n")
        self.gate()
        self.job("task", JOB_ID, "calc", "blocked", input="外部 API の仕様が分からない")
        self.assertIn("NEEDS-HUMAN（task calc から）: 外部 API の仕様が分からない", self.job("watch", "--once").stdout)

    def test_approving_to_building_needs_an_answer(self):
        self.to_approving()
        r = self.job("advance", JOB_ID, "building")
        self.assertEqual(r.returncode, 1)

    def test_feedback_with_plan_change_freezes_new_spec(self):
        self.to_approving()
        self.decision("ESCALATE\n\n## 人に確かめること\n丸めは？\n")
        self.job("advance", JOB_ID, "needs-human")
        plan = self.work / "plan-be.md"
        plan.write_text(plan.read_text().replace("| AC-1 | 足し算ができる |", "| AC-1 | 足し算ができる（整数のみ） |"))
        r = self.job("feedback", JOB_ID, input="整数だけにする。AC-1 を直した")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["spec_version"], 2)
        self.assertIn("整数のみ", (self.work / "job" / "spec-v2" / "plan-be.md").read_text())

    def test_approver_runs_again_when_the_spec_changed(self):
        self.to_approving()
        self.decision("APPROVE\n\n## Summary\n- よい\n")
        self.assertEqual(self.job("advance", JOB_ID, "human-review").returncode, 0)
        plan = self.work / "plan-be.md"
        plan.write_text(plan.read_text().replace("| AC-1 | 足し算ができる |", "| AC-1 | 足し算ができる（整数のみ） |"))
        self.assertEqual(self.job("feedback", JOB_ID, input="整数だけにする").returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return int(a) + int(b)\n"}, "整数にする")
        self.write_build()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        self.assertEqual(self.gate().returncode, 0)
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"),
                     ("gate-integration",), ("advance", JOB_ID, "reviewing")):
            r = self.job(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.write_review("VERDICT: PASS")
        self.assertIn("advance approving", self.job("next", JOB_ID).stdout)

    def test_agents_are_not_started_twice(self):
        self.to_reviewing()
        self.assertIn("review code", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("started", JOB_ID, "review-code").returncode, 0)
        self.assertIn("wait review code", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("started", JOB_ID, "review-code").returncode, 1)
        self.assertEqual(self.job("started", JOB_ID, "review-code", "--again").returncode, 0)

    # ---- レビュアーが worktree を変えたか ----

    def started_all(self):
        for r in self.state()["reviewers"]:
            self.assertEqual(self.job("started", JOB_ID, f"review-{r}").returncode, 0)

    def test_advance_refuses_when_reviewer_added_a_file(self):
        self.to_reviewing()
        self.started_all()
        (self.wt() / "repro_scratch.py").write_text("print(1)\n")  # レビュアーが worktree に再現スクリプトを置いた
        self.write_review("VERDICT: PASS")
        out = self.job("next", JOB_ID).stdout
        self.assertNotIn("advance approving", out)
        self.assertIn("worktree を変えた", out)
        r = self.job("advance", JOB_ID, "approving")
        self.assertEqual(r.returncode, 1)
        self.assertIn("repro_scratch.py", r.stderr)
        self.assertIn("reset --hard", r.stderr)

    def test_advance_refuses_when_reviewer_committed(self):
        self.to_reviewing()
        self.started_all()
        self.commit({"apps/foo/extra.py": "x = 1\n"}, "レビュアーのコミット")
        self.write_review("VERDICT: PASS")
        r = self.job("advance", JOB_ID, "approving")
        self.assertEqual(r.returncode, 1)
        self.assertIn("HEAD", r.stderr)

    def test_advance_passes_when_worktree_is_unchanged(self):
        self.to_reviewing()
        self.started_all()
        self.write_review("VERDICT: PASS")
        self.assertIn("advance approving", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("advance", JOB_ID, "approving").returncode, 0)

    def test_again_does_not_take_the_change_into_the_baseline(self):
        self.to_reviewing()
        self.started_all()
        scratch = self.wt() / "repro_scratch.py"
        scratch.write_text("print(1)\n")
        self.write_review("VERDICT: PASS")
        for r in self.state()["reviewers"]:  # 変更を残したまま起動し直しても、基準は最初の起動の時点のまま
            self.assertEqual(self.job("started", JOB_ID, f"review-{r}", "--again").returncode, 0)
        self.assertEqual(self.job("advance", JOB_ID, "approving").returncode, 1)
        scratch.unlink()
        self.assertEqual(self.job("advance", JOB_ID, "approving").returncode, 0)

    def test_temporary_file_between_parallel_starts_is_not_a_change(self):
        self.to_reviewing()
        names = list(self.state()["reviewers"])
        self.assertEqual(self.job("started", JOB_ID, f"review-{names[0]}").returncode, 0)
        scratch = self.wt() / "tmp_by_first.py"
        scratch.write_text("x\n")  # 先に起動したエージェントの一時ファイルが、次の起動の時点で残っている
        for r in names[1:]:
            self.assertEqual(self.job("started", JOB_ID, f"review-{r}").returncode, 0)
        scratch.unlink()  # 後片付けした
        self.write_review("VERDICT: PASS")
        self.assertEqual(self.job("advance", JOB_ID, "approving").returncode, 0)

    def test_changes_back_to_building_is_also_refused(self):
        self.to_reviewing()
        self.started_all()
        (self.wt() / "repro_scratch.py").write_text("print(1)\n")
        self.write_review("VERDICT: CHANGES", "1. apps/foo/calc.py:2 引数の型を見ていない")
        self.assertNotIn("advance building", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("advance", JOB_ID, "building").returncode, 1)
        self.assertEqual(self.job("advance", JOB_ID, "needs-human").returncode, 0)  # 人に渡す道はふさがない

    def test_approver_mutation_blocks_human_review(self):
        self.to_approving()
        self.assertEqual(self.job("started", JOB_ID, "approve").returncode, 0)
        (self.wt() / "repro_scratch.py").write_text("print(1)\n")
        self.decision("APPROVE\n\n## Summary\n- よい\n")
        self.assertIn("worktree を変えた", self.job("next", JOB_ID).stdout)
        r = self.job("advance", JOB_ID, "human-review")
        self.assertEqual(r.returncode, 1)
        self.assertIn("repro_scratch.py", r.stderr)

    # ---- コスト ----

    def test_cost_sums_only_this_jobs_subagents(self):
        self.write_plan()
        self.job("create", JOB_ID)
        tdir = self.root / "transcripts" / "session-1" / "subagents"
        tdir.mkdir(parents=True)
        header = f"Job: {JOB_ID}. Job folder: {self.work / 'job'}/. Task: calc."
        usage = {"input_tokens": 1_000_000, "output_tokens": 100_000, "cache_read_input_tokens": 0,
                 "cache_creation_input_tokens": 0}
        lines = [{"type": "user", "message": {"role": "user", "content": header}},
                 {"type": "assistant", "message": {"id": "m1", "model": "claude-opus-5-5", "usage": usage}},
                 {"type": "assistant", "message": {"id": "m1", "model": "claude-opus-5-5", "usage": usage}}]
        (tdir / "agent-a.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
        other = [{"type": "user", "message": {"role": "user", "content": "Job: TASK-1/x. Job folder: /else/job/."}},
                 {"type": "assistant", "message": {"id": "m2", "model": "claude-opus-5-5", "usage": usage}}]
        (tdir / "agent-b.jsonl").write_text("\n".join(json.dumps(x) for x in other) + "\n")
        self.env["FACTORY_TRANSCRIPTS"] = str(self.root / "transcripts")
        out = self.job("cost", JOB_ID).stdout
        # opus: 入力 1M × $4 + 出力 0.1M × $20 = $6.00（同じメッセージ id の 2 行目は数えない）
        self.assertIn("約 $6.00", out)
        # 同じメッセージの行で出力トークンが増えていくときは最大を採り、別のセッションに写ったトランスクリプトは数えない
        more = dict(usage, output_tokens=200_000)
        lines[2] = {"type": "assistant", "message": {"id": "m1", "model": "claude-opus-5-5", "usage": more}}
        (tdir / "agent-a.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
        copy = self.root / "transcripts" / "session-2" / "subagents"
        copy.mkdir(parents=True)
        (copy / "agent-a.jsonl").write_text((tdir / "agent-a.jsonl").read_text())
        self.assertIn("約 $8.00", self.job("cost", JOB_ID).stdout)
        # /factory run のセッションはオーケストレーターとして足し、created より前（作り直す前の試行）は合計に入れない
        created = json.loads((self.work / "job" / "job.json").read_text())["created"]
        before = "2000-01-01T00:00:00.000Z"
        orch = [{"type": "user", "message": {"role": "user", "content": f"/factory run {JOB_ID}"}},
                {"type": "assistant", "message": {"id": "o1", "model": "claude-opus-5-5", "usage": usage}},
                {"type": "assistant", "timestamp": before, "message": {"id": "o0", "model": "claude-opus-5-5", "usage": usage}}]
        (self.root / "transcripts" / "orch.jsonl").write_text("\n".join(json.dumps(x) for x in orch) + "\n")
        out = self.job("cost", JOB_ID).stdout
        self.assertIn("約 $14.00", out)
        self.assertIn("うちオーケストレーター: $6.00", out)
        self.assertIn("作り直す前の試行: $6.00", out)
        self.assertLess(before, created)


if __name__ == "__main__":
    unittest.main()
