"""scripts/manual/compare.mjs（プロトタイプの案を並べた compare.html）のテスト。node が無ければ飛ばす。

実行: PYTHONPATH=factory/tests python3 -m unittest factory/tests/test_manual_compare.py
"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
COMPARE = WORKSPACE / "scripts" / "manual" / "compare.mjs"

MANUAL_A = """# 案 A

## 1. 項目詳細を開く

![手順 1](step-01.png)

## 2. 「更新登録」を押す（AC-1）

![手順 2](step-02.png)

> 確認のモーダルが出る
"""

MANUAL_B = """# 案 B

## 1. 項目一覧で選ぶ（AC-1）

![手順 1](step-01.png)
"""


def definition(**over):
    d = {
        "title": "更新登録の入り口",
        "question": "どの画面から始めるか",
        "axes": ["操作の手数", "誤操作の起きにくさ"],
        "recommend": "a",
        "variants": [
            {"id": "a", "name": "案 A", "dir": "a", "idea": "1 件ずつ", "axes": {"操作の手数": "3 クリック"}},
            {"id": "b", "name": "案 B", "dir": "b", "idea": "一括"},
        ],
    }
    d.update(over)
    return d


@unittest.skipUnless(shutil.which("node"), "node が無い")
class CompareTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for name, md in (("a", MANUAL_A), ("b", MANUAL_B)):
            (self.tmp / name).mkdir()
            (self.tmp / name / "manual.md").write_text(md)

    def run_compare(self, d):
        path = self.tmp / "compare.json"
        path.write_text(json.dumps(d, ensure_ascii=False))
        return subprocess.run(["node", str(COMPARE), str(path)], capture_output=True, text=True)

    def test_writes_columns_and_axes(self):
        r = self.run_compare(definition())
        self.assertEqual(r.returncode, 0, r.stderr)
        html = (self.tmp / "compare.html").read_text()
        self.assertIn("決めたいこと: どの画面から始めるか", html)
        self.assertIn("<td>3 クリック</td>", html)
        self.assertIn("推す案", html)
        self.assertIn('src="a/step-02.png"', html)
        self.assertIn("確認のモーダルが出る", html)
        self.assertIn('src="b/step-01.png"', html)
        self.assertIn("2 手順", html)
        self.assertNotIn("<video", html)

    def test_embeds_video_when_present(self):
        (self.tmp / "a" / "manual.webm").write_bytes(b"")
        (self.tmp / "a" / "poster.jpg").write_bytes(b"")
        r = self.run_compare(definition())
        self.assertEqual(r.returncode, 0, r.stderr)
        html = (self.tmp / "compare.html").read_text()
        self.assertIn('<video src="a/manual.webm" poster="a/poster.jpg"', html)

    def test_missing_manual_is_error(self):
        (self.tmp / "b" / "manual.md").unlink()
        r = self.run_compare(definition())
        self.assertEqual(r.returncode, 1)
        self.assertIn("manual.md が無い", r.stderr)

    def test_rejects_one_variant_and_unknown_axis(self):
        r = self.run_compare(definition(variants=definition()["variants"][:1]))
        self.assertEqual(r.returncode, 2)
        self.assertIn("2〜3 案", r.stderr)
        bad = definition()
        bad["variants"][1]["axes"] = {"見た目": "よい"}
        r = self.run_compare(bad)
        self.assertEqual(r.returncode, 2)
        self.assertIn("「見た目」が axes に無い", r.stderr)


if __name__ == "__main__":
    unittest.main()
