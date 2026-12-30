"""scripts/harness/red-on-base.py: 直す前のコードでも通るテストを、直した証拠として通さないこと（#325）。"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/harness/red-on-base.py"
FIXED = "def add(a, b):\n    return a + b\n"
TEST = ("import unittest\nfrom factory.calc import add\n\n\nclass T(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add({a}, {b}), {a} + {b})\n")


class RedOnBaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.write("factory/calc.py", "def add(a, b):\n    return a - b\n")
        self.write("factory/tests/test_old.py", TEST.format(a=1, b=0))
        self.write("factory/SKILL.md", "手順\n")
        self.git("init", "-q", "-b", "master")
        self.git("add", ".")
        self.git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "init")

    def write(self, name, body):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def run_script(self, base="HEAD"):
        return subprocess.run([sys.executable, str(SCRIPT), base], cwd=self.repo, capture_output=True, text=True)

    def test_test_that_fails_on_base_is_accepted(self):
        self.write("factory/calc.py", FIXED)
        self.write("factory/tests/test_calc.py", TEST.format(a=1, b=2))
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("test_add", r.stdout)

    def test_test_that_passes_on_base_is_refused(self):
        self.write("factory/calc.py", FIXED)
        self.write("factory/tests/test_calc.py", TEST.format(a=2, b=0))
        r = self.run_script()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("直す前のコードでも全部通る", r.stdout)

    def test_code_change_without_test_is_refused(self):
        self.write("factory/calc.py", FIXED)
        r = self.run_script()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("factory/calc.py", r.stdout)

    def test_removed_code_needs_a_test_too(self):
        (self.repo / "factory/calc.py").unlink()
        self.assertEqual(self.run_script().returncode, 1)

    def test_guide_only_change_is_accepted(self):
        self.write("factory/SKILL.md", "手順を足す\n")
        self.assertEqual(self.run_script().returncode, 0)

    def test_committed_and_staged_changes_are_seen(self):
        self.write("factory/calc.py", FIXED)
        self.git("add", ".")
        self.git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "直す")
        self.write("factory/tests/test_calc.py", TEST.format(a=1, b=2))
        self.git("add", ".")
        self.assertEqual(self.run_script("HEAD^").returncode, 0)

    def test_unknown_base_is_an_error(self):
        self.assertEqual(self.run_script("no-such").returncode, 2)


if __name__ == "__main__":
    unittest.main()
