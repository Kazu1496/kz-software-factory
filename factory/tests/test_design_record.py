"""Regression tests using fictional integration fixtures."""

import json
import unittest
from pathlib import Path

from test_factory import JOB_ID, FactoryCase
from test_kinds import BUGFIX_SECTIONS, KIND_PLAN

AUTOMATION = "詳細設計（DD）の作成・レビューを管理するチケット"
GOOD = "## 背景\nTODO項目の更新\n\n## 方針\n編集フォームを追加する\n\n## 論点と判断\n- 空の項目名は登録しない\n"
DESIGN = "設計チケット"
CAUSE = "[DEV] バグ原因"


class DesignRecordTest(FactoryCase):
    def setUp(self):
        super().setUp()
        (self.work / "design-records.json").unlink()
        self.write_plan()

    def record(self, item, body, target="TASK-220"):
        return self.job("design-record", JOB_ID, item, target, input=body)

    def test_refuses_create_without_record_and_tells_how(self):
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("「設計チケット」の記録が無い", r.stderr)
        self.assertIn(f"factory/bin/job design-record {JOB_ID} '設計チケット' <チケットのキー>", r.stderr)
        self.assertNotIn("バグ原因", r.stderr)  # feature の job に当たるのは設計チケットだけ

    def test_refuses_the_automation_text_left_as_is(self):
        r = self.record(DESIGN, AUTOMATION)  # TASK-220 の説明が自動化の 1 行のままだった形
        self.assertEqual(r.returncode, 1)
        self.assertIn("見出し「背景」が無い", r.stderr)
        self.assertIn("見出し「方針」が無い", r.stderr)
        self.assertIn("見出し「論点と判断」が無い", r.stderr)
        self.assertEqual(self.job("create", JOB_ID).returncode, 1)

    def test_refuses_leftover_automation_text_even_with_headings(self):
        r = self.record(DESIGN, GOOD + "\n" + AUTOMATION)
        self.assertEqual(r.returncode, 1)
        self.assertIn("自動化の文", r.stderr)

    def test_automation_text_with_half_width_parens_is_refused(self):
        # Jira から読み戻すと括弧が半角になったり改行が挟まったりする
        r = self.record(DESIGN, GOOD + "\n詳細設計(DD)の作成・\nレビューを管理するチケット\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("自動化の文", r.stderr)

    def test_broken_records_file_is_refused_not_overwritten(self):
        (self.work / "design-records.json").write_text("{broken")
        r = self.record(DESIGN, GOOD)
        self.assertEqual(r.returncode, 1)
        self.assertIn("読めない", r.stderr)
        self.assertEqual((self.work / "design-records.json").read_text(), "{broken")

    def test_refactor_job_needs_design_ticket_too(self):
        (self.work / "plan-be.md").write_text(KIND_PLAN.format(kind="refactor", task="calc", owned="apps/foo/*"))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("「設計チケット」の記録が無い", r.stderr)

    def test_refuses_missing_heading(self):
        r = self.record(DESIGN, "## 背景\nあ\n\n## 方針\nい\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("見出し「論点と判断」が無い", r.stderr)

    def test_designdoc_link_passes_without_headings(self):
        # 1 日程度より大きい案件は DesignDoc に書き、設計チケットの説明はリンクだけにする
        r = self.record(DESIGN, "DesignDoc: https://tickets.example.com/wiki/spaces/APP/pages/1000000\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)

    def test_reference_link_alone_does_not_pass(self):
        # 参考に PRD のリンクを貼っただけでは、まとめの代わりにならない
        r = self.record(DESIGN, "参考: https://tickets.example.com/wiki/spaces/SAMPLE/pages/1000000\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("見出し「背景」が無い", r.stderr)

    def test_designdoc_link_with_automation_text_left_is_refused(self):
        r = self.record(DESIGN, AUTOMATION + "\nDesignDoc: https://tickets.example.com/wiki/spaces/APP/pages/1000000\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("自動化の文", r.stderr)

    def test_missing_headings_tells_the_designdoc_alternative(self):
        r = self.record(DESIGN, "方針は SMS 認証\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("リンク", r.stderr)

    def test_refuses_bad_ticket_key_and_unknown_item(self):
        self.assertEqual(self.record(DESIGN, GOOD, target="abc").returncode, 1)
        self.assertEqual(self.record("説明", GOOD).returncode, 1)

    def test_good_body_passes_and_is_copied_without_body(self):
        r = self.record(DESIGN, GOOD)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = self.state()["design_records"][DESIGN]
        self.assertEqual(rec["ticket"], "TASK-220")
        self.assertNotIn("body", rec)

    def test_none_needs_reason(self):
        self.assertEqual(self.job("design-record", JOB_ID, DESIGN, "--none", input="").returncode, 1)
        self.assertEqual(self.job("design-record", JOB_ID, DESIGN, "--none", input="案件が無い BUG").returncode, 0)
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)

    def test_listing_shows_state(self):
        self.assertIn("未記録", self.job("design-record", JOB_ID).stdout)
        self.record(DESIGN, GOOD)
        self.assertIn("記録済み TASK-220", self.job("design-record", JOB_ID).stdout)

    def test_practice_job_is_not_checked(self):
        self.assertEqual(self.job("create", JOB_ID, "--practice").returncode, 0)


class PackDeclarationTest(unittest.TestCase):
    def test_every_declared_rule_exists(self):
        # 継承したパック（sample-secondary）が継承元のルールを指すときも、拒否の文にルールが出るように
        root = Path(__file__).resolve().parents[2] / "products"
        for pack in root.glob("*/product.json"):
            for spec in json.loads(pack.read_text()).get("design_records") or []:
                if spec.get("rule"):
                    self.assertTrue((pack.parent / spec["rule"]).exists(), f"{pack.parent.name}: {spec['rule']}")


class BugCauseRecordTest(FactoryCase):
    def setUp(self):
        super().setUp()
        (self.work / "design-records.json").unlink()
        (self.work / "plan-be.md").write_text(KIND_PLAN.format(kind="bugfix", task="calc", owned="apps/foo/*")
                                              + BUGFIX_SECTIONS.format(e2e="なし"))

    def test_bugfix_needs_cause_not_design_ticket(self):
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("「[DEV] バグ原因」の記録が無い", r.stderr)
        self.assertNotIn("「設計チケット」", r.stderr)

    def test_empty_cause_is_refused_and_filled_one_passes(self):
        r = self.job("design-record", JOB_ID, CAUSE, "TASK-217", input="  \n")  # 欄が空のままだった形
        self.assertEqual(r.returncode, 1)
        self.assertIn("本文が空", r.stderr)
        self.assertEqual(self.job("design-record", JOB_ID, CAUSE, "TASK-217", input="再読み込みで状態を持ち直さない").returncode, 0)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads((self.work / "job" / "job.json").read_text())["design_records"][CAUSE]["ticket"], "TASK-217")


if __name__ == "__main__":
    unittest.main()
