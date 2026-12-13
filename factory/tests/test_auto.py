"""factory/bin/auto（オーケストレーターの機械的な手順をまとめて進める）のテスト。"""
from factory.tests.test_factory import CHECKS_NG, JOB_ID, WORKSPACE, FactoryCase, sh

AUTO = WORKSPACE / "factory" / "bin" / "auto"


class AutoTest(FactoryCase):
    def auto(self):
        return sh("python3", str(AUTO), JOB_ID, env=self.env, check=False)

    def test_runs_gate_and_advances_until_an_agent_is_needed(self):
        self.start()
        self.build_good()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.auto()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("gate calc: PASS", r.stdout)
        self.assertIn("gate integration: PASS", r.stdout)
        # タスクの done・統合・レビューへの遷移までは機械的に進み、レビュアーの起動（エージェント）で止まる
        self.assertEqual(self.state()["stage"], "reviewing")
        self.assertIn("review code", r.stdout)

    def test_gate_fail_sends_task_back_to_build_and_asks_to_resume(self):
        self.start()
        self.build_good()
        self.set_checks(CHECKS_NG)
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.auto()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("gate calc: FAIL", r.stdout)
        self.assertIn("resume calc", r.stdout)
        self.assertEqual(self.state()["tasks"]["calc"]["stage"], "build")

    def test_leaves_agent_lines_alone(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        r = self.auto()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("# 実行した", r.stdout)
        self.assertIn("start calc", r.stdout)
