"""人の PR レビューの指摘のうち、自律のレビューが拾えなかったもの（すり抜け）の集計（factory/lib/escapes.py）のテスト。

実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import sys
import tempfile
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import escapes as E  # noqa: E402

SELF_REVIEW = """PR のセルフレビューへの対応。
- [must] apps/x/repo_impl.py:44: Model.save で永続化しない
- [nits] apps/x/tests/test_a.py:12: テスト名と中身がずれている
- [ask] 全体: ファイルの無い指摘は数えない
"""

FROM_REVIEW = """# 人の PR レビュー

## 全体コメント

セルフレビュー

## C-1 `apps/y/view.py:3`

![imo](https://img.shields.io/badge/review-imo-yellow.svg)

権限の絞り込みのテストを足す

## 補足（設計セッション）

plan を直した
"""


def job():
    return {
        "id": "TASK-9001/sample",
        "agents_started": {"review-code@1": "2026-11-28T10:00:00Z", "review-code@2": "2026-11-28T12:00:00Z"},
        "history": [
            {"at": "2026-11-28T11:00:00Z", "event": "approving → human-review（PR: x）"},
            {"at": "2026-11-28T11:30:00Z", "event": "human-review → building（feedback-1.md、rework: api）"},
            {"at": "2026-11-28T13:00:00Z", "event": "approving → human-review（PR: x）"},
            {"at": "2026-11-28T13:30:00Z", "event": "human-review → building（feedback-2.md、rework: api）"},
            {"at": "2026-11-28T14:00:00Z", "event": "needs-human → building（feedback-3.md、rework: api）"},
        ],
    }


class ItemsTest(unittest.TestCase):
    def test_line_items_with_a_file(self):
        self.assertEqual([(i["tag"], i["path"]) for i in E.items(SELF_REVIEW)],
                         [("must", "apps/x/repo_impl.py"), ("nits", "apps/x/tests/test_a.py")])

    def test_comment_headings_with_a_badge(self):
        [item] = E.items(FROM_REVIEW)
        self.assertEqual((item["tag"], item["path"], item["text"]), ("imo", "apps/y/view.py", "権限の絞り込みのテストを足す"))


class EscapesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.jd = Path(self.tmp.name)
        (self.jd / "feedback-1.md").write_text(SELF_REVIEW)
        (self.jd / "feedback-2.md").write_text(FROM_REVIEW)
        (self.jd / "feedback-3.md").write_text("- [must] apps/z/a.py:1: needs-human からの指示は人の PR レビューではない\n")
        for n, findings in ((1, "1. apps/x/repo_impl.py:40 保存の仕方が規約と違う\n"), (2, "なし\n")):
            d = self.jd / "review" / f"round-{n}"
            d.mkdir(parents=True)
            (d / "review-code.md").write_text(f"VERDICT: PASS\n\n## Findings\n{findings}\n## Notes\n- apps/y/view.py は見た\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_matched_against_the_last_review_round_before_the_rework(self):
        escs = E.escapes_of(job(), self.jd)
        self.assertEqual([(e["feedback"], e["round"], e["path"], e["caught"]) for e in escs], [
            ("feedback-1.md", 1, "apps/x/repo_impl.py", True),   # round 1 の Findings が同じファイルを挙げた
            ("feedback-1.md", 1, "apps/x/tests/test_a.py", False),
            ("feedback-2.md", 2, "apps/y/view.py", False),       # Notes に名前があっても Findings でなければ拾えていない
        ])
        self.assertEqual(E.summarize(escs), {"total": 3, "escaped": 2, "caught": 1, "by_tag": {"nits": 1, "imo": 1}})

    def test_a_finding_needs_two_jobs(self):
        escs = E.escapes_of(job(), self.jd)
        self.assertEqual(E.findings([("a", escs)]), [])
        [seed] = E.findings([("a", escs), ("b", escs)])
        self.assertEqual((seed["fp"], seed["count"], seed["jobs"]), ("escape:human-review", 4, ["a", "b"]))


if __name__ == "__main__":
    unittest.main()
