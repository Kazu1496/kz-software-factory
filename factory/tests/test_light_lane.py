"""軽い道（plan の「## 道」が light）のテスト。設計: notes/harness/design-docs/factory/task-kinds.md「軽い道」

実行: PYTHONPATH=factory/tests python3 -m unittest factory.tests.test_light_lane（ワークスペースのルートで）
"""

import json
import os
import shutil
import sys
import unittest
from pathlib import Path

from factory.tests.test_ci_wait import FAKE_GH, PR, executable
from factory.tests.test_factory import CHECKS_NG, CHECKS_OK, JOB_ID, PLAN, WORKSPACE, sh
from factory.tests.test_kinds import BUGFIX_SECTIONS
from factory.tests.test_questions import QuestionCase

sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import product as P  # noqa: E402

PBT = "\n## PBT\n\n書かない: 足し算だけ\n"
FINDING = "1. apps/foo/calc.py:1 直す（確度 {n}）"


class LightCase(QuestionCase):
    """backend を軽い道に使えると宣言したパックで回す。"""

    def setUp(self):
        super().setUp()
        self.packs = self.root / "packs"
        shutil.copytree(WORKSPACE / "products", self.packs)
        self.env["FACTORY_PRODUCTS"] = str(self.packs)
        self.edit_repo(light_lane=True)

    def edit_repo(self, **values):
        path = self.packs / "sample-product" / "product.json"
        data = json.loads(path.read_text())
        for key, v in values.items():
            data["repos"]["backend"].pop(key, None)
            if v is not None:
                data["repos"]["backend"][key] = v
        path.write_text(json.dumps(data, ensure_ascii=False))

    def write_plan(self, task="calc", owned="apps/foo/*", extra="", lane="light"):
        plan = PLAN.format(task=task, owned=owned) + extra
        (self.work / "plan-be.md").write_text(plan.replace("## リスク", f"## 道\n\n{lane}\n\n## リスク") if lane else plan)

    def edit_plan(self, old, new):
        path = self.work / "plan-be.md"
        self.assertIn(old, path.read_text())
        path.write_text(path.read_text().replace(old, new, 1))

    def ok(self, *args, **kw):
        r = self.job(*args, **kw)
        self.assertEqual(r.returncode, 0, f"{args}: {r.stdout}{r.stderr}")
        return r

    def refused(self, *args, says=""):
        r = self.job(*args)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(says, r.stderr)
        return r

    def next(self):
        return self.ok("next", JOB_ID).stdout

    def pass_gate(self):
        self.ok("task", JOB_ID, "calc", "gate")
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.ok("task", JOB_ID, "calc", "done")

    def built(self):
        self.start()
        self.build_good()
        self.pass_gate()

    def reviewing(self):
        self.built()
        self.ok("advance", JOB_ID, "reviewing")

    def rebuild(self, n=2, build_md=""):
        self.ok("task", JOB_ID, "calc", "build")
        self.commit({"apps/foo/calc.py": f"def add(a, b):\n    return a + b  # {n}\n"}, "直す")
        self.write_build()
        with (self.work / "job" / "tasks" / "calc" / "build.md").open("a") as f:
            f.write(build_md)
        self.pass_gate()

    def flag(self, verdict, surfaces, findings="なし"):
        self.write_review(verdict, findings)
        path = self.work / "job" / "review" / f"round-{self.state()['review_round']}" / "review-code.md"
        first, rest = path.read_text().split("\n", 1)
        path.write_text(f"{first}\nSURFACES: {surfaces}\n{rest}")


class LightGateTest(LightCase):
    """設計ゲート: 条件を 1 つずつ外すと拒否し、理由と使える道を伝える。"""

    def assert_refused(self, why):
        r = self.refused("create", JOB_ID, says=why)
        self.assertIn("今の道で作る", r.stderr)
        self.assertFalse((self.work / "job" / "job.json").exists())

    def test_all_conditions_met(self):
        self.write_plan()
        self.assertIn("軽い道", self.ok("create", JOB_ID).stdout)
        job = self.state()
        self.assertEqual((job["lane"], job["kind"], list(job["reviewers"])), ("light", "feature", ["code"]))
        self.assertIn("（軽い道）", self.ok("status", JOB_ID).stdout)

    def test_heavy_surfaces_refused(self):
        for surface in ("money", "auth", "pii"):
            with self.subTest(surface):
                self.write_plan()
                self.edit_plan("## 影響面\n\nnone", f"## 影響面\n\nui, {surface}")
                self.assert_refused(f"影響面に {surface} がある")

    def test_risk_above_low_refused(self):
        for risk in ("medium", "high"):
            with self.subTest(risk):
                self.write_plan()
                self.edit_plan("## リスク\n\nlow", f"## リスク\n\n{risk}")
                self.assert_refused(f"リスクが low ではない（{risk}）")

    def test_missing_risk_refused(self):
        self.write_plan()
        self.edit_plan("## リスク\n\nlow\n", "")
        self.assert_refused("リスクが low ではない")

    def test_two_tasks_refused(self):
        self.write_plan(extra="| other | backend | release/TASK-9003 | origin/master | — | apps/bar/* | AC-1 | TASK-9100 |\n")
        self.assert_refused("タスクが 1 つではない（2 件）")

    def test_undeclared_pack_refused(self):
        self.edit_repo(light_lane=None)
        self.write_plan()
        self.assert_refused("軽い道に使えると宣言していない")

    def test_pack_without_ci_checks_refused(self):
        self.edit_repo(ci_checks=None)
        self.write_plan()
        self.assert_refused("ci_checks")

    def test_unknown_lane_refused(self):
        self.write_plan(lane="fast")
        self.refused("create", JOB_ID, says="「## 道」は standard / light のどれか")

    def test_bugfix_regression_scenarios_are_checked_and_kept(self):
        """軽い道では流さないが、今の道に戻ったときに要るので、設計ゲートで確かめて残す。"""
        def write(e2e):
            self.write_plan()
            self.edit_plan("## 道", "## 種別\n\nbugfix\n\n## 道")
            self.edit_plan("## タスク分割", BUGFIX_SECTIONS.format(e2e=e2e) + "\n## タスク分割")
        write("なし")
        self.edit_plan("E2E: なし", "")
        self.refused("create", JOB_ID, says="`E2E:` の行が無い")
        write("なし")
        self.ok("create", JOB_ID)
        self.assertEqual(self.state()["e2e"], [])

    def test_ui_drops_ux_reviewer(self):
        self.write_plan()
        self.edit_plan("## 影響面\n\nnone", "## 影響面\n\nui")
        self.ok("create", JOB_ID)
        self.assertEqual(list(self.state()["reviewers"]), ["code"])

    def test_default_is_standard_even_if_pack_declares(self):
        for lane in (None, "standard"):
            with self.subTest(lane):
                self.write_plan(lane=lane)
                self.ok("create", JOB_ID)
                job = self.state()
                self.assertEqual((job["lane"], list(job["reviewers"])), ("standard", ["code", "comments"]))
                shutil.rmtree(self.work / "job")

    def test_only_sample_board_declares(self):
        declared = {p.name: [r for r in p.repos if p.flag(r, "light_lane")] for p in P.all_products()}
        self.assertEqual({k: v for k, v in declared.items() if v}, {"sample-board": ["sample-board"]})
        self.assertTrue(P.by_name("sample-board").repos["sample-board"]["ci_checks"])


class LightFlowTest(LightCase):
    def test_goes_from_gate_to_review_to_pr(self):
        self.built()
        out = self.next()
        self.assertIn("advance reviewing", out)
        self.assertNotIn("integrat", out)
        self.refused("advance", JOB_ID, "integrating", says="動かせない")
        self.refused("advance", JOB_ID, "human-review", says="次の工程は reviewing")
        self.ok("advance", JOB_ID, "reviewing")
        out = self.next()
        self.assertIn("review code sonnet", out)
        for skipped in ("review comments", "review ux", "approve"):
            self.assertNotIn(skipped, out)
        self.write_review("VERDICT: PASS")
        self.assertIn("advance human-review", self.next())
        self.refused("advance", JOB_ID, "approving", says="動かせない")
        self.ok("advance", JOB_ID, "human-review")
        job = self.state()
        self.assertTrue(job["tasks"]["calc"]["pr"].startswith("dry-run:"))
        self.assertNotIn("integration", job)
        self.assertNotIn("review-page", self.next())
        self.finish_steps()
        self.ok("advance", JOB_ID, "done")
        self.ok("cleanup", JOB_ID)

    def test_auto_drives_the_light_lane(self):
        self.start()
        self.build_good()
        self.ok("task", JOB_ID, "calc", "gate")
        r = sh("python3", str(WORKSPACE / "factory" / "bin" / "auto"), JOB_ID, env=self.env, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["stage"], "reviewing", r.stdout)

    def test_unfinished_task_cannot_advance(self):
        self.start()
        self.refused("advance", JOB_ID, "reviewing", says="終わっていないタスク")

    def test_gate_failure_stops(self):
        self.set_checks(CHECKS_NG)
        self.start()
        self.build_good()
        self.ok("task", JOB_ID, "calc", "gate")
        self.assertEqual(self.gate().returncode, 1)
        self.refused("task", JOB_ID, "calc", "done", says="gate が PASS ではない")
        self.refused("advance", JOB_ID, "reviewing", says="終わっていないタスク")
        self.refused("advance", JOB_ID, "human-review", says="終わっていないタスク")

    def test_changes_are_fixed_without_second_review(self):
        self.reviewing()
        self.write_review("VERDICT: CHANGES", FINDING.format(n=3))
        self.assertIn("advance building", self.next())
        self.refused("advance", JOB_ID, "human-review", says="PASS でないレビュー")
        self.ok("advance", JOB_ID, "building")
        self.refused("advance", JOB_ID, "human-review", says="終わっていないタスク")
        self.rebuild()
        self.assertIn("advance human-review", self.next())
        self.ok("advance", JOB_ID, "human-review")
        self.assertEqual(self.state()["stage"], "human-review")

    def test_low_confidence_findings_do_not_send_back(self):
        self.reviewing()
        self.write_review("VERDICT: CHANGES", FINDING.format(n=2) + "\n2. apps/foo/calc.py:2 直す（確度 1）")
        self.assertIn("advance human-review", self.next())
        # 1 つでも届く・確度が書いてない指摘があれば直す
        for text in (FINDING.format(n=2) + "\n2. apps/foo/calc.py:2 直す（確度 4）", "1. apps/foo/calc.py:1 直す", "なし"):
            with self.subTest(text):
                self.write_review("VERDICT: CHANGES", text)
                self.assertIn("advance building", self.next())

    def test_standard_lane_ignores_confidence(self):
        self.write_plan(lane=None)
        plan = (self.work / "plan-be.md").read_text()
        self.write_plan = lambda: (self.work / "plan-be.md").write_text(plan)
        self.to_reviewing()
        self.write_review("VERDICT: CHANGES", FINDING.format(n=1))
        self.assertIn("advance building", self.next())

    def test_brief_tells_the_lane(self):
        self.reviewing()
        self.assertIn("SURFACES:", self.ok("brief", JOB_ID, "review", "code").stdout)
        brief = self.ok("brief", JOB_ID, "calc").stdout
        self.assertIn("Lane: light", brief)
        self.assertIn("確度の書いていないもの", brief)  # job が作り直しに戻す指摘と同じ範囲を直させる

    def test_human_feedback_does_not_review_again(self):
        self.reviewing()
        self.write_review("VERDICT: PASS")
        self.ok("advance", JOB_ID, "human-review")
        self.ok("feedback", JOB_ID, input="直して")
        self.rebuild()
        self.assertIn("advance human-review", self.next())

    def test_restart_after_needs_human(self):
        self.reviewing()
        self.write_review("VERDICT: PASS")
        self.ok("advance", JOB_ID, "human-review")
        self.ok("advance", JOB_ID, "needs-human", input="CI が終わらない")
        self.refused("advance", JOB_ID, "integrating", says="動かせない")
        self.ok("advance", JOB_ID, "human-review")

    def test_screen_change_is_left_to_human_shots(self):
        self.edit_repo(screens=["apps/foo/calc.py"])
        self.reviewing()
        self.write_review("VERDICT: PASS")
        self.assertIn("前後のスクリーンショットの表を人が足す", self.ok("advance", JOB_ID, "human-review").stdout)

    def test_resolve_waives_changes(self):
        self.reviewing()
        self.write_review("VERDICT: CHANGES", FINDING.format(n=4))
        self.ok("resolve", JOB_ID, input="見送る")
        self.assertEqual(self.state()["stage"], "human-review")

    def test_open_question_blocks_the_pr_after_rework(self):
        self.reviewing()
        self.write_review("VERDICT: CHANGES", FINDING.format(n=3))
        self.ok("advance", JOB_ID, "building")
        self.ok("task", JOB_ID, "calc", "build")
        self.ask_via_hook()
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b + 0\n"}, "直す")
        self.write_build()
        self.pass_gate()
        self.assertIn("wait answers", self.next())
        self.refused("advance", JOB_ID, "human-review", says="答えの無い問い")

    def test_bugfix_keeps_its_gate(self):
        self.write_plan()
        self.edit_plan("## 道", "## 種別\n\nbugfix\n\n## 道")
        self.edit_plan("## タスク分割", BUGFIX_SECTIONS.format(e2e="なし") + "\n## タスク分割")
        self.ok("create", JOB_ID)
        self.ok("task", JOB_ID, "calc", "build")
        self.assertIn("Baseline: 再現テストだけのコミット", self.ok("brief", JOB_ID, "calc").stdout)
        self.assertEqual(list(self.state()["reviewers"]), ["code"])


class LeaveLightTest(LightCase):
    """途中で条件から外れたら、今の道に戻す。"""

    def assert_standard(self, *reviewers):
        job = self.state()
        self.assertEqual(job["lane"], "standard")
        for r in reviewers:
            self.assertIn(r, job["reviewers"])
        return job

    def through_integration(self):
        self.assertIn("advance integrating", self.next())
        self.ok("advance", JOB_ID, "integrating")
        self.ok("gate-integration")
        self.ok("advance", JOB_ID, "reviewing")

    def test_plan_fix_with_feedback_adds_surface(self):
        self.reviewing()
        self.write_review("VERDICT: PASS")
        self.ok("advance", JOB_ID, "human-review")
        self.edit_plan("## 影響面\n\nnone", "## 影響面\n\nmoney")
        self.assertIn("今の道に戻した", self.ok("feedback", JOB_ID, input="お金の計算も直す").stdout)
        job = self.assert_standard("security", "adversarial", "comments")
        self.assertEqual((job["reviewers"]["code"], job["surfaces"]), ("opus", ["money"]))
        self.assertTrue(job["attackers"])
        self.rebuild(build_md=PBT)  # money の job の gate の検査も、今の道のとおりに掛かる
        self.through_integration()

    def test_plan_fix_back_to_standard_lane(self):
        self.reviewing()
        self.write_review("VERDICT: PASS")
        self.ok("advance", JOB_ID, "human-review")
        self.edit_plan("## 道\n\nlight", "## 道\n\nstandard")
        self.ok("feedback", JOB_ID, input="今の道で")
        self.assert_standard("comments")

    def test_answer_while_building(self):
        self.start()
        self.ask_via_hook()
        self.edit_plan("## リスク\n\nlow", "## リスク\n\nhigh")
        self.assertIn("今の道に戻した", self.answer("Q-1").stdout)
        self.assertEqual(self.assert_standard()["risk"], "high")

    def test_answer_during_review_waits_for_the_running_reviewer(self):
        self.reviewing()
        self.ask_via_hook()
        self.edit_plan("## 影響面\n\nnone", "## 影響面\n\nauth")
        self.assertEqual(self.answer("Q-1").returncode, 0)
        self.assertEqual(list(self.state()["reviewers"]), ["code"])
        self.write_review("VERDICT: PASS")
        self.assertIn("advance building", self.next())
        self.ok("advance", JOB_ID, "building")
        self.assert_standard("security", "adversarial")

    def test_answer_that_keeps_conditions_reviews_again(self):
        self.reviewing()
        self.write_review("VERDICT: PASS")
        self.ok("advance", JOB_ID, "human-review")
        self.change_plan()
        self.ok("feedback", JOB_ID, input="負は 0 に")
        self.assertEqual(self.state()["lane"], "light")
        self.rebuild()
        self.assertIn("advance reviewing", self.next())  # 仕様が変わったので、もう一度レビューする

    def test_wording_only_answer_at_the_limit_resolves_to_pr(self):
        self.start()
        self.build_good()
        for _ in range(2):  # レビューの前に、作り直しの予算を使い切る
            self.ok("task", JOB_ID, "calc", "gate")
            self.set_checks(CHECKS_NG)
            self.assertEqual(self.gate().returncode, 1)
            self.ok("task", JOB_ID, "calc", "build")
            self.write_build()
        self.set_checks(CHECKS_OK)
        self.pass_gate()
        self.ok("advance", JOB_ID, "reviewing")
        self.ask_via_hook()
        self.write_review("VERDICT: PASS")
        self.change_plan()
        r = self.answer("Q-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.ok("advance", JOB_ID, "building")
        self.ok("task", JOB_ID, "calc", "blocked", input="周回の上限")
        self.ok("resolve", JOB_ID, input="文言だけなので作り直さない")
        job = self.state()
        self.assertEqual((job["stage"], job["lane"], job["light_review"]["spec"]), ("human-review", "light", job["spec_version"]))

    def test_reviewer_flags_surface_on_pass(self):
        self.reviewing()
        self.flag("VERDICT: PASS", "auth")
        self.assertIn("advance integrating", self.next())
        self.refused("advance", JOB_ID, "human-review", says="条件から外れた")
        self.ok("advance", JOB_ID, "integrating")
        job = self.assert_standard("security", "adversarial", "comments")
        self.assertEqual((job["surfaces"], job["review_round"]), (["auth"], 2))
        self.ok("gate-integration")
        self.ok("advance", JOB_ID, "reviewing")
        self.assertIn("review code", self.next())  # 前の PASS は引き継がない

    def test_reviewer_flags_surface_on_changes(self):
        self.reviewing()
        self.flag("VERDICT: CHANGES", "money, pii", FINDING.format(n=3))
        self.refused("advance", JOB_ID, "integrating", says="PASS でないレビュー")
        r = self.job("resolve", JOB_ID, input="見送る")
        self.assertIn("条件から外れた", r.stderr)
        self.ok("advance", JOB_ID, "building")
        self.assertEqual(self.assert_standard("security")["surfaces"], ["money", "pii"])
        self.rebuild(build_md=PBT)
        self.through_integration()

    def test_none_is_not_a_flag(self):
        self.reviewing()
        self.flag("VERDICT: PASS", "none")
        self.assertIn("advance human-review", self.next())


class LightCiTest(LightCase):
    def setUp(self):
        super().setUp()
        self.gh = self.root / "fake-gh"
        self.gh.mkdir()
        executable(self.gh / "gh", FAKE_GH)
        self.env.update(PATH=f"{self.gh}{os.pathsep}{self.env['PATH']}", FAKE_GH_DIR=str(self.gh),
                        FACTORY_CI_POLL_SEC="0", FACTORY_CI_SETTLE_SEC="0")
        self.reviewing()
        self.write_review("VERDICT: PASS")
        self.ok("advance", JOB_ID, "human-review")
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"]["calc"]["pr"] = PR
        path.write_text(json.dumps(job))
        self.restamp()

    def ci(self, bucket):
        (self.gh / "checks.json").write_text(json.dumps(
            [{"name": "Unit Test shard for develop (0)", "bucket": bucket, "link": "https://ci/0"}]))
        return self.job("ci", JOB_ID)

    def test_ci_failure_sends_back(self):
        self.assertEqual(self.ci("fail").returncode, 1)
        self.assertEqual(self.state()["stage"], "building")

    def test_done_waits_for_ci_and_no_review_page(self):
        self.finish_steps()
        self.assertIn("ci  #", self.next())
        self.refused("advance", JOB_ID, "done", says="CI がまだ通っていない")
        self.assertEqual(self.ci("pass").returncode, 0)
        out = self.next()
        self.assertNotIn("review-page", out)
        self.assertIn("人が GitHub の PR で見る", out)


if __name__ == "__main__":
    unittest.main()
