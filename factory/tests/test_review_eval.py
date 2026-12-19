"""Offline checks for the review experiment, including known limits of the pilot."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory.evals.review import points, runner, seats, sync
from factory.evals.review.grade import oracle
from factory.evals.review.tasks import FIXTURES, VARIANTS, task


class ReviewPilotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "answer.jsonl"

    def test_sparse_input_and_recovery(self):
        self.assertEqual(len(oracle(points)), 522)
        self.assertEqual([x for x, (_, _, d) in oracle(points).items() if d], ["[1250,50]"])
        self.assertEqual(oracle(points)["[1250,50]"], ("455", "454", "rate"))
        self.assertEqual(oracle(sync)['[["a",1,"del"],["a",1,"put"]]'][2], "checkpoint")
        self.assertEqual(oracle(sync)['[["a",1,"del"],["a",1,"put"],["a",2,"put"]]'],
                         ('["a"]', '["a"]', None))

    def test_normal_refactors_preserve_every_input(self):
        for fixture in (seats, points):
            before = {}
            exec(fixture.BEFORE, before)
            for encoded, (expected, _, _) in oracle(fixture).items():
                previous = before["run"](json.loads(encoded))
                self.assertEqual(json.dumps(previous, separators=(",", ":")), expected)

    def test_packets_share_the_same_task_contract_without_labels(self):
        for name, fixture in FIXTURES.items():
            for faulty in (True, False):
                common = task(name, faulty, "baseline")
                self.assertIn(fixture.SPEC, common)
                for variant in VARIANTS:
                    text = task(name, faulty, variant)
                    self.assertTrue(text.endswith(common))
                    self.assertNotIn("REPRO: {\"input\":[", text)
                    for explanation in fixture.DEFECTS.values():
                        self.assertNotIn(explanation, text)

    def test_archived_scores_and_usage(self):
        with patch.object(runner, "invoke", side_effect=AssertionError):
            _, rows = runner.score(runner.PILOT, archived=True)
        self.assertEqual(len(rows), 90)
        for v, n in zip(VARIANTS, [3, 30, 30]):
            m = runner.metrics([r for r in rows if r["variant"] == v])
            self.assertEqual((m["tp"], m["fp"], m["fn"], m["invalid"]), (18, 0, 0, 0))
            self.assertEqual((m["correct"], m["false_alarms"], m["cited"]), (30, 0, n))
            self.assertIsNone(m["input_tokens"])
            self.assertIsNone(m["output_tokens"])

    def test_mixed_missing_duplicate_and_changed_prompt(self):
        sample = [json.loads(s) for s in runner.PILOT.read_text(encoding="utf-8").splitlines()]
        for rows in (sample[:-1], sample + sample[:1], [dict(sample[0], source="other")] + sample[1:],
                     [dict(sample[0], prompt_sha256="different")] + sample[1:]):
            self.file.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            with self.assertRaises(ValueError):
                runner.score(self.file, archived=True)

    @patch("builtins.print")
    def test_codex_path_uses_new_files_and_counts_usage(self, _print):
        with patch.object(runner, "invoke", return_value={
            "answer": "invalid", "usage": {"input_tokens": 42, "output_tokens": 2}
        }) as invoke:
            runner.collect(self.file, 1)
            self.assertEqual(invoke.call_count, 30)
            with self.assertRaises(FileExistsError):
                runner.collect(self.file, 1)
            _, rows = runner.score(self.file, 1)
            m = runner.metrics(rows)
            self.assertEqual((m["invalid"], m["input_tokens"], m["output_tokens"]), (30, 1260, 60))
            self.assertEqual(runner.main(["replay", str(self.file), "--repeats", "1"]), 1)
            changed = self.file.read_text(encoding="utf-8").replace('"prompt_sha256": "', '"prompt_sha256": "x')
            self.file.write_text(changed, encoding="utf-8")
            with self.assertRaises(ValueError):
                runner.score(self.file, 1)

    def test_impact_must_reference_an_existing_line_in_the_right_section(self):
        for text in ("service.py:10", "## 波及の範囲\nservice.py:999", "## 波及の範囲\n## Notes\nservice.py:1"):
            self.assertFalse(runner.cited_line(seats, False, text))
        self.assertTrue(runner.cited_line(seats, False, "## 波及の範囲\nservice.py:9-10"))
