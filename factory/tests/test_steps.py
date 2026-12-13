"""パックが工程に宣言する skill（product.json の steps）のテスト。

before-done（human-review のあと done の前）に、パックがマップした skill（SAMPLE・sample-secondary はテストチケット）を
設計セッションが回し、`job step` で記録するまで advance done を止める。
"""

import json
import shutil
from pathlib import Path

from factory.lib import product as P
from factory.tests.test_factory import JOB_ID, WORKSPACE, FactoryCase, sh, write_test_ticket_run


class StepFlowTest(FactoryCase):
    """本物の sample-product のパック（before-done → sample-test-ticket）で流す。"""

    def to_human_review(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_next_shows_the_mapped_skill_and_done_waits_for_it(self):
        self.to_human_review()
        nxt = self.job("next", JOB_ID).stdout
        self.assertIn("wait step before-done", nxt)
        self.assertIn(f"/sample-test-ticket {JOB_ID}", nxt)
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 1)
        self.assertIn("before-done（テストチケット）が済んでいない", r.stderr)
        self.assertEqual(self.state()["stage"], "human-review")

    def test_start_then_done_records_and_unblocks_done(self):
        self.to_human_review()
        self.assertEqual(self.job("step", JOB_ID, "before-done", "start").returncode, 0)
        self.assertEqual(self.state()["steps"]["before-done"]["state"], "running")
        self.assertIn("回している", self.job("next", JOB_ID).stdout)
        r = self.job("step", JOB_ID, "before-done", "done", input="TASK-9100: TEST REVIEW。OK 3\n詳細\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"次は feature 環境: /sample-feature-env {JOB_ID}", r.stdout)
        rec = self.state()["steps"]["before-done"]
        self.assertEqual((rec["state"], rec["skill"], rec["summary"]), ("done", "sample-test-ticket", "TASK-9100: TEST REVIEW。OK 3"))
        md = (self.work / "job" / "steps" / "before-done.md").read_text()
        self.assertTrue(md.startswith("STEP: DONE\n"))
        # テストチケットのあとは feature 環境。済むまで done にできない
        nxt = self.job("next", JOB_ID).stdout
        self.assertIn(f"wait step before-done  # feature 環境: 設計セッションが /sample-feature-env {JOB_ID}", nxt)
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 1)
        self.assertIn("before-done（feature 環境）が済んでいない", r.stderr)
        self.assertIn("--skill sample-feature-env", r.stderr)
        r = self.job("step", JOB_ID, "before-done", "done", "--skill", "sample-feature-env",
                     input="TASK-9100: API・Console・web-app が応答\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["steps"]["before-done.sample-feature-env"]["state"], "done")
        self.assertTrue((self.work / "job" / "steps" / "before-done.sample-feature-env.md").is_file())
        self.assertNotIn("wait step", self.job("next", JOB_ID).stdout)
        self.assertIn("済み", self.job("status", JOB_ID).stdout)
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_done_is_refused_until_factor_table_covers_the_cases(self):
        """テストチケットの done は、因子・水準表とケースの対応（パックの done_check）が通るまで記録しない。skip は人の判断で通る。"""
        self.to_human_review()
        run = self.work / "test-ticket-run"
        (run / "factors.csv").unlink()
        r = self.job("step", JOB_ID, "before-done", "done", input="済み\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("テストチケット の成果物が検査", r.stderr)
        self.assertIn("factors.csv", r.stderr)
        # 日付の因子に境界が 1 つ・使っていない水準・ケースの無い受け入れ基準
        write_test_ticket_run(self.work, factors="因子,型,水準,区分,根拠\n対象日,日付,12-11,境界,S-01\n対象日,日付,12-20,代表,S-01\n",
                              cases="No,受け入れ基準,水準\n1,S-01,対象日=12-11\n", ac_ids="S-01\nS-02\n")
        r = self.job("step", JOB_ID, "before-done", "done", input="済み\n")
        self.assertEqual(r.returncode, 1)
        for want in ("対象日（日付）: 境界の水準が 1 個", "未使用の水準: 対象日=12-20", "受け入れ基準 S-02 に対応するケースが無い"):
            self.assertIn(want, r.stderr)
        self.assertNotIn("before-done", self.state().get("steps", {}))
        r = self.job("step", JOB_ID, "before-done", "skip", input="QA と合意して表なしで進める\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        write_test_ticket_run(self.work)
        self.assertEqual(self.job("step", JOB_ID, "before-done", "done", input="済み\n").returncode, 0)

    def test_without_skill_records_the_first_skill_even_after_all_are_done(self):
        """テストチケットを記録し直しても（--skill なし）、feature 環境の記録を上書きしない。"""
        self.to_human_review()
        self.finish_steps()
        self.assertEqual(self.job("step", JOB_ID, "before-done", "done", input="結果を直した\n").returncode, 0)
        steps = self.state()["steps"]
        self.assertEqual(steps["before-done"]["summary"], "結果を直した")
        self.assertEqual(steps["before-done.sample-feature-env"]["summary"], "feature 環境: 済み")

    def test_steps_run_in_order(self):
        """feature 環境は、テストチケットを済ませる前には記録できない。"""
        self.to_human_review()
        r = self.job("step", JOB_ID, "before-done", "start", "--skill", "sample-feature-env")
        self.assertEqual(r.returncode, 1)
        self.assertIn("先に テストチケット（/sample-test-ticket", r.stderr)
        r = self.job("step", JOB_ID, "before-done", "start", "--skill", "no-such-skill")
        self.assertEqual(r.returncode, 1)
        self.assertIn("skill no-such-skill は無い", r.stderr)

    def test_skip_needs_a_reason(self):
        self.to_human_review()
        r = self.job("step", JOB_ID, "before-done", "skip")
        self.assertEqual(r.returncode, 1)
        self.assertIn("stdin", r.stderr)
        self.assertEqual(self.job("step", JOB_ID, "before-done", "skip", input="別の案件でまとめてテストする\n").returncode, 0)
        self.assertEqual(self.job("step", JOB_ID, "before-done", "skip", "--skill", "sample-feature-env",
                                  input="QA が別の案件の環境で見る\n").returncode, 0)
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 0)

    def test_feedback_after_done_makes_the_record_stale(self):
        self.to_human_review()
        self.finish_steps()
        self.assertEqual(self.job("feedback", JOB_ID, input="NG のケースを直す\n").returncode, 0)
        # 作り直して human-review に戻ったところ
        job_json = self.work / "job" / "job.json"
        state = self.state()
        state["stage"] = "human-review"
        job_json.write_text(json.dumps(state, ensure_ascii=False))
        self.restamp()
        self.assertIn("流し直し待ち", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 1)
        # 作り直したら、テストチケットから順に流し直す
        self.assertEqual(self.job("step", JOB_ID, "before-done", "done", "--skill", "sample-feature-env",
                                  input="先に立てる\n").returncode, 1)
        self.finish_steps()
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 0)

    def test_step_is_refused_outside_human_review_and_for_unknown_steps(self):
        self.to_reviewing()
        r = self.job("step", JOB_ID, "before-done", "start")
        self.assertEqual(r.returncode, 1)
        self.assertIn("human-review の間だけ", r.stderr)
        r = self.job("step", JOB_ID, "after-done", "start")
        self.assertEqual(r.returncode, 1)
        self.assertIn("工程は", r.stderr)

    def test_dashboard_lists_steps(self):
        self.to_human_review()
        out = sh("python3", "-c", "import importlib.machinery as m, importlib.util as u, json; "
                 "loader = m.SourceFileLoader('dashboard', 'factory/bin/dashboard'); "
                 "d = u.module_from_spec(u.spec_from_loader('dashboard', loader)); loader.exec_module(d); "
                 f"print(json.dumps(d.job_summary({JOB_ID!r})['steps'], ensure_ascii=False))",
                 cwd=WORKSPACE, env=self.env).stdout
        steps = json.loads(out)
        self.assertEqual([(s["name"], s["skill"], s["state_label"]) for s in steps],
                         [("before-done", "sample-test-ticket", "まだ"), ("before-done", "sample-feature-env", "まだ")])


class NoStepPackTest(FactoryCase):
    """steps の無いパックは before-done を飛ばす（advance done を止めない）。"""

    def setUp(self):
        super().setUp()
        packs = self.root / "products"
        shutil.copytree(WORKSPACE / "products" / "sample-product", packs / "sample-product")
        path = packs / "sample-product" / "product.json"
        data = json.loads(path.read_text())
        data.pop("steps")
        path.write_text(json.dumps(data, ensure_ascii=False))
        self.env["FACTORY_PRODUCTS"] = str(packs)

    def test_done_without_step(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        self.assertEqual(self.job("approve-and-open").returncode, 0)
        self.assertNotIn("wait step", self.job("next", JOB_ID).stdout)
        r = self.job("step", JOB_ID, "before-done", "start")
        self.assertEqual(r.returncode, 1)
        self.assertIn("宣言していない", r.stderr)
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 0)


class PackStepsTest(FactoryCase):
    """本物のパックの steps の書き方。"""

    def test_real_packs_map_existing_skills(self):
        for prod in P.all_products():
            self.assertEqual(prod.step_problems(), [], prod.name)

    def test_sample_product_and_sample_secondary_run_test_ticket_then_feature_env(self):
        for name in ("sample-product", "sample-secondary"):
            self.assertEqual([s["skill"] for s in P.by_name(name).steps_for("before-done")],
                             ["sample-test-ticket", "sample-feature-env"])

    def test_problems_catch_missing_done_check(self):
        prod = P.Product(Path("/x"), {**json.loads((WORKSPACE / "products/sample-product/product.json").read_text()),
                                       "steps": {"before-done": [{"skill": "sample-feature-env", "done_check": "no/such/check.py"}]}})
        self.assertIn("done_check が無いか実行できない", "\n".join(prod.step_problems()))

    def test_problems_catch_the_same_skill_twice(self):
        prod = P.Product(Path("/x"), {**json.loads((WORKSPACE / "products/sample-product/product.json").read_text()),
                                       "steps": {"before-done": [{"skill": "sample-feature-env"}, {"skill": "sample-feature-env"}]}})
        self.assertIn("同じ skill が 2 回", "\n".join(prod.step_problems()))

    def test_problems_catch_unknown_step_and_missing_skill(self):
        prod = P.Product(Path("/x"), {**json.loads((WORKSPACE / "products/sample-product/product.json").read_text()),
                                       "steps": {"after-lunch": {"skill": "sample-test-ticket"},
                                                 "before-done": {"skill": "no-such-skill"}}})
        problems = "\n".join(prod.step_problems())
        self.assertIn("知らない工程 'after-lunch'", problems)
        self.assertIn("no-such-skill", problems)
