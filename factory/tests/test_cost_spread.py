"""コストの件数・中央値・幅（factory/lib/costs.py の spread・groups）と、insights costs の「条件ごと」の表のテスト。

数字を読み違えないための添え書き（件数・幅・外した job・少なすぎる注意）が出ることを確かめる。
実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import costs as C  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("insights_cli", str(WORKSPACE / "factory" / "bin" / "insights"))
_spec = importlib.util.spec_from_loader("insights_cli", _loader)
INS = importlib.util.module_from_spec(_spec)
_loader.exec_module(INS)


def job(usd, kind="bugfix", risk="low", stage="done", practice=False, tasks=1, unknown=False):
    total = {"usd": usd}
    if unknown:
        total["unknown_models"] = ["claude-new"]
    return {"kind": kind, "risk": risk, "stage": stage, "practice": practice, "tasks": tasks, "total": total}


class PriceTest(unittest.TestCase):
    PRICES = json.loads((WORKSPACE / "factory" / "config.json").read_text())["prices_usd_per_mtok"]

    def test_current_models_are_priced(self):
        # 100 万トークンずつ: (入力, 出力, 5 分の書き込み, 1 時間の書き込み, 読み込み)
        cases = {"claude-opus-5-6": (4, 20, 5, 8, 0.2), "claude-opus-5-5": (4, 20, 5, 8, 0.2),
                 "claude-sonnet-5-6": (2, 10, 2.5, 4, 0.1), "claude-sonnet-5-5": (2, 10, 2.5, 4, 0.1),
                 "claude-fable-5-2": (8, 40, 10, 16, 0.2)}
        for model, want in cases.items():
            with self.subTest(model):
                p = C.price_of(model, self.PRICES)
                self.assertEqual((p["input"], p["output"], p["cache_write_5m"], p["cache_write_1h"], p["cache_read"]), want)

    def test_synthetic_messages_are_not_an_unpriced_model(self):
        with tempfile.TemporaryDirectory() as d:
            jd, sub = Path(d) / "job", Path(d) / "tr" / "s" / "subagents"
            sub.mkdir(parents=True)
            lines = [{"type": "user", "message": {"content": f"Job folder: {jd}/."}}]
            lines += [{"type": "assistant", "timestamp": "2026-12-01T00:00:00.000Z",
                       "message": {"id": mid, "model": model, "usage": {"output_tokens": out}}}
                      for mid, model, out in (("a", "claude-opus-5-6", 10), ("b", "<synthetic>", 0))]
            (sub / "a.jsonl").write_text("\n".join(json.dumps(x) for x in lines))
            with mock.patch.dict(os.environ, {"FACTORY_TRANSCRIPTS": str(Path(d) / "tr")}):
                msgs = C.messages(jd, self.PRICES)
        self.assertEqual([m["model"] for m in msgs], ["claude-opus-5-6"])


class SpreadTest(unittest.TestCase):
    def test_odd_and_even_counts(self):
        self.assertEqual(C.spread([3.0, 1.0, 2.0]), {"n": 3, "median": 2.0, "min": 1.0, "max": 3.0})
        self.assertEqual(C.spread([4.0, 1.0, 2.0, 3.0])["median"], 2.5)

    def test_empty(self):
        self.assertEqual(C.spread([]), {"n": 0, "median": None, "min": None, "max": None})


class GroupsTest(unittest.TestCase):
    def test_groups_by_kind_and_risk_with_done_jobs_only(self):
        sp = C.groups([
            job(4.4), job(5.9), job(10.8, tasks=2),
            job(30.0, kind="feature", risk="medium"),
            job(1.0, stage="building"),  # 途中: まだ全部を数えていない
            job(9.5, stage="abandoned"),  # 取り下げ: 終わりまで行っていない
            job(2.0, practice=True),
        ])
        self.assertEqual(sp["skipped"], {"running": 1, "abandoned": 1, "practice": 1})
        low, medium = sp["groups"]
        self.assertEqual((low["kind"], low["risk"], low["n"], low["median"], low["min"], low["max"]),
                         ("bugfix", "low", 3, 5.9, 4.4, 10.8))
        self.assertEqual(low["tasks"], [1, 2])
        self.assertFalse(low["few"])
        self.assertEqual((medium["kind"], medium["risk"], medium["n"]), ("feature", "medium", 1))
        self.assertTrue(medium["few"])

    def test_counts_jobs_with_unpriced_models(self):
        sp = C.groups([job(1.0, unknown=True), job(2.0)])
        self.assertEqual(sp["groups"][0]["unknown_prices"], 1)


class PrintSpreadTest(unittest.TestCase):
    def out(self, sp):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            INS.print_spread(sp)
        return buf.getvalue()

    def test_warns_when_few_jobs_and_unpriced(self):
        text = self.out(C.groups([job(4.4, unknown=True), job(5.9), job(1.0, stage="reviewing"), job(9.5, stage="abandoned")]))
        self.assertIn("途中 1 件・取り下げ 1 件・練習 0 件は外した", text)
        self.assertIn("$4.40〜$5.90", text)
        self.assertIn("3 件未満: 差を言わない", text)
        self.assertIn("価格表に無いモデル 1 件", text)

    def test_no_warning_when_enough_jobs(self):
        text = self.out(C.groups([job(4.4), job(5.9), job(10.8)]))
        self.assertIn("$5.90", text)
        self.assertNotIn("差を言わない", text)

    def test_no_done_jobs(self):
        self.assertIn("比べられない", self.out(C.groups([job(1.0, stage="building")])))


if __name__ == "__main__":
    unittest.main()
