"""job の画面の中身（factory/lib/flow.py・agent_log.py）と、gate がチェックの出力を流しながら書くことのテスト。

履歴の文言は factory/bin/job の log() が書く形、トランスクリプトは Claude Code のサブエージェントの形にそろえる。
実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import agent_log as A  # noqa: E402
import flow as F  # noqa: E402

BASE = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc).timestamp()


def iso(minute):
    return datetime.fromtimestamp(BASE + minute * 60, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_job(slug, start, history, stage, tasks=("api",), deps=None, task_stage="done", **over):
    return {"id": f"TASK-9001/{slug}", "stage": stage, "product": "sample-product", "risk": "low", "kind": "feature",
            "created": iso(start), "spec_version": 1, "review_round": 1, "reviewers": ["review-code"], "questions": {}, "answers": {},
            "agents_started": {},
            "tasks": {t: {"repo": "backend", "deps": (deps or {}).get(t, []), "ac": ["AC-1"], "stage": task_stage, "round": 1} for t in tasks},
            "history": [{"at": iso(start + m), "event": e} for m, e in history], **over}


DONE = [(0, "create: タスク api / リスク low"), (0, "task api: queued → build（round 1）"), (8, "task api: build → gate"),
        (10, "task api: gate → done"), (10, "building → integrating（統合 round 1（factory/x））"), (12, "integrating → reviewing"),
        (16, "reviewing → approving"), (17, "approving → human-review（PR: api https://github.com/o/r/pull/1）"), (30, "human-review → done")]


class FlowCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.transcripts = self.root / "transcripts"
        patch = mock.patch.dict(os.environ, {"FACTORY_ROOT": str(self.root), "FACTORY_TRANSCRIPTS": str(self.transcripts)})
        patch.start()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(patch.stop)
        self.dirs = []

    def put(self, job):
        jd = self.root / "jobs" / job["id"].split("/")[1] / "job"
        (jd / "spec-v1").mkdir(parents=True)
        (jd / "spec-v1" / "plan-be.md").write_text("# plan-be: 見本\n" + "本文\n" * 20)
        (jd / "job.json").write_text(json.dumps(job))
        self.dirs.append(jd)
        return jd

    def history(self, n=6):
        """計画値のもとになる、終わった job を n 件（どれも同じ時間割）。"""
        for i in range(n):
            self.put(make_job(f"old{i}", -1000 + i * 60, DONE, "done", ended=iso(-970 + i * 60)))

    def build(self, job, jd, minute, **kw):
        return F.build(job, jd, self.dirs, BASE + minute * 60, **kw)

    def agent(self, name, jd, agent, rows, task=None):
        d = self.transcripts / "session" / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        prompt = f"Job folder: {jd}\n" + (f"Task: {task}.\n" if task else "")
        out = [{"type": "user", "timestamp": iso(rows[0][0]), "message": {"content": prompt}}]
        for i, (minute, kind, value) in enumerate(rows):
            if kind == "out":
                out.append({"type": "user", "timestamp": iso(minute), "message": {"content": [{"type": "tool_result", "tool_use_id": f"t{i - 1}", "content": value}]}})
            elif kind == "say":
                out.append({"type": "assistant", "timestamp": iso(minute), "message": {"id": f"m{i}", "content": [{"type": "text", "text": value}]}})
            else:
                key = "command" if kind == "Bash" else "file_path"
                out.append({"type": "assistant", "timestamp": iso(minute),
                            "message": {"id": f"m{i}", "content": [{"type": "tool_use", "id": f"t{i}", "name": kind, "input": {key: value}}]}})
        (d / f"{name}.jsonl").write_text("\n".join(json.dumps(x) for x in out) + "\n")
        (d / f"{name}.meta.json").write_text(json.dumps({"agentType": agent}))
        return d / f"{name}.jsonl"


class RoundsTest(FlowCase):
    def test_rework_adds_a_round_with_its_cause_and_stage_total_covers_all_rounds(self):
        job = make_job("again", 0, [
            (0, "task api: queued → build（round 1）"), (9, "task api: build → gate"), (10, "task api: gate → done"),
            (10, "building → integrating（統合 round 1（factory/x））"), (11, "integrating → reviewing"),
            (15, "reviewing → building（rework: api）"), (15, "task api: rework → build（round 2）"), (17, "task api: build → gate"),
            (18, "task api: gate → done"), (18, "building → integrating（統合 round 2（factory/x））"), (19, "integrating → reviewing"),
            (22, "reviewing → approving"), (23, "approving → human-review（PR: api x）")], "human-review")
        flow = self.build(job, self.put(job), 60)
        rounds = flow["items"]["building"]["rounds"]
        self.assertEqual([r["sec"] for r in rounds], [600, 180])
        self.assertEqual(flow["items"]["building"]["sec"], 780)
        self.assertEqual(rounds[0]["cause"], "")
        self.assertTrue(rounds[1]["cause"])
        self.assertIsNone(rounds[1]["plan"])  # 作り直しは計画に無い

    def test_waiting_for_an_answer_stays_in_the_round_and_pauses_the_forecast(self):
        self.history()
        job = make_job("wait", 0, [(0, "task api: queued → build（round 1）"), (4, "task api: build → blocked（job を needs-human へ）")],
                       "needs-human", task_stage="blocked", needs_human={"reason": "x", "at": iso(4)})
        flow = self.build(job, self.put(job), 9)
        self.assertEqual(len(flow["items"]["building"]["rounds"]), 1)
        self.assertEqual(flow["items"]["building"]["state"], "blocked")
        self.assertTrue(flow["forecast"]["paused"])
        self.assertIsNone(flow["forecast"]["left"])

    def test_waiting_on_a_blocked_task_is_not_counted_as_work(self):
        job = make_job("held", 0, [(0, "create"), (0, "task api: queued → build（round 1）"), (5, "task api: build → blocked（job を needs-human へ）")],
                       "needs-human", task_stage="blocked", needs_human={"at": iso(5), "from": "task api", "reason": "答えが要る"})
        out = self.build(job, self.put(job), 605)
        self.assertEqual((out["forecast"]["sec"], out["forecast"]["waited"]), (300, 36000))
        self.assertEqual(out["items"]["building"]["state"], "blocked")

    def test_percent_leaves_out_the_time_spent_waiting(self):
        self.history()
        job = make_job("resumed", 0, [(0, "create"), (0, "task api: queued → build（round 1）"), (1, "task api: build → blocked（job を needs-human へ）"),
                                      (61, "needs-human → building（答えで続ける）"), (61, "task api: blocked → build（round 2）")], "building", task_stage="build")
        item = self.build(job, self.put(job), 62)["items"]["task:api"]
        self.assertLess(item["percent"], 40)

    def test_only_task_is_running_once(self):
        job = make_job("one", 0, [(0, "create"), (0, "task api: queued → build（round 1）")], "building", task_stage="build")
        self.assertEqual(self.build(job, self.put(job), 1)["running"], ["building"])

    def test_abandoned_job_has_nothing_running(self):
        job = make_job("dropped", 0, [(0, "create"), (0, "task api: queued → build（round 1）"), (0, "task ui: queued → build（round 1）"),
                                      (5, "building → abandoned（やめる）")], "abandoned", tasks=("api", "ui"), task_stage="build", ended=iso(5))
        out = self.build(job, self.put(job), 60)
        self.assertEqual(out["running"], [])
        self.assertEqual({out["items"][i]["state"] for i in ("task:api", "task:ui", "building")}, {"stopped"})
        self.assertFalse(any(log["live"] for i in out["items"].values() for r in i["rounds"] for log in r["logs"]))

    def test_dependent_tasks_are_in_order_and_independent_ones_are_parallel(self):
        job = make_job("tree", 0, [(0, "task a: queued → build（round 1）")], "building", tasks=("a", "b", "c"), deps={"b": ["a"]}, task_stage="queued")
        job["tasks"]["c"]["repo"] = "web-console"
        tree = json.dumps(self.build(job, self.put(job), 1)["items"]["building"]["tree"], ensure_ascii=False)
        self.assertIn('"par"', tree)
        self.assertLess(tree.index("task:a"), tree.index("できたら"))
        self.assertLess(tree.index("できたら"), tree.index("task:b"))

    def test_light_job_skips_integration_and_approval(self):
        job = make_job("light", 0, [(0, "task api: queued → build（round 1）")], "building", light=True)
        self.assertEqual(self.build(job, self.put(job), 1, screen=False, light=True)["stages"], ["building", "reviewing"])


class PlanTest(FlowCase):
    def running(self):
        job = make_job("now", 0, [(0, "task api: queued → build（round 1）")], "building", task_stage="build")
        return job, self.put(job)

    def test_plan_comes_from_finished_jobs_and_shows_what_is_left(self):
        self.history()
        job, jd = self.running()
        flow = self.build(job, jd, 4, screen=False)
        self.assertEqual(flow["items"]["building"]["plan"], 600)
        self.assertEqual(flow["forecast"]["plan"], 600 + 120 + 240 + 60)
        self.assertEqual(flow["forecast"]["left"], 1020 - 240)
        self.assertEqual(flow["items"]["building"]["percent"], 40)

    def test_plan_is_kept_even_when_later_records_differ(self):
        self.history()
        job, jd = self.running()
        self.build(job, jd, 1, screen=False)
        for d in self.dirs[:-1]:
            (d / "job.json").unlink()
        self.assertEqual(self.build(job, jd, 5, screen=False)["forecast"]["plan"], 1020)

    def test_records_after_the_job_started_are_not_used(self):
        for i in range(6):
            self.put(make_job(f"later{i}", 100, DONE, "done", ended=iso(130)))
        job, jd = self.running()
        self.assertFalse(self.build(job, jd, 200, screen=False)["forecast"]["plan"])

    def test_no_plan_when_there_are_too_few_records(self):
        self.history(2)
        job, jd = self.running()
        flow = self.build(job, jd, 4, screen=False)
        self.assertFalse(flow["forecast"]["plan"])
        self.assertIsNone(flow["forecast"]["left"])


class LogTest(FlowCase):
    def flow_with_log(self):
        job = make_job("log", 0, [(0, "task api: queued → build（round 1）")], "building", task_stage="build")
        jd = self.put(job)
        path = self.agent("a1", jd, "factory-builder", [
            (0, "say", "読む"), (1, "Edit", "/w/apps/a.py"), (2, "Bash", "curl -H 'Authorization: Bearer abc123' https://x.example/a?key=zzz"),
            (2, "out", "ok\npassword=hunter2"), (3, "Bash", "git commit -m x")], task="api")
        return job, jd, path

    def test_checkpoints_and_latest_command_come_from_the_transcript(self):
        job, jd, _ = self.flow_with_log()
        flow = self.build(job, jd, 4)
        rows = {r["n"]: r["sec"] for r in flow["items"]["task:api"]["rounds"][0]["rows"]}
        self.assertEqual((rows["書き始めた"], rows["最初のコミット"]), (60, 180))
        self.assertEqual(F.latest_command(flow)["text"], "git commit -m x")

    def test_log_hides_secrets_and_the_prompt(self):
        job, jd, _ = self.flow_with_log()
        flow = self.build(job, jd, 4)
        r = flow["items"]["task:api"]["rounds"][0]
        log = F.log_lines(flow, jd, "task:api", 1, r["logs"][0]["key"])
        text = json.dumps(log["lines"], ensure_ascii=False)
        self.assertTrue(log["live"])
        self.assertEqual([x["kind"] for x in log["lines"]], ["say", "file", "cmd", "out", "cmd"])
        for hidden in ("abc123", "zzz", "hunter2", "Job folder"):
            self.assertNotIn(hidden, text)

    def test_credentials_without_a_name_are_masked(self):
        for text, secret in (("psql postgres://app:s3cretpw@localhost/db", "s3cretpw"), ("redis://:s3cretpw@127.0.0.1:6379/0", "s3cretpw"),
                             ("gh auth " + "ghp_" + "a1" * 18, "a1a1a1"), ("curl -u " + "xoxb-" + "12" * 12, "121212")):
            self.assertNotIn(secret, A.masked(text))
        self.assertEqual(A.masked("open http://localhost:18900/a@b"), "open http://localhost:18900/a@b")

    def test_times_survive_but_log_is_marked_gone_after_the_transcript_is_removed(self):
        job, jd, path = self.flow_with_log()
        self.build(job, jd, 4)
        path.unlink()
        A._digests = None  # サーバを立て直した状態
        flow = self.build(job, jd, 4)
        r = flow["items"]["task:api"]["rounds"][0]
        self.assertEqual(r["rows"][1]["sec"], 180)
        self.assertTrue(F.log_lines(flow, jd, "task:api", 1, r["logs"][0]["key"])["gone"])

    def test_log_locations_are_not_sent_to_the_screen(self):
        job, jd, _ = self.flow_with_log()
        self.assertNotIn("_paths", json.dumps(F.public(self.build(job, jd, 4))))


class GateLogTest(unittest.TestCase):
    def test_output_is_readable_while_checks_are_running(self):
        loader = importlib.machinery.SourceFileLoader("factory_gate", str(WORKSPACE / "factory" / "bin" / "gate"))
        gate = importlib.util.module_from_spec(importlib.util.spec_from_loader("factory_gate", loader))
        loader.exec_module(gate)
        with tempfile.TemporaryDirectory() as tmp:
            log, go = Path(tmp) / "checks.log", Path(tmp) / "go"
            log.write_text("===== 前のリポ\n")
            got = []
            cmd = ["sh", "-c", f"echo first; while [ ! -f {go} ]; do sleep 0.05; done; echo second >&2; exit 3"]
            t = threading.Thread(target=lambda: got.append(gate.run_checks(cmd, tmp, dict(os.environ), log)))
            t.start()
            limit = time.monotonic() + 10
            while "first" not in log.read_text() and time.monotonic() < limit:
                time.sleep(0.05)
            during = log.read_text()
            go.touch()
            t.join(10)
            self.assertIn("first", during)
            self.assertNotIn("second", during)
            self.assertEqual(got, [(3, "first\nsecond\n")])
            self.assertTrue(log.read_text().startswith("===== 前のリポ\n"))


if __name__ == "__main__":
    unittest.main()
