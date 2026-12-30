"""scripts/harness/push-guard.py: マージ済みの PR のブランチへ、続きのコミットを push させないこと（#183）。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[2] / "scripts/harness/push-guard.py"
GH = """#!/usr/bin/env python3
import json, os, sys
a = sys.argv
if os.environ.get("GH_FAIL") in ("1", *a):
    sys.exit(1)
key, name = ("headRefName", a[a.index("--head") + 1]) if "--head" in a else ("baseRefName", a[a.index("--base") + 1])
prs = [p for p in json.load(open(os.environ["GH_PRS"])) if p[key] == name and a[a.index("-R") + 1] == "example/app"]
print(json.dumps([p for p in prs if a[a.index("--state") + 1] == "all" or p["state"] == "OPEN"]))
"""


class PushGuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "repo"
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.tmp)
        self.git("remote", "add", "origin", "git@github.com:example/app.git")
        self.commit()
        self.git("switch", "-q", "-c", "feat/a")
        self.merged_head = self.commit()
        (self.tmp / "bin").mkdir()
        (self.tmp / "bin/gh").write_text(GH)
        (self.tmp / "bin/gh").chmod(0o755)
        self.prs(self.pr(1, "MERGED", self.merged_head))

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args], cwd=cwd or self.repo,
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self):
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def pr(self, number, state, head, branch="feat/a", base="main"):
        return {"number": number, "state": state, "mergedAt": f"2026-12-0{number}T00:00:00Z" if state == "MERGED" else None,
                "headRefOid": head, "headRefName": branch, "baseRefName": base}

    def prs(self, *prs):
        (self.tmp / "prs.json").write_text(json.dumps(prs))

    def denied(self, cmd, cwd=None, **env):
        data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd or self.repo)}
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(data), capture_output=True, text=True,
                           env={**os.environ, "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                                "GH_PRS": str(self.tmp / "prs.json"), **env})
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout:
            return None
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def test_new_commit_on_a_merged_branch_is_refused(self):
        self.commit()
        for cmd, cwd in (("git push", None), ("git push -q -u origin feat/a 2>&1 | tail -1", None), ("git push origin HEAD", None),
                         ("git push origin HEAD:feat/a", None), ("git push --force-with-lease origin +feat/a", None),
                         (f"cd {self.repo} && git push", self.tmp), (f"git -C {self.repo} push origin HEAD", self.tmp),
                         ("git push -q && gh pr edit 1 --body x", None), ("git push origin feat/a --tags", None),
                         ('git push -u origin "$(git branch --show-current)"', None), ("git push origin feat/a > /dev/null", None)):
            with self.subTest(cmd):
                reason = self.denied(cmd, cwd)
                self.assertIn("#1", reason or "")
                self.assertIn("origin/main", reason)

    def test_push_after_a_multi_line_argument_is_refused(self):
        self.commit()
        self.assertIsNotNone(self.denied('gh pr comment 1 --body "a\nb" && git push'))

    def test_other_branch_named_in_the_command_is_checked(self):
        self.commit()
        self.git("switch", "-q", "main")
        self.assertIsNotNone(self.denied("git push origin feat/a"))
        self.assertIsNotNone(self.denied("git switch feat/a && git push"))
        self.assertIsNone(self.denied("git switch feat/a && git switch -c feat/b && git push -u origin HEAD"))

    def test_each_branch_of_a_loop_is_checked(self):
        self.commit()
        for cmd in ("for b in x a; do git push -q origin feat/$b 2>&1 | tail -1; done", 'for b in feat/x feat/a\ndo\n  git push origin "${b}"\ndone'):
            with self.subTest(cmd):
                self.assertIsNotNone(self.denied(cmd))
        self.assertIsNone(self.denied("for b in x y; do git push origin feat/$b; done"))

    def test_open_pr_or_no_pr_passes(self):
        head = self.commit()
        self.prs(self.pr(1, "MERGED", self.merged_head), self.pr(2, "OPEN", head))
        self.assertIsNone(self.denied("git push"))
        self.prs(self.pr(1, "CLOSED", self.merged_head))
        self.assertIsNone(self.denied("git push"))
        self.prs()
        self.assertIsNone(self.denied("git push"))

    def test_nothing_new_since_the_merge_passes(self):
        self.assertIsNone(self.denied("git push"))

    def test_commit_added_in_the_same_command_is_refused(self):
        for cmd in ("git cherry-pick main && git push", "git merge main && git push origin feat/a", f"git -C {self.repo} pull --rebase; git push"):
            with self.subTest(cmd):
                self.assertIsNotNone(self.denied(cmd))

    def test_push_to_another_repo_passes(self):
        self.commit()
        self.git("remote", "add", "fork", "https://github.com/someone/app.git")
        for cmd in ("git push fork feat/a", "git push https://github.com/x/y.git feat/a"):
            with self.subTest(cmd):
                self.assertIsNone(self.denied(cmd))

    def test_base_of_an_open_pr_and_long_lived_branches_pass(self):
        self.commit()
        self.prs(self.pr(1, "MERGED", self.merged_head), self.pr(2, "OPEN", "x", branch="feat/child", base="feat/a"))
        self.assertIsNone(self.denied("git push"))
        self.prs(self.pr(1, "MERGED", self.merged_head, branch="develop"))
        self.assertIsNone(self.denied("git push origin HEAD:develop"))

    def test_delete_tags_mentions_and_gh_failure_pass(self):
        self.commit()
        for cmd in ("git push origin --delete feat/a", "git push origin :feat/a", "git push --tags", "git push --dry-run",
                    'echo "git push"', "git stash push -m x", "cat <<'E'\ngit push\nE",
                    'gh pr comment 1 --body "手順\ngit push origin feat/a\n"', "gh pr comment 1 --body='x\ngit push\n'"):
            with self.subTest(cmd):
                self.assertIsNone(self.denied(cmd))
        for fail in ("1", "--base"):
            self.assertIsNone(self.denied("git push", GH_FAIL=fail))


if __name__ == "__main__":
    unittest.main()
