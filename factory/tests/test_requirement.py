"""要件のチケット（パックの requirement。SAMPLE は REQ）の記録を、job create・abandon が確かめるテスト。

本物の sample-product のパックで流す。Jira・Slack は叩かない（設計セッションが引いて・送って `job requirement` で記録する）。
"""

import json

from factory.lib import product as P
from factory.tests.test_factory import JOB_ID, FactoryCase

NOTIFY = "https://chat.example.com/archives/SAMPLE"


class RequirementCreateTest(FactoryCase):
    def setUp(self):
        super().setUp()
        (self.work / "requirement.json").unlink()
        self.write_plan()

    def record(self, **fields):
        r = {"summary": "要件", "business": "Sample Product", "size": "2-小玉-Normal", **fields}
        return self.job("requirement", JOB_ID, "--set", json.dumps({"REQ-100": r}, ensure_ascii=False))

    def test_refuses_without_record_and_tells_the_command(self):
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("requirement.json が無い", r.stderr)
        self.assertIn(f"factory/bin/job requirement {JOB_ID} --set", r.stderr)
        self.assertIn("customfield_10001", r.stderr)
        self.assertIn("--none", r.stderr)

    def test_refuses_when_business_or_size_is_empty(self):
        self.assertEqual(self.record(size="").returncode, 0)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("REQ-100: 開発規模（customfield_10002） が無い", r.stderr)

    def test_small_size_passes_and_is_copied_to_job(self):
        self.assertEqual(self.record().returncode, 0)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("警告", r.stdout)
        self.assertEqual(self.state()["requirement"]["implements"]["REQ-100"]["size"], "2-小玉-Normal")

    def test_middle_size_needs_notice_but_not_judgment(self):
        self.assertEqual(self.record(size="4-Medium-Light").returncode, 0)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("判断の依頼を送った記録が無い", r.stderr)
        self.assertIn(f"--notified REQ-100", r.stderr)
        bad = self.job("requirement", JOB_ID, "--notified", "REQ-100", "https://chat.example.com/archives/SAMPLE")
        self.assertEqual(bad.returncode, 1)  # 別のチャンネル
        ok = self.job("requirement", JOB_ID, "--notified", "REQ-100", f"{NOTIFY}/p1764800000000000")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("警告: REQ-100: 資産性の判断がまだ", r.stdout)

    def test_notice_can_be_skipped_with_reason(self):
        self.assertEqual(self.record(size="5-Medium-Normal").returncode, 0)
        self.assertIn("--notified REQ-100 --none", self.job("create", JOB_ID).stderr)
        empty = self.job("requirement", JOB_ID, "--notified", "REQ-100", "--none", input="")
        self.assertEqual(empty.returncode, 1)
        ok = self.job("requirement", JOB_ID, "--notified", "REQ-100", "--none", input="運用の開始前に設計した")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("依頼しない（運用の開始前に設計した）", self.job("requirement", JOB_ID).stdout)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("資産性の判断がまだ", r.stdout)

    def test_super_large_counts_as_target(self):
        self.assertEqual(self.record(size="6-ExtraLarge").returncode, 0)
        self.assertEqual(self.job("create", JOB_ID).returncode, 1)

    def test_other_business_does_not_need_notice(self):
        self.assertEqual(self.record(business="サンプル設備", size="5-Large").returncode, 0)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_none_needs_reason(self):
        self.assertEqual(self.job("requirement", JOB_ID, "--none", input="").returncode, 1)
        self.assertEqual(self.job("requirement", JOB_ID, "--none", input="BUG のバグ修正").returncode, 0)
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)

    def test_set_refuses_wrong_key_and_items(self):
        self.assertEqual(self.job("requirement", JOB_ID, "--set", '{"TASK-1": {"size": "x"}}').returncode, 1)
        r = self.job("requirement", JOB_ID, "--set", '{"REQ-1": {"owner": "x"}}')
        self.assertEqual(r.returncode, 1)
        self.assertIn("使えない項目: owner", r.stderr)

    def test_practice_job_is_not_checked(self):
        self.assertEqual(self.job("create", JOB_ID, "--practice").returncode, 0)

    def test_judgment_recorded_after_create_reaches_job(self):
        self.assertEqual(self.record(size="4-Medium-Light").returncode, 0)
        self.job("requirement", JOB_ID, "--notified", "REQ-100", f"{NOTIFY}/p1")
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("requirement", JOB_ID, "--set", '{"REQ-100": {"judgment": "資産"}}').returncode, 0)
        self.assertEqual(self.state()["requirement"]["implements"]["REQ-100"]["judgment"], "資産")
        skip = self.job("requirement", JOB_ID, "--notified", "REQ-100", "--none", input="不要")
        self.assertEqual(skip.returncode, 1)  # 送った記録を消さない
        self.assertIn("抜けは無い", self.job("requirement", JOB_ID).stdout)


class RequirementAbandonTest(FactoryCase):
    def create_with(self, business):
        (self.work / "requirement.json").write_text(json.dumps(
            {"implements": {"REQ-100": {"summary": "要件", "business": business, "size": "2-小玉-Normal"}}}))
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_refuses_without_choice_for_sample_product(self):
        self.create_with("Sample Product")
        r = self.job("abandon", JOB_ID, input="止める")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--requirement", r.stderr)
        self.assertIn("REQ-100", r.stderr)
        self.assertEqual(self.job("abandon", JOB_ID, "--requirement", "later", input="止める").returncode, 1)
        r = self.job("abandon", JOB_ID, "--requirement", "pending", input="止める")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["abandoned"]["requirement"], {"to": "pending", "tickets": ["REQ-100"]})
        self.assertIn("REQ-100（要件。job を取り下げた）: ペンディング に進める", self.job("ticket-status", JOB_ID).stdout)

    def test_continue_is_a_choice(self):
        self.create_with("Sample Product")
        r = self.job("abandon", JOB_ID, "--requirement", "continue", input="設計からやり直す")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("要件。job を取り下げた", self.job("ticket-status", JOB_ID).stdout)

    def test_other_business_needs_no_choice(self):
        self.create_with("サンプル設備")
        self.assertEqual(self.job("abandon", JOB_ID, input="止める").returncode, 0)

    def test_work_without_requirement_needs_no_choice(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("abandon", JOB_ID, input="止める").returncode, 0)


class RequirementPackTest(FactoryCase):
    def test_real_packs_are_well_formed(self):
        for prod in P.all_products():
            self.assertEqual(prod.requirement_spec_problems(), [], prod.name)

    def test_only_sample_product_has_asset_rules(self):
        self.assertTrue(P.by_name("sample-product").requirement.get("asset"))
        self.assertEqual(P.by_name("sample-secondary").requirement, {})

    def test_asset_target(self):
        prod = P.by_name("sample-product")
        for size, expected in (("2-小玉-Normal", False), ("4-Medium-Light", True), ("5-Large", True), ("6-ExtraLarge-Heavy", True), ("", False)):
            self.assertEqual(prod.asset_target({"business": "Sample Product", "size": size}), expected, size)
        self.assertFalse(prod.asset_target({"business": "サンプル設備", "size": "5-Large"}))

    def test_pack_problems_are_reported(self):
        prod = P.by_name("sample-product")
        prod.requirement = {"fields": {"business": "x"}, "asset": {"business": "SAMPLE"}, "guide": "無い.md"}
        problems = "\n".join(prod.requirement_spec_problems())
        for expected in ("requirement.pattern が無い", "requirement.fields.size が無い", "requirement.asset.sizes が無い",
                         "requirement.asset.notify が無い", "requirement.guide が無い"):
            self.assertIn(expected, problems)
