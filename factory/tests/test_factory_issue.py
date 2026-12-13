"""factory-issue.py の upsert のテスト。一覧に出ない直後の Issue があっても、重ねて作らず再発のコメントにする。

実行: python3 -m unittest factory.tests.test_factory_issue（ワークスペースのルートで）
"""

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[2] / "scripts" / "harness" / "factory-issue.py"
spec = importlib.util.spec_from_file_location("factory_issue", SRC)
fi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fi)

FP = "incident:issue-list-lag-dup"


class FakeGh:
    """gh のモック。作った Issue は view では読めるが、list には出ない（一覧の反映の遅れ）。"""

    def __init__(self):
        self.calls = []
        self.issue = None

    def run(self, args, **kw):
        self.calls.append(list(args))
        out = ""
        if args[:2] == ["issue", "list"]:
            out = "[]"
        elif args[:2] == ["issue", "create"]:
            self.issue = {"number": 7, "title": "t", "state": "OPEN", "url": "https://github.com/o/r/issues/7",
                          "body": kw["input"], "labels": [{"name": "factory"}], "comments": []}
            out = self.issue["url"]
        elif args[:2] == ["issue", "view"]:
            out = json.dumps(self.issue)
        elif args[:2] == ["label", "list"]:
            out = json.dumps([{"name": n} for n in fi.LABELS])
        return mock.Mock(stdout=out, stderr="", returncode=0)


class UpsertLagTest(unittest.TestCase):
    def patched(self, gh, cache):
        return (mock.patch.dict(os.environ, {"FACTORY_ISSUE_CACHE": str(cache)}),
                mock.patch.object(fi.subprocess, "run", side_effect=lambda cmd, **kw: gh.run(cmd[1:], **kw)))

    def test_second_upsert_comments_even_if_list_lags(self):
        gh = FakeGh()
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d) / "c.json"
            env, run = self.patched(gh, cache)
            with env, run:
                self.assertIn("作った", fi.upsert(FP, "t", "body", "incident", "sensor", False, False))
                self.assertEqual(json.loads(cache.read_text()), {FP: 7})
                msg = fi.upsert(FP, "t", "again", "incident", "sensor", False, False)
        self.assertIn("再発を足した", msg)
        self.assertEqual(sum(c[:2] == ["issue", "create"] for c in gh.calls), 1)
        self.assertTrue(any(c[:3] == ["issue", "comment", "7"] for c in gh.calls))

    def test_no_cache_no_list_hit_means_none(self):
        gh = FakeGh()
        with tempfile.TemporaryDirectory() as d:
            env, run = self.patched(gh, Path(d) / "c.json")
            with env, run:
                self.assertIsNone(fi.find(FP))


if __name__ == "__main__":
    unittest.main()
