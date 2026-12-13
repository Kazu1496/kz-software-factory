"""レビュアーを Gemini で動かす（factory/bin/gemini-review・factory/lib/gemini_review.py）のテスト。Gemini API は偽物のサーバ。

実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from factory.tests.test_factory import JOB_ID, WORKSPACE, FactoryCase, sh

sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import costs as C  # noqa: E402

GEMINI = WORKSPACE / "factory" / "bin" / "gemini-review"
ON_LIMIT = json.loads((WORKSPACE / "factory" / "tests/fixtures/routing.json").read_text())["gemini"]["on_limit"]
PASS = "VERDICT: PASS\n\n## Summary\n- 見た\n\n## Findings\nなし\n\n## Notes\nなし\n"


class FakeGemini(BaseHTTPRequestHandler):
    reply = PASS
    status = 200
    error_status = "RESOURCE_EXHAUSTED"
    requests = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeGemini.requests.append({"path": self.path, "key": self.headers.get("x-goog-api-key"), "body": body})
        if FakeGemini.status != 200:
            err = json.dumps({"error": {"code": FakeGemini.status, "status": FakeGemini.error_status,
                                        "details": [{"retryDelay": "120s"}]}}).encode()
            self.send_response(FakeGemini.status)
            self.send_header("Content-Length", str(len(err)))
            self.end_headers()
            self.wfile.write(err)
            return
        out = json.dumps({"candidates": [{"content": {"parts": [{"text": FakeGemini.reply}]}}],
                          "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 200,
                                            "thoughtsTokenCount": 50, "cachedContentTokenCount": 100}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


class GeminiReviewTest(FactoryCase):
    def setUp(self):
        super().setUp()
        self.server = HTTPServer(("127.0.0.1", 0), FakeGemini)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        FakeGemini.requests = []
        FakeGemini.reply = PASS
        FakeGemini.status = 200
        FakeGemini.error_status = "RESOURCE_EXHAUSTED"
        self.state_file = self.root / "gemini-limited.json"
        self.env = {**self.env, "GEMINI_API_KEY": "test-key", "FACTORY_GEMINI_STATE": str(self.state_file),
                    "FACTORY_GEMINI_ENDPOINT": f"http://127.0.0.1:{self.server.server_port}/v1beta"}
        self.env.pop("GOOGLE_API_KEY", None)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def review(self, kind="comments", model="gemini:gemini-test"):
        return sh("python3", str(GEMINI), JOB_ID, kind, model, env=self.env, check=False)

    def review_dir(self):
        return self.work / "job" / "review" / f"round-{self.state()['review_round']}"

    def test_writes_review_and_usage(self):
        self.to_reviewing()
        r = self.review()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "VERDICT: PASS")
        self.assertEqual((self.review_dir() / "review-comments.md").read_text(), PASS)
        req = FakeGemini.requests[0]
        self.assertEqual(req["path"], "/v1beta/models/gemini-test:generateContent")
        self.assertEqual(req["key"], "test-key")
        text = req["body"]["contents"][0]["parts"][0]["text"]
        self.assertIn("ツールは使えない", text)
        self.assertIn("def add(a, b):", text)  # 差分と変わったファイルの全文
        self.assertIn("rules/comments.md", text)
        self.assertIn("build.md: calc", text)
        [usage_file] = self.review_dir().glob("gemini-comments-*.usage.json")
        usage = json.loads(usage_file.read_text())
        self.assertEqual(usage["usage"], {"input_tokens": 900, "output_tokens": 250, "cache_read_input_tokens": 100})

    def test_next_moves_on_with_gemini_review(self):
        self.to_reviewing()
        for kind in self.state()["reviewers"]:
            if kind != "comments":
                self.review_dir().mkdir(parents=True, exist_ok=True)
                (self.review_dir() / f"review-{kind}.md").write_text(PASS)
        self.assertEqual(self.review().returncode, 0)
        out = self.job("next", JOB_ID).stdout
        self.assertNotIn("review comments", out)
        self.assertIn("advance", out)

    def test_falls_back_when_findings_point_outside_diff(self):
        self.to_reviewing()
        FakeGemini.reply = "VERDICT: CHANGES\n\n## Summary\n- x\n\n## Findings\n1. apps/bar/nowhere.py:3 消す\n"
        r = self.review()
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "fallback sonnet")
        self.assertIn("差分のファイル", r.stderr)
        self.assertFalse((self.review_dir() / "review-comments.md").exists())
        self.assertTrue((self.review_dir() / "gemini-comments.rejected.md").exists())

    def test_accepts_findings_in_diff(self):
        self.to_reviewing()
        FakeGemini.reply = "```markdown\nVERDICT: CHANGES\n\n## Summary\n- x\n\n## Findings\n1. apps/foo/calc.py:1 消す — 逐語訳\n```"
        r = self.review()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.review_dir() / "review-comments.md").read_text().startswith("VERDICT: CHANGES\n"))

    def test_falls_back_on_bad_verdict_line(self):
        self.to_reviewing()
        FakeGemini.reply = "レビューしました。\nVERDICT: PASS\n## Findings\nなし\n"
        self.assertEqual(self.review().returncode, 3)

    def test_falls_back_without_key_or_for_tool_kinds(self):
        self.to_reviewing()
        env = {k: v for k, v in self.env.items() if k != "GEMINI_API_KEY"}
        r = sh("python3", str(GEMINI), JOB_ID, "comments", "gemini:gemini-test", env=env, check=False)
        self.assertEqual(r.returncode, 3)
        self.assertIn("GEMINI_API_KEY", r.stderr)
        r = self.review(kind="security")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), "fallback opus")  # エージェント定義の model
        self.assertEqual(FakeGemini.requests, [])

    def test_costs_count_gemini_usage(self):
        self.to_reviewing()
        self.assertEqual(self.review().returncode, 0)
        prices = {"gemini-test": {"input": 1.0, "output": 10.0, "cache_write_5m": 0, "cache_write_1h": 0, "cache_read": 0.1}}
        with mock.patch.dict(os.environ, {"FACTORY_TRANSCRIPTS": str(self.root / "no-transcripts")}):
            msgs = C.messages(self.work / "job", prices)
        gem = [m for m in msgs if m["model"] == "gemini-test"]
        self.assertEqual(len(gem), 1)
        self.assertEqual(gem[0]["agent"], "factory-review-comments")
        self.assertAlmostEqual(gem[0]["usd"], (900 * 1.0 + 250 * 10.0 + 100 * 0.1) / 1_000_000)

    def test_limit_switches_to_opus_and_skips_gemini_until_it_clears(self):
        self.to_reviewing()
        FakeGemini.status = 429
        r = self.review()
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip().splitlines()[-1], f"fallback {ON_LIMIT['comments']}")  # config の gemini.on_limit
        self.assertIn("制限", r.stderr)
        state = json.loads(self.state_file.read_text())
        self.assertAlmostEqual(state["until"] - time.time(), 120, delta=10)  # 返事の retryDelay
        self.assertFalse((self.review_dir() / "review-comments.md").exists())
        # 制限中は呼ばずに opus へ
        FakeGemini.status = 200
        r = self.review()
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), f"fallback {ON_LIMIT['comments']}")
        self.assertEqual(len(FakeGemini.requests), 1)
        # 解けたらまた Gemini で書く
        self.state_file.write_text(json.dumps({"until": time.time() - 1}))
        self.assertEqual(self.review().returncode, 0)
        self.assertEqual(len(FakeGemini.requests), 2)

    def test_quota_on_403_is_a_limit_but_other_errors_are_not(self):
        self.to_reviewing()
        FakeGemini.status = 403  # 本文に RESOURCE_EXHAUSTED
        self.assertEqual(self.review().stdout.strip().splitlines()[-1], f"fallback {ON_LIMIT['comments']}")
        self.assertTrue(self.state_file.exists())  # 制限として記録した
        self.state_file.unlink()
        FakeGemini.status = 500
        r = self.review()
        self.assertEqual(r.stdout.strip().splitlines()[-1], "fallback sonnet")
        self.assertFalse(self.state_file.exists())

    def test_403_without_resource_exhausted_is_not_a_limit(self):
        self.to_reviewing()
        FakeGemini.status = 403
        FakeGemini.error_status = "PERMISSION_DENIED"  # 鍵の権限・課金の無効（本文に quota を含むことがある）
        r = self.review()
        self.assertEqual(r.stdout.strip().splitlines()[-1], "fallback sonnet")
        self.assertFalse(self.state_file.exists())

    def test_rejects_shortened_or_repo_prefixed_paths(self):
        self.to_reviewing()
        for path in ("calc.py", "backend/apps/foo/calc.py"):
            FakeGemini.reply = f"VERDICT: CHANGES\n\n## Summary\n- x\n\n## Findings\n1. {path}:1 消す\n"
            r = self.review()
            self.assertEqual(r.returncode, 3, path)
            self.assertIn("リポのルートからのパス", r.stderr)

    def test_falls_back_when_git_fails(self):
        self.to_reviewing()
        job = self.state()
        job["tasks"]["calc"]["base"] = "no-such-ref"
        (self.work / "job" / "job.json").write_text(json.dumps(job))
        self.restamp()
        r = self.review()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "fallback sonnet")
        self.assertNotIn("Traceback", r.stderr)

    def test_falls_back_when_brief_refuses(self):
        self.to_reviewing()
        job = self.state()
        job["reviewers"].pop("comments")
        (self.work / "job" / "job.json").write_text(json.dumps(job))
        self.restamp()
        r = self.review()
        self.assertEqual(r.returncode, 3)
        self.assertIn("job brief", r.stderr)

    def test_rerun_keeps_every_usage(self):
        self.to_reviewing()
        FakeGemini.reply = "書式が違う\n"
        self.assertEqual(self.review().returncode, 3)
        FakeGemini.reply = PASS
        self.assertEqual(self.review().returncode, 0)
        self.assertEqual(len(list(self.review_dir().glob("gemini-comments-*.usage.json"))), 2)


class OnLimitModelTest(unittest.TestCase):
    def setUp(self):
        loader = importlib.machinery.SourceFileLoader("gemini_review_bin", str(GEMINI))
        self.bin = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(self.bin)

    def test_per_reviewer_with_opus_default(self):
        cfg = {"on_limit": {"comments": "sonnet"}}
        self.assertEqual(self.bin.on_limit_model(cfg, "comments"), "sonnet")
        self.assertEqual(self.bin.on_limit_model(cfg, "code"), "opus")
        self.assertEqual(self.bin.on_limit_model({}, "comments"), "opus")

    def test_config_names_every_gemini_kind(self):
        cfg = json.loads((WORKSPACE / "factory" / "tests/fixtures/routing.json").read_text())["gemini"]
        self.assertEqual(set(cfg["on_limit"]), set(self.bin.G.KINDS))
