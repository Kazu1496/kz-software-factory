"""factory のセッションを Claude の start_session で起動させない hook（factory-model-gate）のテスト。"""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
HOOK = WORKSPACE / "scripts" / "harness" / "factory-model-gate.py"
RUN = "/factory run TASK-1234/option-fee"


class FactoryModelGateTest(unittest.TestCase):
    def reason(self, **tool_input):
        p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_input": tool_input}),
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        if not p.stdout:
            return None
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def test_run_without_model_is_denied(self):
        for initiation in ("user_asked", "own_initiative"):
            with self.subTest(initiation):
                self.assertIn("python3 -m factory.orchestrate", self.reason(prompt=RUN, initiation=initiation))

    def test_run_with_opus_is_denied(self):
        self.assertIn("claude-opus-5-6", self.reason(prompt=RUN, model="claude-opus-5-6"))

    def test_run_inside_a_longer_prompt_is_denied(self):
        self.assertTrue(self.reason(prompt="job ができるまで待ち、`/factory run BOARD-51/settings` を回す"))

    def test_request_about_a_run_has_a_way_out_without_sonnet(self):
        self.assertIn("モデルは変えずに", self.reason(prompt=f"`{RUN}` が gate で止まった原因を調べて直す"))
        self.assertIsNone(self.reason(prompt="TASK-1234/option-fee が gate で止まった原因を調べて直す"))

    def test_run_with_sonnet_requires_orchestrator(self):
        self.assertIn("GPT-6 Sol", self.reason(prompt=RUN, model="claude-sonnet-5-6"))
        self.assertIsNone(self.reason(prompt="python3 -m factory.orchestrate TASK-1234/option-fee"))

    def test_other_sessions_pass(self):
        for prompt in ("/factory-design TASK-1234 で設計し、終わったら " + RUN + " を起動する",
                       "ログの文言を直す", "/factory status"):
            with self.subTest(prompt):
                self.assertIsNone(self.reason(prompt=prompt))

    def test_start_of_a_proposal_passes(self):
        self.assertIsNone(self.reason(proposal_id="task_1"))

    def test_hook_is_registered_for_start_session(self):
        settings = json.loads((WORKSPACE / ".claude" / "settings.json").read_text())
        matchers = [h["matcher"] for h in settings["hooks"]["PreToolUse"]
                    if any("factory-model-gate.py" in x["command"] for x in h["hooks"])]
        self.assertTrue(any(re.fullmatch(m, "mcp__ccd_session__start_session") for m in matchers))


if __name__ == "__main__":
    unittest.main()
