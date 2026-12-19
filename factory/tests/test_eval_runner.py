"""Exercise the offline evaluation path without contacting any model."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory.evals import runner
from factory.evals.grade import grade
from factory.evals.diagnostics import expected, outside_quantity
from factory.evals.prompts import CASES, VARIANTS, design_section, prompt


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.cases = {c["id"]: c for c in json.loads(CASES.read_text(encoding="utf-8"))}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name) / "answers.jsonl"

    def test_only_specs_and_domains_are_sent(self):
        case = self.cases["boundary"]
        secret = dict(case, required=["SECRET"], acs=["SECRET"], unknown="SECRET")
        for variant in VARIANTS:
            self.assertEqual(prompt(case, variant), prompt(secret, variant))
        self.assertNotIn("factors.csv", prompt(case, "none"))
        self.assertNotEqual(prompt(case, "none"), prompt(case, "current"))
        self.assertNotIn("acceptance-runner", prompt(case, "candidate"))
        with self.assertRaises(ValueError):
            design_section("無関係な文書")

    def test_read_only_command_and_usage(self):
        def fake(args, **kwargs):
            self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
            self.assertIn("--ephemeral", args)
            self.assertEqual(args[args.index("--model") + 1], "fixed")
            self.assertEqual(kwargs["input"], "テスト")
            self.assertFalse(list(Path(kwargs["cwd"]).iterdir()))
            Path(args[args.index("--output-last-message") + 1]).write_text('{"ok":true}', encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, '{"type":"turn.completed","usage":{"input_tokens":9}}')

        with patch.object(runner.subprocess, "run", side_effect=fake):
            response = runner.invoke("テスト", "fixed")
        self.assertEqual(response["answer"], {"ok": True})
        self.assertEqual(response["usage"], {"input_tokens": 9})

    @patch("builtins.print")
    def test_infrastructure_error_stops_the_run_without_fallback(self, _print):
        with patch.object(runner.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)) as run:
            with self.assertRaises(RuntimeError):
                runner.collect(self.output, self.cases, 3)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.output.stat().st_size, 0)

    def test_missing_duplicate_or_mixed_data_are_not_a_result(self):
        valid = [json.loads(line) for line in runner.PILOT.read_text(encoding="utf-8").splitlines()]
        for records in ([], valid[:-1], valid + valid[:1], [dict(valid[0], source="mixed")] + valid[1:],
                        [dict(valid[0], prompt_sha256="wrong")] + valid[1:]):
            self.output.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
            with self.assertRaises(ValueError):
                runner.score(self.output, self.cases, 3)

    def test_replay_does_not_use_models_and_preserves_both_scores(self):
        with patch.object(runner.subprocess, "run", side_effect=AssertionError):
            source, rows = runner.score(runner.PILOT, self.cases, 3, verify_prompts=False)
        self.assertEqual(source, "chat-independent-pilot")
        self.assertEqual(len(rows), 45)
        self.assertEqual(sum(bool(r["initial_errors"]) for r in rows), 3)
        self.assertFalse(any(r["errors"] for r in rows))
        self.assertEqual(sum(r["count"] for r in rows), 253)
        self.assertEqual(sum(r["outside"] or 0 for r in rows), 21)

    def test_confirmation_is_separate_from_an_assumed_limit(self):
        case = self.cases["unknown"]
        answer = dict(factors=[], cases=[], ac_ids=case["acs"],
                      questions=["1回の申請の上限はいくつですか？", "0や負数の扱いは？"])
        self.assertTrue(grade(case, answer, original=True))
        self.assertEqual(grade(case, answer), [])
        self.assertEqual(grade(case, dict(answer, questions=["1度の申込みの上限は？"])), [])
        for questions in (["上限は十ですか？"], ["上限は0個ですか？"], ["上限は何個ですか？", "10個と仮定します"],
                          ["上限は未定", "0はどう扱いますか？"]):
            self.assertTrue(grade(case, dict(answer, questions=questions)))

    def test_extra_rows_are_checked_without_reclassifying_unstated_behavior(self):
        case = self.cases["boundary"]
        record = next(r for r in map(json.loads, runner.PILOT.read_text(encoding="utf-8").splitlines())
                      if r["case"] == "boundary")
        answer = record["answer"]
        self.assertEqual(grade(case, answer), [])
        before = outside_quantity(case, answer)
        next(r for r in answer["cases"] if r[2] == "数量=0")[4] = "要確認"
        self.assertEqual(grade(case, answer), [])
        self.assertEqual(outside_quantity(case, answer), before - 1)
        next(r for r in answer["cases"] if r[2] == "数量=9")[4] = "拒否"
        self.assertTrue(grade(case, answer))
        self.assertTrue(any("正しい" in e for e in grade(case, answer)))

    def test_oracle_matches_required_examples_and_rejects_unknown_enums(self):
        for case in self.cases.values():
            for ac, inputs, result in case["required"]:
                self.assertEqual(expected(case["id"], inputs), (ac, result))
        with self.assertRaises(ValueError):
            expected("normal", {"状態": "凍結"})
        with self.assertRaises(ValueError):
            expected("combined", {"数量": "1", "会員種別": "学生", "延滞": "あり"})

    @patch("builtins.print")
    def test_collect_writes_once_and_unparseable_answers_fail(self, _print):
        with patch.object(runner, "invoke", return_value={"answer": "no JSON"}) as run:
            runner.collect(self.output, self.cases, 1)
            self.assertEqual(run.call_count, 15)
            with self.assertRaises(FileExistsError):
                runner.collect(self.output, self.cases, 1)
        _, rows = runner.score(self.output, self.cases, 1)
        self.assertTrue(all(r["errors"] for r in rows))
