"""scripts/harness/app-commit-confirm.py: job を通さないアプリのリポへのコミットの前に、確認を出すこと（#376）。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "scripts/harness/app-commit-confirm.py"


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
                   check=True, capture_output=True)


class AppCommitConfirmTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.ws = self.tmp / "ws"
        for name in ("ws", "sample-backend", "sample-e2e"):
            (self.tmp / name).mkdir()
            git(self.tmp / name, "init", "-q", "-b", "develop")
            git(self.tmp / name, "commit", "-q", "--allow-empty", "-m", "init")
        (self.ws / "repos").mkdir()
        for name, real in {"backend": "sample-backend", "e2e": "sample-e2e"}.items():
            (self.ws / "repos" / name).symlink_to(self.tmp / real)
        pack = self.ws / "products/sample/product.json"
        pack.parent.mkdir(parents=True)
        pack.write_text(json.dumps({
            "repos": {"backend": {"path": "repos/backend", "remote": "example/sample-backend"},
                      "e2e": {"path": "repos/e2e", "remote": "example/sample-e2e"}},
            "e2e": {"repo": "repos/e2e"},
        }))
        self.backend = self.ws / "repos/backend"

    def worktree(self, branch):
        path = self.tmp / "wt" / branch
        git(self.backend, "worktree", "add", "-q", "-b", branch, str(path))
        return path

    def job(self, stage, branch="release/TASK-1"):
        path = self.ws / "notes/sample/design-docs/TASK-1/works/a/job/job.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "product": "sample", "stage": stage, "tasks": {"be": {"repo": "backend", "branch": branch}},
            "integration": {"branch": "factory/TASK-1-a", "worktrees": {"backend": "x"}},
        }))

    def hook(self, cmd, cwd, event="PreToolUse", call="c1", session="s1", **extra):
        data = {"tool_name": "Bash", "hook_event_name": event, "cwd": str(cwd), "session_id": session,
                "tool_use_id": call, "tool_input": {"command": cmd}, **extra}
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(data), capture_output=True, text=True,
                           env={**os.environ, "FACTORY_ROOT": str(self.ws), "TMPDIR": str(self.tmp)})
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout else None

    def assertAsks(self, cmd, cwd, **kw):
        out = self.hook(cmd, cwd, **kw)
        self.assertIsNotNone(out, cmd)
        self.assertEqual(out["permissionDecision"], "ask")
        return out["permissionDecisionReason"]

    def test_direct_commits_ask(self):
        wt = self.worktree("release/TASK-1")
        for cmd, cwd in (
            ("git commit -m x", wt),
            ("git cherry-pick b5114b0875", wt),
            ("git revert b8c3fcea0f", wt),
            (f"cd {wt} && git add -A && git commit -q -F - <<'EOF'\nfix\nEOF", self.ws),
            (f'git -C "{wt}" commit -m x', self.ws),
            (f"W={wt}; cd $W; git commit -m x", self.ws),
            (f"git -c user.name=a -C {wt} commit -m x", self.ws),
            ("git --no-pager commit -m x", wt),
            ("command git commit -m x", wt),
            (f"git --git-dir={self.backend}/.git commit -m x", self.ws),
            (f"cd {self.ws} && cd repos/backend && git commit -m x", self.tmp),
        ):
            with self.subTest(cmd):
                self.assertIn("example/sample-backend", self.assertAsks(cmd, cwd))
        self.assertIn("release/TASK-1", self.assertAsks("git commit -m x", wt))

    def test_branch_made_in_the_same_command_asks(self):
        made = 'cd "$(git -C ~/projects/sample-backend wt feature/TASK-2 | tail -1)" && git commit -m x'
        self.assertAsks(made, self.ws, call="c1")
        self.hook(made, self.ws, event="PostToolUse", call="c1")
        self.assertAsks(made, self.ws, call="c2")  # どのブランチか分からないので、覚えない
        self.assertAsks(f"cd {self.tmp}/sample-backend/.wt/new && git commit -m x", self.ws)

    def test_branch_switched_in_the_same_command_is_the_target(self):
        self.worktree("release/TASK-1")
        for i, (cmd, name) in enumerate((
            ("git checkout -q -b release/TASK-2 origin/develop && git commit -m x", "release/TASK-2"),
            ("git switch release/TASK-1 && git commit -m x", "release/TASK-1"),
            ("git checkout develop -- a.txt; git commit -m x", "develop"),
            ("git checkout -- release/TASK-1; git commit -m x", "develop"),
            (f"git switch -c proto/a; cd {self.backend}; git commit -m x", "不明"),
        )):
            with self.subTest(cmd):
                self.assertIn(name, self.assertAsks(cmd, self.backend, session=f"b{i}"))
        self.assertIsNone(self.hook("git switch -c proto/x && git commit -m x", self.backend))
        cmd = "git checkout -b release/TASK-3 && git commit -m x"
        self.assertAsks(cmd, self.backend, call="c1")
        self.hook(cmd, self.backend, event="PostToolUse", call="c1")
        self.assertAsks("git commit -m x", self.backend, call="c2")  # 許可したのは develop ではない

    def test_folder_not_made_yet_does_not_use_the_parents_branch(self):
        git(self.backend, "switch", "-q", "-c", "proto/parent")
        cmd = f"git -C {self.backend} wt feature/x; cd {self.tmp}/sample-backend/.wt/feature/x && git commit -m x"
        self.assertAsks(cmd, self.ws)

    def test_broken_state_file_still_asks(self):
        state = self.tmp / "claude-app-commit/s1.json"
        state.parent.mkdir()
        state.write_text('{"asked": {')
        self.assertAsks("git commit -m x", self.backend)

    def test_workspace_path_in_a_variable_passes(self):
        self.assertIsNone(self.hook("W=$PWD; ls ~/projects/sample-backend; cd $W && git commit -m x", self.ws))

    def test_job_branch_asks_only_after_implementation(self):
        wt = self.worktree("release/TASK-1")
        for stage in ("building", "reviewing", "accepting"):
            self.job(stage)
            self.assertIsNone(self.hook("git commit -m x", wt), stage)
        for stage in ("human-review", "done", "abandoned"):
            self.job(stage)
            self.assertAsks("git commit -m x", wt)
        self.job("reviewing", branch="release/TASK-9")
        self.assertAsks("git commit -m x", wt)

    def test_builder_prototype_e2e_and_workspace_pass(self):
        wt = self.worktree("release/TASK-1")
        self.assertIsNone(self.hook("git commit -m x", wt, agent_type="factory-builder"))
        self.assertAsks("git commit -m x", wt, agent_type="general-purpose")
        self.assertIsNone(self.hook("git commit -m x", self.worktree("proto/TASK-1-a")))
        self.assertIsNone(self.hook("git commit -m x", self.ws / "repos/e2e"))
        self.assertIsNone(self.hook("git commit -m x", self.ws))
        self.assertIsNone(self.hook(f"(cd {wt} && git status); git commit -m x", self.ws))

    def test_mentions_and_other_commands_pass(self):
        for cmd in ('git log --grep "git commit"', "git commit-tree HEAD^{tree}", "git status",
                    "cat > a.md <<'E'\ngit commit -m x\nE"):
            with self.subTest(cmd):
                self.assertIsNone(self.hook(cmd, self.backend))

    def test_finishing_a_merge_passes(self):
        wt = self.worktree("release/TASK-1")
        git(wt, "commit", "-q", "--allow-empty", "-m", "a")
        git(self.backend, "commit", "-q", "--allow-empty", "-m", "b")
        git(wt, "merge", "-q", "--no-commit", "--no-ff", "develop")
        self.assertIsNone(self.hook("git commit --no-edit", wt))

    def test_approved_branch_is_not_asked_again_in_the_session(self):
        wt = self.worktree("release/TASK-1")
        self.assertAsks("git commit -m x", wt, call="c1")
        self.assertAsks("git commit -m x", wt, call="c2")  # c1 は拒否された（コミットが走っていない）
        self.hook("git commit -m x", wt, event="PostToolUse", call="c2")
        self.assertIsNone(self.hook("git commit -m y", wt, call="c3"))
        self.assertAsks("git commit -m y", wt, call="c4", session="s2")
        self.assertAsks("git commit -m y", self.worktree("release/TASK-2"), call="c5")

    def test_hook_is_registered_for_both_events(self):
        hooks = json.loads((ROOT / ".claude/settings.json").read_text())["hooks"]
        for event in ("PreToolUse", "PostToolUse"):
            commands = [h["command"] for g in hooks[event] if g["matcher"] == "Bash" for h in g["hooks"]]
            self.assertTrue(any("app-commit-confirm.py" in c for c in commands), event)


if __name__ == "__main__":
    unittest.main()
