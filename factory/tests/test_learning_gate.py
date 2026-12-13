"""learning-gate（Stop hook）: メインのチェックアウトへの notes の書き込みは記録とみなさない"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "scripts/harness/learning-gate.py"
MAIN = "/work/kz-software-factory"


def tool(name, **inp):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": inp}]}}


COMMIT = tool("Bash", command="git commit -m x")


class LearningGateTest(unittest.TestCase):
    def run_hook(self, events, **extra):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "t.jsonl"
            t.write_text("\n".join(json.dumps(e) for e in events))
            data = {"session_id": f"s-{d[-8:]}", "transcript_path": str(t), **extra}
            r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(data), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def test_main_checkout_notes_write_blocks(self):
        out = self.run_hook([COMMIT, tool("Write", file_path=f"{MAIN}/notes/sample-product/architecture/x.md")])
        self.assertEqual(out["decision"], "block")
        self.assertIn("worktree", out["reason"])

    def test_main_checkout_bash_write_blocks(self):
        cmd = f"cat > {MAIN}/notes/sample-secondary/domain/x.md <<EOF\nx\nEOF"
        out = self.run_hook([COMMIT, tool("Bash", command=cmd)])
        self.assertEqual(out["decision"], "block")

    def test_worktree_notes_write_passes(self):
        for base in (f"{MAIN}/.wt/docs/foo", f"{MAIN}/.claude/worktrees/foo"):
            with self.subTest(base=base):
                ev = [COMMIT, tool("Write", file_path=f"{base}/notes/sample-product/architecture/x.md")]
                self.assertIsNone(self.run_hook(ev))

    def test_memory_write_passes(self):
        p = "/home/u/.claude/projects/-work-ws/memory/x.md"
        self.assertIsNone(self.run_hook([COMMIT, tool("Write", file_path=p)]))

    def test_factory_issue_upsert_passes(self):
        cmd = "python3 scripts/harness/factory-issue.py upsert --title x"
        self.assertIsNone(self.run_hook([COMMIT, tool("Bash", command=cmd)]))

    def test_stop_hook_active_passes(self):
        self.assertIsNone(self.run_hook([COMMIT], stop_hook_active=True))


if __name__ == "__main__":
    unittest.main()
