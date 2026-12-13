"""シェルスクリプトの書き方のテスト。

変数の直後に全角文字が続く書き方（`$var（`）は、factory が subprocess で動かす C ロケールの bash 3.2 で
全角文字のバイトまで変数名に読まれ、`set -u` で unbound variable になる。`${var}（` と書く。

実行: PYTHONPATH=factory/tests python3 -m unittest factory/tests/test_shell_scripts.py
"""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
VAR_BEFORE_MULTIBYTE = re.compile(r"(?<!\\)\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7F]")


def shell_scripts():
    # まだコミットしていない新しいスクリプトも見る（コミット済みだけだと、手元で通って CI で落ちる）
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.sh"], cwd=WORKSPACE, capture_output=True, text=True, check=True).stdout
    paths = [WORKSPACE / p for p in out.splitlines()]
    for p in (WORKSPACE / "factory" / "bin").iterdir():
        if p.is_file() and p.read_text(errors="ignore").startswith(("#!/bin/sh", "#!/bin/bash", "#!/usr/bin/env bash")):
            paths.append(p)
    return paths


class VarBeforeMultibyteTest(unittest.TestCase):
    def test_no_bare_variable_before_multibyte(self):
        found = []
        for path in shell_scripts():
            for n, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
                if VAR_BEFORE_MULTIBYTE.search(line):
                    found.append(f"{path.relative_to(WORKSPACE)}:{n}: {line.strip()}")
        self.assertEqual(found, [], "変数の直後に全角文字がある。${var} と書く:\n" + "\n".join(found))


FAKE_UV = """#!/bin/sh
case $FAKE in
  pass) echo OK; exit 0;;
  known) echo "FAIL: test_known (apps.x.tests.T.test_known)"; exit 1;;
  other) echo "FAIL: test_known (apps.x.tests.T.test_known)"; echo "ERROR: test_new (apps.y.tests.U.test_new)"; exit 1;;
  crash) echo "Traceback: db down"; exit 1;;
esac
"""


class BackendKnownFailuresTest(unittest.TestCase):
    """sample-product の backend のチェックは、落ちたテストがすべて FACTORY_KNOWN_FAILURES に入るときだけ通す。"""

    def run_check(self, fake, known):
        with tempfile.TemporaryDirectory() as d:
            uv = Path(d) / "uv"
            uv.write_text(FAKE_UV)
            uv.chmod(0o755)
            env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}", "FAKE": fake, "FACTORY_SKIP_LINT": "1",
                   "FACTORY_CHANGED_FILES": "apps/x/a.py", "FACTORY_KNOWN_FAILURES": known}
            return subprocess.run(["sh", WORKSPACE / "products/sample-product/checks/backend.sh", "base", "db", "apps.x"],
                                  env=env, capture_output=True, text=True).returncode

    def test_known_failures(self):
        full = "apps.x.tests.T.test_known"
        cases = [("pass", "", 0), ("known", "", 1), ("known", "test_known", 1),  # メソッド名だけでは通さない
                 ("known", full, 0), ("known", "apps.z.tests.V.test_known", 1),  # 同じメソッド名の別のテスト
                 ("other", full, 1), ("crash", full, 1)]
        for fake, known, want in cases:
            with self.subTest(fake=fake, known=known):
                self.assertEqual(self.run_check(fake, known), want)


class TestdbMissingWorktreeTest(unittest.TestCase):
    """無い worktree を渡されたら、template を消す前に止まる。"""

    def test_missing_worktree_does_not_drop_template(self):
        with tempfile.TemporaryDirectory() as d:
            calls = Path(d) / "calls"
            docker = Path(d) / "docker"
            docker.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n')
            docker.chmod(0o755)
            env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}", "TESTDB_COMPOSE_DIR": d}
            r = subprocess.run(["sh", WORKSPACE / "products/sample-product/adapters/testdb.sh", "sample_x", f"{d}/no-such-worktree"],
                               env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("worktree が無い", r.stderr)
            self.assertNotIn("DROP DATABASE", calls.read_text())


if __name__ == "__main__":
    unittest.main()
