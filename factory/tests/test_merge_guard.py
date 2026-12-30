"""merge-guard.py・merge-ready.py: 古い起点のままの PR をマージさせないこと（#322）。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts/harness/merge-guard.py"
READY = ROOT / "scripts/harness/merge-ready.py"
BOARD = "example/sample-board"
CHECK = f"{READY} 20 -R {BOARD} && "


class MergeGuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dirs = {}
        for name, remote in {"dsb": BOARD, "ws": "example/kz-software-factory"}.items():
            self.dirs[name] = Path(tmp.name) / name
            subprocess.run(["git", "init", "-q", str(self.dirs[name])], check=True)
            subprocess.run(["git", "-C", str(self.dirs[name]), "remote", "add", "origin", f"https://github.com/{remote}.git"], check=True)

    def denied(self, cmd, cwd="ws"):
        data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.dirs[cwd])}
        r = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(data), capture_output=True, text=True, check=True)
        return bool(r.stdout) and json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_merge_without_check_is_refused(self):
        d = self.dirs["dsb"]
        for cmd in (f"cd {d} && gh pr merge 20 --merge --admin 2>&1 | tail -1; gh pr view 20",
                    f'cd "{d}"; gh pr ready 20 && gh pr merge 20 --merge --admin',
                    f"cd {d}; for n in 18 19 20; do gh pr merge $n --merge --admin || break; done",
                    f"R={BOARD}; H=abc; gh pr merge 20 -R $R --merge --match-head-commit $H || exit 1",
                    f"cd {d}\nif ok 20; then gh pr merge 20 --merge; fi",
                    f"gh pr merge https://github.com/{BOARD}/pull/20 --merge",
                    f"gh pr merge --merge --repo={BOARD} 20",
                    f"gh pr update-branch 20 -R {BOARD} && gh pr merge 20 -R {BOARD} --merge",
                    f"gh api -X PUT repos/{BOARD}/pulls/20/merge",
                    f"cd {d} && ! gh pr merge 20 --merge", f"cd {d} && time gh pr merge 20 --merge",
                    f"gh pr -R {BOARD} merge 20 --merge", f"gh -R {BOARD} pr merge 20 --merge",
                    f"GH_REPO={BOARD} gh pr merge 20 --merge", f"export GH_REPO={BOARD}; gh pr merge 20 --merge",
                    f"pushd {d} && gh pr merge 20 --merge",
                    f"R=example/other; gh pr view 20 -R $R; R={BOARD}; gh pr merge 20 -R ${{R}} --merge",
                    f"cd {d} && (cd {self.dirs['ws']} && git log -1); gh pr merge 20 --merge"):
            with self.subTest(cmd):
                self.assertTrue(self.denied(cmd))
        self.assertTrue(self.denied("gh pr merge 20 --merge", cwd="dsb"))

    def test_check_must_be_right_before_and_for_the_same_pr(self):
        for cmd in (CHECK + f"gh pr merge 21 -R {BOARD} --merge",
                    CHECK.replace("&&", ";") + f"gh pr merge 20 -R {BOARD} --merge",
                    f"{READY} 20 -R example/other && gh pr merge 20 -R {BOARD} --merge",
                    f"{READY} 20 && gh pr merge 20 -R {BOARD} --merge",
                    CHECK + f"gh pr merge 20 -R {BOARD} --merge && gh pr merge 21 -R {BOARD} --merge"):
            with self.subTest(cmd):
                self.assertTrue(self.denied(cmd))

    def test_checked_merge_passes(self):
        d = self.dirs["dsb"]
        for cmd in (CHECK + f"gh pr merge 20 -R {BOARD} --merge --admin",
                    CHECK.replace("&&", "\\\n  &&") + f"gh pr merge 20 -R {BOARD} --merge",
                    CHECK.replace("&&", "2>&1 && \\\n") + f"gh pr merge 20 -R {BOARD} --merge",
                    f"cd {d} && {READY} 20 && gh pr merge --subject x 20 --merge",
                    f"cd {self.dirs['dsb']}; for n in 19 20; do {READY} $n && gh pr merge $n --merge --admin || break; done"):
            with self.subTest(cmd):
                self.assertFalse(self.denied(cmd))

    def test_other_repos_and_mentions_pass(self):
        for cmd in (f"cd {self.dirs['dsb']} && gh pr merge 20 --disable-auto", f"cd {self.dirs['dsb']} && gh pr merge --help",
                    f"(cd {self.dirs['dsb']} && gh pr view 20); gh pr merge 475 --merge",
                    "gh pr merge 475 --merge", "gh pr merge 5 -R example/sample-product-backend --merge",
                    "git add notes/sample-board && gh pr merge 475 --merge",
                    f"cd {self.dirs['dsb']} && gh pr view 20",
                    f"cat > {self.dirs['dsb']}/a.md <<'E'\ngh pr merge 20 -R {BOARD}\nE"):
            with self.subTest(cmd):
                self.assertFalse(self.denied(cmd))

    def test_hook_is_registered(self):
        groups = json.loads((ROOT / ".claude/settings.json").read_text())["hooks"]["PreToolUse"]
        self.assertTrue(any("merge-guard.py" in h["command"] for g in groups if g["matcher"] == "Bash" for h in g["hooks"]))


class MergeReadyTest(unittest.TestCase):
    def ready(self, behind=0, checks=(("test", "pass"), ("Release note", "pass")), fail=False):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "gh"
            out = {"view": {"number": 20, "url": f"https://github.com/{BOARD}/pull/20", "headRefOid": "a" * 40, "baseRefName": "main"},
                   "api": {"behind_by": behind}, "checks": [{"name": n, "bucket": b} for n, b in checks]}
            fake.write_text(f"#!{sys.executable}\nimport json, sys\nout = json.loads({json.dumps(json.dumps(out))})\n"
                            f"if {fail}: sys.exit('HTTP 401')\n"
                            "key = 'api' if sys.argv[1] == 'api' else sys.argv[2]\n"
                            "if out[key] == []: sys.exit('no checks reported on the branch')\n"
                            "print(json.dumps(out[key]))\n")
            fake.chmod(0o755)
            return subprocess.run([sys.executable, str(READY), "20", "-R", BOARD], capture_output=True, text=True,
                                  env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}"})

    def test_latest_and_green_is_ready(self):
        r = self.ready(checks=(("test", "pass"), ("Release note", "pass"), ("mutation", "fail")))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_behind_is_not_ready_even_if_green(self):
        r = self.ready(behind=1)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"gh pr update-branch 20 -R {BOARD}", r.stdout)

    def test_unfinished_failed_or_unregistered_checks_are_not_ready(self):
        for checks in ((("test", "pending"),), (("test", "fail"),), (("check", "pass"),), (),
                       (("test", "pass"), ("Release note", "fail"))):
            with self.subTest(checks):
                self.assertEqual(self.ready(checks=checks).returncode, 1)

    def test_gh_failure_is_not_ready(self):
        self.assertEqual(self.ready(fail=True).returncode, 2)


if __name__ == "__main__":
    unittest.main()
