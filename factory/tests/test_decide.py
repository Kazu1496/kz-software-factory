"""判断の記録に 1 行を足すコマンド（factory/bin/decide）のテスト。

実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
DECIDE = WORKSPACE / "factory" / "bin" / "decide"
HEADER = "ts\tphase\tdecision\twhy\tevidence\tresult"


def decide(*args):
    return subprocess.run([sys.executable, str(DECIDE), *map(str, args)], capture_output=True, text=True)


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "tasks" / "api" / "decisions.tsv"

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        return [line.split("\t") for line in self.log.read_text().splitlines()]

    def test_first_row_writes_header_and_stamps_time(self):
        r = decide(self.log, "start", "round 1 を開始", "spec-v1 を読んだ", "spec-v1/plan-api.md", "open")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.log.read_text().splitlines()
        self.assertEqual(lines[0], HEADER)
        row = lines[1].split("\t")
        self.assertRegex(row[0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(row[1:], ["start", "round 1 を開始", "spec-v1 を読んだ", "spec-v1/plan-api.md", "open"])

    def test_appends_without_second_header(self):
        decide(self.log, "実装", "a", "b", "commit abc1234", "tests green")
        decide(self.log, "実装", "c", "d", "apps/x/view.py:12", "reverted")
        rows = self.rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual([r[2] for r in rows[1:]], ["a", "c"])

    def test_tabs_and_newlines_stay_in_one_cell(self):
        decide(self.log, "実装", "一行目\n二行目\tタブ", "理由\r\n続き", "x.py:1", "ok")
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(rows[1]), 6)
        self.assertEqual(rows[1][2], "一行目 二行目 タブ")
        self.assertEqual(rows[1][3], "理由 続き")

    def test_formula_like_cells_are_quoted(self):
        decide(self.log, "=SUM(A1)", "+1 する", "-が先頭", "@x", "ok")
        self.assertEqual(self.rows()[1][1:5], ["'=SUM(A1)", "'+1 する", "'-が先頭", "'@x"])

    def test_empty_cell_is_refused(self):
        r = decide(self.log, "実装", "a", "b", "  ", "ok")
        self.assertEqual(r.returncode, 1)
        self.assertIn("evidence", r.stderr)
        self.assertFalse(self.log.exists())

    def test_wrong_file_name_or_arity_is_usage_error(self):
        self.assertEqual(decide(self.log.with_name("log.tsv"), "a", "b", "c", "d", "e").returncode, 2)
        self.assertEqual(decide(self.log, "a", "b").returncode, 2)

    def test_refuses_when_history_was_overwritten(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_text("書き換えた\n")
        r = decide(self.log, "実装", "a", "b", "c", "d")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.log.read_text(), "書き換えた\n")

    def test_parallel_writers_do_not_interleave(self):
        procs = [subprocess.Popen([sys.executable, str(DECIDE), str(self.log), "実装", f"d{i}", "w", "e", "ok"])
                 for i in range(8)]
        for p in procs:
            p.wait()
        rows = self.rows()
        self.assertEqual(rows[0], HEADER.split("\t"))
        self.assertEqual(sorted(r[2] for r in rows[1:]), [f"d{i}" for i in range(8)])
        self.assertTrue(all(len(r) == 6 for r in rows))
        self.assertEqual(sum(1 for r in rows if re.match(r"^ts$", r[0])), 1)


if __name__ == "__main__":
    unittest.main()
