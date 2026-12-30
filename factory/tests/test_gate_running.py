"""gate が流れている間の印（running.json）と、ダッシュボードの「gate 実行中」「途中で止まった」のテスト（#383）。

起きた形: gate が 45 分かかり、バックグラウンドで流している間 round のフォルダが空で、ダッシュボードから動いていると分からなかった。
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from factory.tests.test_factory import CHECKS_NG, GATE, JOB_ID, FactoryCase, WORKSPACE

DASHBOARD = WORKSPACE / "factory" / "bin" / "dashboard"
# 流している間に running.json があるかを、FACTORY_ROOT の下に書き残す
CHECKS_SPY = '#!/bin/sh\nfind "$FACTORY_ROOT" -name running.json > "$FACTORY_ROOT/seen.txt"\necho checks\n'


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


class GateRunningMarkTest(FactoryCase):
    def running_files(self):
        return list((self.work / "job").rglob("running.json"))

    def seen(self):
        return (self.root / "seen.txt").read_text().split()

    def test_present_while_gate_runs_and_gone_after_pass(self):
        self.set_checks(CHECKS_SPY)
        self.start()
        self.build_good()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        seen = self.seen()
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].endswith("tasks/calc/round-1/running.json"))
        self.assertEqual(self.running_files(), [])

    def test_gone_after_fail(self):
        self.set_checks(CHECKS_NG)
        self.start()
        self.build_good()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        self.assertEqual(self.gate().returncode, 1)
        self.assertEqual(self.running_files(), [])

    def test_gone_after_exception(self):
        gate = load(GATE, "factory_gate_mod")
        out = Path(tempfile.mkdtemp())
        with self.assertRaises(RuntimeError):
            with gate.running_mark(out, "task", "calc"):
                self.assertEqual(json.loads((out / "running.json").read_text())["pid"], os.getpid())
                raise RuntimeError("boom")
        self.assertFalse((out / "running.json").exists())

    def test_gone_after_integration(self):
        self.set_checks(CHECKS_SPY)
        self.to_integrating()
        r = self.job("gate-integration")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.seen()[0].endswith("integration/round-1/running.json"))
        self.assertEqual(self.running_files(), [])

    def to_integrating(self):
        self.start()
        self.build_good()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        self.assertEqual(self.gate().returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "done").returncode, 0)
        self.assertEqual(self.job("advance", JOB_ID, "integrating").returncode, 0)


class DashboardGateRunsTest(unittest.TestCase):
    def setUp(self):
        self.dash = load(DASHBOARD, "factory_dashboard_gate")
        self.tmp = tempfile.TemporaryDirectory()
        self.jd = Path(self.tmp.name)
        self.now = datetime.now().astimezone()
        self.job = {"stage": "building", "tasks": {"calc": {"round": 2}}}

    def tearDown(self):
        self.tmp.cleanup()

    def runs(self):
        return self.dash.gate_runs(self.job, self.jd, self.now)

    def mark(self, rel, pid, minutes_ago=0, kind="task", task="calc"):
        p = self.jd / rel / "running.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        started = (self.now - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
        p.write_text(json.dumps({"pid": pid, "started_at": started, "kind": kind, "task": task}))

    def dead_pid(self):
        p = subprocess.Popen(["true"])
        p.wait()
        return p.pid

    def test_no_file_is_empty(self):
        (self.jd / "tasks" / "calc" / "round-2").mkdir(parents=True)
        self.assertEqual(self.runs(), [])

    def test_live_pid_is_running_with_minutes(self):
        self.mark("tasks/calc/round-2", os.getpid(), minutes_ago=23)
        [run] = self.runs()
        self.assertEqual((run["state"], run["minutes"], run["task"]), ("running", 23, "calc"))

    def test_dead_pid_is_stalled(self):
        self.mark("tasks/calc/round-2", self.dead_pid(), minutes_ago=5)
        [run] = self.runs()
        self.assertEqual(run["state"], "stalled")

    def test_integration_and_regression_are_found(self):
        self.job.update(integration_round=1, accept_round=1)
        self.mark("integration/round-1", os.getpid(), kind="integration", task=None)
        self.mark("acceptance/round-1", os.getpid(), kind="regression", task=None)
        self.assertEqual({r["kind"] for r in self.runs()}, {"integration", "regression"})

    def test_mark_left_in_old_round_is_ignored(self):
        # SIGKILL 等で finally が走らず残った印。round が進んだら出さない
        self.mark("tasks/calc/round-1", self.dead_pid())
        self.job.update(integration_round=2, accept_round=2)
        self.mark("integration/round-1", self.dead_pid(), kind="integration", task=None)
        self.mark("acceptance/round-1", self.dead_pid(), kind="regression", task=None)
        self.assertEqual(self.runs(), [])

    def test_round_with_result_is_ignored(self):
        self.job.update(integration_round=1, accept_round=1)
        self.mark("tasks/calc/round-2", self.dead_pid())
        (self.jd / "tasks/calc/round-2/checks.md").write_text("GATE: PASS\n")
        self.mark("integration/round-1", self.dead_pid(), kind="integration", task=None)
        (self.jd / "integration/round-1/checks.md").write_text("GATE: FAIL\n")
        self.mark("acceptance/round-1", self.dead_pid(), kind="regression", task=None)
        (self.jd / "acceptance/round-1/regression.md").write_text("REGRESS: PASS\n")
        self.assertEqual(self.runs(), [])

    def test_finished_job_is_empty(self):
        self.mark("tasks/calc/round-2", self.dead_pid())
        for stage in ("done", "abandoned"):
            self.job["stage"] = stage
            self.assertEqual(self.runs(), [], stage)

if __name__ == "__main__":
    unittest.main()
