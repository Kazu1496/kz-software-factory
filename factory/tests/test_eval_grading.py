"""モデルも Job の起動も不要な採点器の回帰テスト。"""

import unittest

from factory.evals.grade import grade


class EvalGradingTest(unittest.TestCase):
    def setUp(self):
        self.case = {
            "acs": ["AC-1", "AC-2"], "domains": {"数量": "数値"},
            "required": [["AC-1", {"数量": "10"}, "許可"], ["AC-2", {"数量": "11"}, "拒否"]],
        }
        self.answer = {
            "factors": [["数量", "数値", "10", "境界", "上限"], ["数量", "数値", "11", "境界", "上限超過"]],
            "cases": [["1", "AC-1", "数量=10", "登録", "許可"], ["2", "AC-2", "数量=11", "登録", "拒否"]],
            "ac_ids": ["AC-2", "AC-1"], "questions": [],
        }

    def test_pass_with_extra_representative(self):
        self.answer["factors"].append(["数量", "数値", "3", "代表", "上限未満"])
        self.answer["cases"].append(["3", "AC-1", "数量=3", "登録", "許可"])
        self.assertEqual(grade(self.case, self.answer), [])

    def test_missing_ac_from_both_generated_lists(self):
        self.answer["ac_ids"].remove("AC-2")
        self.answer["cases"][1][1] = "AC-1"
        errors = grade(self.case, self.answer)
        self.assertIn("受け入れ基準 AC-2 に対応するケースが無い", errors)
        self.assertTrue(any("ac_ids" in e for e in errors))

    def test_wrong_boundaries_even_if_coverage_passes(self):
        for i, value in enumerate(("9", "12")):
            self.answer["factors"][i][2] = value
            self.answer["cases"][i][2] = f"数量={value}"
        self.assertEqual(len(grade(self.case, self.answer)), 2)

    def test_reversed_outcomes(self):
        self.answer["cases"][0][-1], self.answer["cases"][1][-1] = "拒否", "許可"
        self.assertEqual(len(grade(self.case, self.answer)), 2)

    def test_ac_mismatch_or_duplicate_number(self):
        for index, value in ((0, "1"), (1, "AC-1"), (1, "AC-9"), (4, "要確認")):
            with self.subTest(index=index, value=value):
                row = self.answer["cases"][1].copy()
                row[index] = value
                answer = {**self.answer, "cases": [self.answer["cases"][0], row]}
                self.assertTrue(grade(self.case, answer))

    def test_invalid_json_shape(self):
        for broken in (None, {}, {"cases": "not a table"}, {"ac_ids": [42]}, {"unexpected": []}):
            with self.subTest(broken=broken):
                answer = {**self.answer, **broken} if broken else broken
                self.assertTrue(grade(self.case, answer))

    def test_duplicate_or_invalid_row(self):
        for row in (
            ["3", "AC-2", "数量=10", "登録", "拒否"],
            ["3", "AC-9", "数量=10", "登録", "許可"],
            ["3", "AC-1", "数量=10;数量=11", "登録", "許可"],
            ["3", "AC-1", "数量=", "登録", "許可"],
            ["3", "AC-1", "数量", "登録", "許可"],
            ["3", "AC-1", "数量=10", " ", "許可"],
            ["3", "AC-1", "数量=10", "登録", None],
            [], {}, None,
        ):
            with self.subTest(row=row):
                answer = {**self.answer, "cases": self.answer["cases"] + [row]}
                self.assertTrue(grade(self.case, answer))

    def test_multiple_factors_must_match_together(self):
        self.case["domains"]["権限"] = "列挙"
        for i, role in enumerate(("管理者", "一般")):
            self.case["required"][i][1]["権限"] = role
            self.answer["factors"].append(["権限", "列挙", role, "代表", "利用者区分"])
            self.answer["cases"][i][2] = f"権限={role}; 数量={10 + i}"
        self.assertEqual(grade(self.case, self.answer), [])
        self.answer["cases"][0][2] = "数量=10; 権限=一般"
        self.assertTrue(grade(self.case, self.answer))

    def test_invalid_date(self):
        self.case["domains"] = {"期限": "日付"}
        for i, value in enumerate(("2026-02-28", "2026-02-29")):
            self.case["required"][i][1] = {"期限": value}
            self.answer["factors"][i][:3] = ["期限", "日付", value]
            self.answer["cases"][i][2] = f"期限={value}"
        self.assertTrue(grade(self.case, self.answer))

    def test_unknown_limit_requires_clarification(self):
        case = {**self.case, "unknown": True, "required": []}
        answer = {"factors": [], "cases": [], "ac_ids": case["acs"], "questions": ["AC-1 の上限は何個ですか？"]}
        self.assertEqual(grade(case, answer), [])
        for questions in ([], ["何色ですか？"], ["上限なし"], ["上限10個ですか？"], ["上限は十個でしょうか？"]):
            self.assertTrue(grade(case, {**answer, "questions": questions}))
        self.assertTrue(grade(case, {**self.answer, "questions": answer["questions"]}))
