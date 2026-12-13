"""人の介入の集計（factory/lib/interventions.py）と、incidents.md から Issue への移行の読み取りのテスト。

履歴の文言は factory/bin/job の log() が書く形にそろえる。文言を変えたらここも直す。
実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import interventions as I  # noqa: E402

_spec = importlib.util.spec_from_file_location("incidents_to_issues", WORKSPACE / "scripts" / "harness" / "incidents-to-issues.py")
MIG = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MIG)


def h(at, event):
    return {"at": f"2026-11-28T{at}:00Z", "event": event}


def sample_job():
    """問い 3 つ（2 つは仮決定どおり、1 つは作り直し）・受け入れの止まり・タスクの blocked・PR レビューの差し戻し・承認。"""
    return {
        "id": "TASK-9001/sample", "stage": "done", "spec_version": 3, "practice": False,
        "created": "2026-11-28T10:00:00Z", "ended": "2026-11-28T20:00:00Z",
        "questions": {
            "Q-1": {"task": "api", "blocking": False, "asked": "2026-11-28T10:10:00Z"},
            "Q-2": {"task": "api", "blocking": False, "asked": "2026-11-28T10:20:00Z"},
            "Q-3": {"task": "api", "blocking": True, "asked": "2026-11-28T10:30:00Z"},
        },
        "answers": {"A-1": {"changed": []}, "A-2": {"changed": ["plan-be.md"]}},
        "history": [
            h("10:00", "create: タスク api / リスク high"),
            h("10:10", "ask Q-1（api、non-blocking）"),
            h("10:20", "ask Q-2（api、non-blocking）"),
            h("10:30", "ask Q-3（api、blocking）"),
            h("11:00", "answer A-1（Q-1, Q-2、仮決定どおり）"),
            h("11:30", "answer A-2（Q-3、作り直し: api）"),
            h("12:00", "building → integrating（統合 round 1）"),
            h("12:10", "integrating → accepting"),
            h("12:20", "accepting → needs-human（受け入れテスト round 1 が ACCEPT: BLOCKED。画面が起動していない）"),
            h("13:20", "needs-human → building（feedback-1.md、rework: api）"),
            h("13:30", "task api: build → blocked（job を needs-human へ）"),
            h("14:30", "needs-human → building（feedback-2.md、rework: api、plan の直しで spec-v3）"),
            h("15:00", "building → integrating（統合 round 2）"),
            h("15:10", "integrating → accepting"),
            h("15:20", "accepting → reviewing"),
            h("15:30", "reviewing → building（rework: api）"),
            h("16:00", "building → integrating（統合 round 3）"),
            h("16:30", "reviewing → approving"),
            h("16:40", "approving → human-review（PR: api https://github.com/o/r/pull/1）"),
            h("18:40", "human-review → building（feedback-3.md、rework: api）"),
            h("19:00", "approving → human-review（PR: api https://github.com/o/r/pull/1）"),
            h("20:00", "human-review → done"),
        ],
    }


class EventsTest(unittest.TestCase):
    def setUp(self):
        self.events = I.events_of(sample_job())

    def kinds(self):
        return [(e["kind"], e["stage"]) for e in self.events]

    def test_each_question_counts_once_with_its_answer(self):
        confirm = [e for e in self.events if e["kind"] == "confirm"]
        self.assertEqual([e["ref"] for e in confirm], ["Q-1→A-1", "Q-2→A-1"])
        self.assertEqual(confirm[0]["wait_sec"], 50 * 60)
        self.assertFalse(confirm[0]["heavy"])

    def test_answer_with_rework_is_heavy_and_marks_plan_change(self):
        change = next(e for e in self.events if e["kind"] == "change")
        self.assertEqual((change["stage"], change["wait_sec"], change["plan_change"], change["heavy"]),
                         ("building", 60 * 60, True, True))

    def test_unblock_is_attributed_to_the_stage_that_stopped(self):
        unblocks = [e for e in self.events if e["kind"] == "unblock"]
        self.assertEqual([(e["stage"], e["wait_sec"]) for e in unblocks], [("accepting", 3600), ("building", 3600)])
        self.assertIn("ACCEPT: BLOCKED", unblocks[0]["why"])
        self.assertEqual(unblocks[0]["ref"], "feedback-1.md")
        self.assertTrue(unblocks[1]["plan_change"])

    def test_human_review_rework_counts_but_approval_does_not(self):
        rework = [e for e in self.events if e["kind"] == "rework"]
        self.assertEqual(len(rework), 1)
        self.assertEqual((rework[0]["stage"], rework[0]["wait_sec"], rework[0]["blocking"]), ("human-review", 2 * 3600, False))

    def test_detail_reads_the_feedback_file_when_the_job_dir_is_given(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "feedback-3.md").write_text("\n文言を「登録する」に直す\n詳しくは…\n")
            rework = next(e for e in I.events_of(sample_job(), Path(d)) if e["kind"] == "rework")
        self.assertEqual(rework["detail"], "文言を「登録する」に直す")

    def test_events_are_in_time_order(self):
        ats = [e["at"] for e in self.events]
        self.assertEqual(ats, sorted(ats))


class TimezoneTest(unittest.TestCase):
    def test_offsets_other_than_z_are_compared_in_utc(self):
        job = sample_job()
        job["history"].append({"at": "2026-11-29T06:00:00+09:00", "event": "done → human-review（手で戻した）"})
        job["history"].append({"at": "2026-11-29T07:00:00+09:00", "event": "human-review → building（feedback-4.md、rework: api）"})
        rework = [e for e in I.events_of(job) if e["kind"] == "rework"]
        self.assertEqual(rework[-1]["at"], "2026-11-28T22:00:00Z")
        self.assertEqual(rework[-1]["wait_sec"], 3600)

    def test_utc(self):
        self.assertEqual(I.utc("2026-11-30T12:00:00+09:00"), "2026-11-30T03:00:00Z")
        self.assertEqual(I.utc("2026-11-30T03:00:00Z"), "2026-11-30T03:00:00Z")
        self.assertEqual(I.utc("壊れた"), "壊れた")


class SummaryTest(unittest.TestCase):
    def test_by_stage_and_auto_rework(self):
        s = I.summarize(sample_job())
        self.assertEqual(s["by_stage"]["building"]["light"], 2)
        self.assertEqual(s["by_stage"]["building"]["heavy"], 2)  # 答えで作り直し・blocked の止まり
        self.assertEqual(s["by_stage"]["accepting"]["heavy"], 1)
        self.assertEqual(s["by_stage"]["human-review"]["heavy"], 1)
        self.assertEqual(s["by_stage"]["reviewing"]["auto_rework"], 1)  # レビュアーの差し戻しは人の介入ではない
        self.assertEqual(s["totals"]["heavy"], 4)
        self.assertEqual(s["totals"]["plan_changes"], 2)

    def test_wait_does_not_double_count_overlapping_questions(self):
        s = I.summarize(sample_job())
        # 問い: 10:10〜11:30（重なりをまとめて 80 分）・止まり 2 時間・PR レビュー 2 時間
        self.assertEqual(s["totals"]["wait_sec"], (80 + 120 + 120) * 60)
        self.assertAlmostEqual(s["totals"]["autonomy"], round(1 - 320 / 600, 3))


class FindingsTest(unittest.TestCase):
    def test_repeated_heavy_interventions_in_the_same_stage_become_findings(self):
        a, b = sample_job(), sample_job()
        b["id"] = "TASK-9002/other"
        found = {f["fp"]: f for f in I.findings([I.summarize(a), I.summarize(b)])}
        self.assertIn("rework:human-review", found)
        self.assertEqual(found["rework:human-review"]["jobs"], ["TASK-9001/sample", "TASK-9002/other"])
        self.assertIn("unblock:accepting", found)

    def test_a_single_occurrence_is_not_a_finding(self):
        found = {f["fp"] for f in I.findings([I.summarize(sample_job())])}
        self.assertNotIn("rework:human-review", found)
        self.assertNotIn("unblock:accepting", found)

    def test_many_confirmations_in_one_job(self):
        job = sample_job()
        for n in range(4, 9):
            job["questions"][f"Q-{n}"] = {"task": "api", "blocking": False, "asked": "2026-11-28T10:40:00Z"}
        job["history"].insert(5, h("10:50", "answer A-3（Q-4, Q-5, Q-6, Q-7, Q-8、仮決定どおり）"))
        found = {f["fp"]: f for f in I.findings([I.summarize(job)])}
        self.assertEqual(found["confirm:many"]["count"], 7)


INCIDENTS = """# ハーネスの失敗記録

## まだ塞いでいないもの（架空の例。利用先で確認する）

| 日付 | 失敗 | 塞ぐ案 |
|---|---|---|
| 2026-11-06 | マージ済みの PR のブランチに push した | push の前に状態を見る hook |
| 2026-11-12 | zsh で変数が単語に分かれなかった | スクリプトは bash で書く（ガイド） |

## 記録

### 2026-11-27 仕様の変更を記録しなかった
- 起きたこと: 台帳だけ直した
- 塞ぎ方: センサー案: spec-sync.py が未記録の候補を出す
- 状態: 検討中

### 2026-11-28 塞いだもの
- 起きたこと: x
- 状態: 対応済み（PR #60）
"""


class IncidentMigrationTest(unittest.TestCase):
    def test_table_rows_and_open_records_are_migrated(self):
        items = MIG.parse(INCIDENTS)
        self.assertEqual([i["title"] for i in items],
                         ["マージ済みの PR のブランチに push した", "zsh で変数が単語に分かれなかった", "仕様の変更を記録しなかった"])
        self.assertEqual([i["fix"] for i in items], ["sensor", "guide", "sensor"])

    def test_fingerprints_are_stable(self):
        self.assertEqual([i["fp"] for i in MIG.parse(INCIDENTS)], [i["fp"] for i in MIG.parse(INCIDENTS)])
        self.assertRegex(MIG.parse(INCIDENTS)[0]["fp"], r"^incident:2026-11-06-[0-9a-f]{8}$")


if __name__ == "__main__":
    unittest.main()
