"""月初の工数割合の下書き（factory/lib/effort.py）のテスト。"""

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import effort as EF  # noqa: E402


def job(jid, history, created, ended=None, stage="done", **extra):
    return {"id": jid, "created": created, "ended": ended, "stage": stage, "history": history, **extra}


def moved(at, a, b):
    return {"at": at, "event": f"{a} → {b}"}


class EffortTest(unittest.TestCase):
    NOW = datetime(2026, 12, 4, tzinfo=timezone.utc)

    def test_groups_by_requirement_and_clips_to_month(self):
        a = job("TASK-1/a", [moved("2026-11-30T22:00:00Z", "building", "human-review"),
                             moved("2026-12-01T02:00:00Z", "human-review", "done")],
                "2026-11-30T20:00:00Z", "2026-12-01T02:00:00Z",
                requirement={"implements": {"REQ-1": {"judgment": "資産"}}})
        b = job("TASK-2/b", [moved("2026-11-10T03:00:00Z", "building", "done")], "2026-11-10T00:00:00Z",
                "2026-11-10T03:00:00Z", jira={"TASK-2": {"implements": ["REQ-2"]}})
        c = job("TASK-3/c", [moved("2026-11-11T01:00:00Z", "building", "done")], "2026-11-11T00:00:00Z",
                "2026-11-11T01:00:00Z")
        rep = EF.month_effort([a, b, c], "2026-11", now=self.NOW)
        rows = {r["requirement"]: r for r in rep["rows"]}
        self.assertEqual(rows["REQ-1"]["sec"], 4 * 3600)  # 11/30 20:00〜12/01 00:00 だけ
        self.assertEqual(rows["REQ-1"]["asset"], "資産")
        self.assertEqual(rows["REQ-2"]["sec"], 3 * 3600)
        self.assertEqual(rows[EF.NONE_KEY]["sec"], 3600)
        self.assertEqual(rep["rows"][-1]["requirement"], EF.NONE_KEY)
        self.assertAlmostEqual(sum(r["share"] for r in rep["rows"]), 1.0, places=2)

    def test_running_job_counts_until_now_and_practice_is_skipped(self):
        running = job("TASK-1/a", [], "2026-12-03T00:00:00Z", stage="building",
                      requirement={"implements": {"REQ-1": {}, "REQ-2": {}}})
        practice = job("TASK-9/p", [], "2026-12-01T00:00:00Z", stage="building", practice=True)
        rep = EF.month_effort([running, practice], "2026-12", now=self.NOW)
        self.assertEqual([r["requirement"] for r in rep["rows"]], ["REQ-1", "REQ-2"])
        self.assertEqual(rep["rows"][0]["sec"], 12 * 3600)  # 24 時間を 2 つの要件で等分

    def test_month_range_crosses_year(self):
        start, end = EF.month_range("2026-12")
        self.assertEqual((start.month, end.year, end.month), (12, 2027, 1))


if __name__ == "__main__":
    unittest.main()
