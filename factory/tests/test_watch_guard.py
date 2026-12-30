"""job watch の知らせ直し（REMIND）と、張った見張りが死んだまま止まらせない Stop hook（watch-guard）のテスト（#249）。

起きた形: `--until-event` の見張りを張り直し忘れ、ダッシュボードの投稿が届かないまま job が止まった。
知らせを受けたセッションが取りこぼすと、既読になっていて二度と届かなかった。
"""

import json
import subprocess
import sys
import time

from factory.tests.test_factory import JOB_ID, WORKSPACE
from factory.tests.test_questions import QuestionCase

HOOK = WORKSPACE / "scripts" / "harness" / "watch-guard.py"


class RemindTest(QuestionCase):
    def reply(self):
        self.start()
        self.ask_via_hook()
        self.job("watch", "--once")  # 問いの起票の知らせは済ませておく
        self.assertEqual(self.job("reply", JOB_ID, "Q-1", input="0 に丸める").returncode, 0)

    def test_unhandled_reply_is_reminded_up_to_the_limit(self):
        self.env["FACTORY_REMIND_INTERVAL"] = "0"
        self.reply()
        self.assertIn("Q-1 REPLY", self.job("watch", "--once").stdout)
        for _ in range(3):
            out = self.job("watch", "--once").stdout
            self.assertIn(f"{JOB_ID} REMIND（", out)
            self.assertIn("Q-1 REPLY（plan を直して job answer）: 0 に丸める", out)
        self.assertEqual(self.job("watch", "--once").stdout, "")  # 上限のあとは黙る

    def test_not_reminded_before_the_interval(self):
        self.reply()
        self.job("watch", "--once")
        self.assertEqual(self.job("watch", "--once").stdout, "")

    def test_handled_reply_is_forgotten(self):
        self.env["FACTORY_REMIND_INTERVAL"] = "0"
        self.reply()
        self.job("watch", "--once")
        self.assertTrue((self.qdir() / ".pending.json").exists())
        self.assertEqual(self.job("answer", JOB_ID, "Q-1", "--matches", input="仮決定どおり").returncode, 0)
        self.assertEqual(self.job("watch", "--once").stdout, "")
        self.assertFalse((self.qdir() / ".pending.json").exists())

    def test_until_event_exits_on_remind(self):
        self.env["FACTORY_REMIND_INTERVAL"] = "0"
        self.reply()
        self.job("watch", "--once")
        self.assertIn("REMIND", self.job("watch", JOB_ID, "--until-event").stdout)


class WatchGuardTest(QuestionCase):
    def setUp(self):
        super().setUp()
        self.env["CLAUDE_CODE_SESSION_ID"] = "sess-1"
        self.env["CLAUDE_PROJECT_DIR"] = str(WORKSPACE)

    def watcher(self):
        return json.loads((self.qdir() / ".watcher.json").read_text())

    def stop_hook(self, session_id="sess-1", **extra):
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"session_id": session_id, **extra}),
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def arm_and_exit(self):
        """見張りを張り、知らせを出して抜けさせる（抜けたあとは pid が死んでいる）。"""
        self.start()
        self.ask_via_hook()
        self.assertIn("Q-1", self.job("watch", JOB_ID, "--until-event").stdout)

    def test_until_event_registers_the_session(self):
        self.arm_and_exit()
        self.assertEqual(self.watcher()["session_id"], "sess-1")

    def test_once_does_not_register(self):
        self.start()
        self.job("watch", JOB_ID, "--once")
        self.assertFalse((self.qdir() / ".watcher.json").exists())

    def test_continuous_watch_registers_too(self):
        self.start()
        p = subprocess.Popen(["python3", str(WORKSPACE / "factory" / "bin" / "job"), "watch", JOB_ID], env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                if (self.qdir() / ".watcher.json").exists():
                    break
                time.sleep(0.1)
            self.assertEqual(self.watcher()["pid"], p.pid)
            self.assertIsNone(self.stop_hook())  # 生きている常駐の見張りでは止めない
        finally:
            p.kill()
            p.wait()

    def test_dead_watch_blocks_stop(self):
        self.arm_and_exit()
        out = self.stop_hook()
        self.assertEqual(out["decision"], "block")
        self.assertIn(f"factory/bin/job watch {JOB_ID} --until-event", out["reason"])

    def test_other_session_and_second_stop_pass(self):
        self.arm_and_exit()
        self.assertIsNone(self.stop_hook("sess-2"))
        self.assertIsNone(self.stop_hook(stop_hook_active=True))

    def test_live_watch_passes(self):
        self.arm_and_exit()
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "job watch"])
        try:
            w = self.watcher()
            (self.qdir() / ".watcher.json").write_text(json.dumps({**w, "pid": p.pid}))
            self.assertIsNone(self.stop_hook())
        finally:
            p.kill()
            p.wait()

    def test_finished_job_passes(self):
        self.arm_and_exit()
        jf = self.work / "job" / "job.json"
        jf.write_text(json.dumps({**json.loads(jf.read_text()), "stage": "done"}))
        self.assertIsNone(self.stop_hook())
