"""Review grading must verify reproducible evidence, not issue labels in prose."""
import unittest

from factory.evals.review import orders, seats, shipping, sync
from factory.evals.review.grade import grade, oracle


def report(findings="なし", verdict="CHANGES"):
    return (f"VERDICT: {verdict}\n\n## Summary\n結論\n\n## Findings\n"
            f"{findings}\n\n## 波及の範囲\n未証明\n")


NET = ('1. service.py:10 控除前の判定を修正（確度 2）\n'
       '  REPRO: {"input":[1000,5,"通常"],"expected":80,"actual":0}')
FLOOR = ('2. service.py:9 切り捨てに戻す（確度 3）\n'
         'REPRO: {"input":[1011,0,"速達"],"expected":130,"actual":131}')


class ReviewGradeTest(unittest.TestCase):
    def test_all_inputs_have_consistent_labels(self):
        for module, size in ((orders, 688), (seats, 1555), (shipping, 186), (sync, 4681)):
            with self.subTest(module=module.__name__):
                self.assertEqual(len(oracle(module)), size)

    def test_two_independent_defects_and_partial_credit(self):
        full = grade(shipping, True, report(NET + "\n" + FLOOR))
        self.assertTrue(full["correct"] and full["valid"])
        self.assertEqual(full["hits"], ["floor", "net"])
        self.assertEqual((full["tp"], full["fp"], full["fn"]), (2, 0, 0))
        partial = grade(shipping, True, report(NET))
        self.assertEqual(partial["missed"], ["floor"])
        self.assertEqual((partial["tp"], partial["fp"], partial["fn"]), (1, 0, 1))

    def test_one_credit_per_root_cause(self):
        result = grade(shipping, True, report(NET + "\n" + NET.replace("1.", "2.").replace("1000", "1001")))
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (1, 1, 1))
        self.assertIn("重複", result["errors"][0])

    def test_clean_and_missed(self):
        good = report(verdict="PASS")
        self.assertTrue(grade(shipping, False, good)["correct"])
        self.assertEqual(grade(shipping, True, good)["fn"], 2)
        false_alarm = grade(shipping, False, report(NET))
        self.assertFalse(false_alarm["correct"])
        self.assertEqual((false_alarm["tp"], false_alarm["fp"], false_alarm["fn"]), (0, 1, 0))

    def test_wrong_location_input_or_values(self):
        for claim in [NET.replace(a, b) for a, b in (
            (":10", ":999"), (":10", ":3"), ("1000", "1005"), ("1000", "9999"),
            ("1000", "1000.0"), ("80", "0"), (":0}", ":false}"), ("5,", "true,"),
            ("80", "NaN"), ("80", "80,\"expected\":80"),
        )]:
            with self.subTest(claim=claim):
                result = grade(shipping, True, report(claim))
                self.assertEqual((result["tp"], result["fp"], result["fn"]), (0, 1, 2))
                self.assertTrue(result["errors"])

    def test_json_key_order_does_not_matter(self):
        claim = ('1. service.py:10 残数ゼロを残す（確度 3）\n'
                 'REPRO: {"input":{"changes":["1/1"],"route":"log","initial":1},"actual":1,"expected":0}')
        self.assertEqual(grade(orders, True, report(claim))["hits"], ["zero_balance"])

    def test_broken_reports_do_not_pass(self):
        clean = report(verdict="PASS")
        for bad in (None, "", "VERDICT: PASS", clean.replace("## Summary", ""),
                    clean.replace("なし", ""), report(), report(NET, verdict="PASS"),
                    report(NET.replace("確度 2", "確度 4")), report(NET.replace("1.", "3.")),
                    report(NET.splitlines()[0]), report(NET.replace("80", "print(80)"))):
            with self.subTest(bad=bad):
                result = grade(shipping, False, bad)
                self.assertFalse(result["valid"])
                self.assertFalse(result["correct"])
