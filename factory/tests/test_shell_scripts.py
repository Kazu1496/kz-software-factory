"""シェルスクリプトの書き方のテスト。

変数の直後に全角文字が続く書き方（`$var（`）は、factory が subprocess で動かす C ロケールの bash 3.2 で
全角文字のバイトまで変数名に読まれ、`set -u` で unbound variable になる。`${var}（` と書く。

実行: PYTHONPATH=factory/tests python3 -m unittest factory/tests/test_shell_scripts.py
"""

import os
import re
import shutil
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


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True, capture_output=True)


class CheckRepo:
    """チェックを流すリポ。uv・npm は、渡された引数を calls に書いて $FAIL を含む呼び出しだけ失敗する偽物。"""

    def __init__(self, d, files):
        self.root = Path(d) / "repo"
        self.bin = Path(d) / "bin"
        self.calls = Path(d) / "calls"
        self.bin.mkdir()
        self.root.mkdir()
        for name in ("uv", "npm"):
            (self.bin / name).write_text('#!/bin/sh\necho "$*" >> "$CALLS"\n[ -z "$FAIL" ] || case "$*" in *"$FAIL"*) exit 1;; esac\n')
            (self.bin / name).chmod(0o755)
        git(self.root, "init", "-q", "-b", "base")
        self.commit(files)
        git(self.root, "switch", "-q", "-c", "work")

    def commit(self, files):
        for path, text in files.items():
            p = self.root / path
            if text is None:
                p.unlink()
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "x")

    def run(self, script, *args, fail=""):
        self.calls.write_text("")
        env = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
        env.update(PATH=f"{self.bin}:{os.environ['PATH']}", CALLS=str(self.calls), FAIL=fail)
        r = subprocess.run(["sh", WORKSPACE / "products/sample-product/checks" / script, "base", *args], cwd=self.root,
                           env=env, capture_output=True, text=True)
        return r, self.calls.read_text().splitlines()


class BackendLintToolsTest(unittest.TestCase):
    """backend のチェックは、ブランチの pyproject.toml の依存で lint と型の道具を選ぶ。"""

    def run_check(self, deps, changes, fail=""):
        with tempfile.TemporaryDirectory() as d:
            repo = CheckRepo(d, {"pyproject.toml": f"dev = [\n{deps}]\n", "apps/x/a.py": "a = 1\n", "apps/x/old.py": "b = 1\n"})
            repo.commit(changes)
            r, calls = repo.run("backend.sh", "", fail=fail)
            return r.returncode, [re.sub(r"\b[0-9a-f]{40}\b", "<sha>", c) for c in calls]

    RUFF = '  "ruff==0.17.7",\n  "ty==1.4.0",\n'
    FLAKE8 = '  "flake8==7.3.0",\n  "basedpyright>=1.34.0",\n'
    DIFF = ["run python -m lint <sha> HEAD", "run python -m lint.unreachable_tests", "run python -m lint.ty_diff <sha> HEAD"]

    def test_tools(self):
        changed, removed, other = {"apps/x/a.py": "a = 2\n"}, {"apps/x/old.py": None}, {"README.md": "x\n"}
        cases = [("ruff", self.RUFF, changed, ["run ruff check --no-fix --force-exclude apps/x/a.py", *self.DIFF]),
                 ("ruff・消しただけ", self.RUFF, removed, self.DIFF),
                 ("ruff・.py の変更なし", self.RUFF, other, []),
                 ("flake8", self.FLAKE8, changed, ["run flake8 apps/x/a.py", "run basedpyright apps/x/a.py"])]
        for label, deps, changes, want in cases:
            with self.subTest(label):
                self.assertEqual(self.run_check(deps, changes), (0, want))

    def test_each_failure_stops(self):
        for fail in ("ruff check", "-m lint ", "lint.unreachable_tests", "lint.ty_diff"):
            with self.subTest(fail):
                self.assertEqual(self.run_check(self.RUFF, {"apps/x/a.py": "a = 2\n"}, fail=fail)[0], 1)


class FrontClientSpecsTest(unittest.TestCase):
    """Console のチェックは、変えた spec と、変えたファイルに対応する spec だけを流す。"""

    APP = "Management/src/app"

    def run_check(self, changes, fail=""):
        with tempfile.TemporaryDirectory() as d:
            files = {"Management/node_modules/.keep": "", **{f"{self.APP}/{p}": "x\n" for p in (
                "a/a.component.ts", "a/a.component.html", "a/a.component.spec.ts", "b/b.service.ts", "c/c.ts", "c/c.spec.ts")}}
            repo = CheckRepo(d, files)
            repo.commit({p if p.startswith("README") else f"{self.APP}/{p}": t for p, t in changes.items()})
            r, calls = repo.run("web-console.sh", "", fail=fail)
            return r.returncode, calls

    def test_specs(self):
        base = ["run lint", "run typecheck"]
        a, c = "--include=src/app/a/a.component.spec.ts", "--include=src/app/c/c.spec.ts"
        cases = [("テンプレートと本体は 1 回", {"a/a.component.html": "y\n", "a/a.component.ts": "y\n"}, [f"run test -- {a}"]),
                 ("spec だけ", {"c/c.spec.ts": "y\n"}, [f"run test -- {c}"]),
                 ("本体を消して spec が残る", {"c/c.ts": None}, [f"run test -- {c}"]),
                 ("spec ごと消す", {"c/c.ts": None, "c/c.spec.ts": None}, []),
                 ("対応する spec が無い", {"b/b.service.ts": "y\n"}, []),
                 ("足した spec と 2 つ", {"n/n.spec.ts": "y\n", "c/c.ts": "y\n"}, [f"run test -- {c} --include=src/app/n/n.spec.ts"]),
                 ("日本語の名前", {"n/請求.spec.ts": "y\n"}, ["run test -- --include=src/app/n/請求.spec.ts"]),
                 ("アプリの外", {"README.md": "y\n"}, [])]
        for label, changes, want in cases:
            with self.subTest(label):
                self.assertEqual(self.run_check(changes), (0, base + want))

    def test_unknown_base_stops(self):
        with tempfile.TemporaryDirectory() as d:
            repo = CheckRepo(d, {"Management/node_modules/.keep": ""})
            git(repo.root, "branch", "-D", "base")
            self.assertNotEqual(repo.run("web-console.sh", "")[0].returncode, 0)

    def test_failure_stops(self):
        for fail in ("run lint", "run typecheck", "run test"):
            with self.subTest(fail):
                self.assertEqual(self.run_check({"c/c.ts": "y\n"}, fail=fail)[0], 1)


class TestdbMissingWorktreeTest(unittest.TestCase):
    """無い worktree を渡されたら、template を消す前に止まる。"""

    def test_missing_worktree_does_not_drop_template(self):
        with tempfile.TemporaryDirectory() as d:
            calls = Path(d) / "calls"
            docker = Path(d) / "docker"
            docker.write_text(f'#!/bin/sh\necho "$@" >> {calls}\ncase "$*" in "compose ps "*) echo id;; esac\n')
            docker.chmod(0o755)
            env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}", "TESTDB_COMPOSE_DIR": d}
            r = subprocess.run(["sh", WORKSPACE / "products/sample-product/adapters/testdb.sh", "sample_x", f"{d}/no-such-worktree"],
                               env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("worktree が無い", r.stderr)
            self.assertNotIn("DROP DATABASE", calls.read_text())


# $DB_PORT は起動中の db のホスト側のポート（空なら起動していない）。ps は本物と同じく、起動していなくても終了コード 0 で返す。
# ほかの呼び出しは引数の最後が SQL。$SAME_SERVER があるときだけ、Django（uv）の作った template がこの db に見える
FAKE_DOCKER = """#!/bin/sh
case "$*" in
  "compose ps "*) [ -z "$DB_PORT" ] || echo id; exit 0;;
  "compose port "*) echo "0.0.0.0:$DB_PORT"; exit 0;;
esac
for sql; do :; done
echo "$sql" >> "$CALLS"
case $sql in "SELECT 1 FROM pg_database WHERE datname='test_t_template'") [ -z "$SAME_SERVER" ] || echo 1;; esac
"""


class TestDbServerTest(unittest.TestCase):
    """testdb アダプタは、テストがつながる db を用意できないとき、直すところを示して異常終了する。"""

    def run_adapter(self, *args, same_server="1", db_port="5442", want_port=""):
        with tempfile.TemporaryDirectory() as d:
            for name, body in (("docker", FAKE_DOCKER), ("uv", "#!/bin/sh\nexit 0\n")):
                (Path(d) / name).write_text(body)
                (Path(d) / name).chmod(0o755)
            calls = Path(d) / "calls"
            calls.touch()
            subprocess.run(["git", "init", "-q", d], check=True)
            env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}", "CALLS": str(calls), "SAME_SERVER": same_server,
                   "DB_PORT": db_port, "TESTDB_PORT": want_port, "TESTDB_TEMPLATE": "t_template", "TESTDB_COMPOSE_DIR": d}
            r = subprocess.run(["sh", WORKSPACE / "products/sample-product/adapters/testdb.sh", *(args or ("x", d))],
                               env=env, capture_output=True, text=True)
            return r, calls.read_text(), d

    def test_creates_db(self):
        for label, want_port in (("ポートの指定なし", ""), ("指定のポートで起動している", "5442")):
            with self.subTest(label):
                r, calls, _ = self.run_adapter(want_port=want_port)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("CREATE DATABASE test_x TEMPLATE test_t_template", calls)

    def test_other_server(self):
        r, calls, src = self.run_adapter(same_server="")
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"{src}/.env の DB の接続先", r.stderr)
        self.assertNotIn("CREATE DATABASE", calls)

    def test_db_not_running(self):
        for label, args in (("作る", ()), ("消す", ("--drop", "x"))):
            with self.subTest(label):
                r, calls, compose_dir = self.run_adapter(*args, db_port="")
                self.assertEqual(r.returncode, 1)
                self.assertIn(compose_dir, r.stderr)
                self.assertIn("docker compose up -d db", r.stderr)
                self.assertEqual(calls, "")

    def test_db_not_running_shows_expected_port(self):
        r, _, _ = self.run_adapter(db_port="", want_port="5442")
        self.assertIn("5442", r.stderr)

    def test_other_port(self):
        r, calls, _ = self.run_adapter(db_port="5432", want_port="5442")
        self.assertEqual(r.returncode, 1)
        self.assertIn("5432", r.stderr)
        self.assertIn("5442", r.stderr)
        self.assertEqual(calls, "")

    def test_sample_secondary_uses_own_db(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            for product in ("sample-product", "sample-secondary"):
                adapters = root / "products" / product / "adapters"
                adapters.mkdir(parents=True)
                shutil.copy(WORKSPACE / "products" / product / "adapters/testdb.sh", adapters)
            compose_dir = root / "repos/sample-secondary-backend"
            compose_dir.mkdir(parents=True)
            (root / "docker").write_text(FAKE_DOCKER)
            (root / "docker").chmod(0o755)
            env = {**os.environ, "PATH": f"{root}:{os.environ['PATH']}", "CALLS": str(root / "calls"), "DB_PORT": "5432"}
            r = subprocess.run(["sh", root / "products/sample-secondary/adapters/testdb.sh", "x"],
                               env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("5442 ではなく 5432", r.stderr)
        self.assertIn(str(compose_dir), r.stderr)

    def test_drop_ignores_port(self):
        r, calls, _ = self.run_adapter("--drop", "x", db_port="5432", want_port="5442")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("DROP DATABASE IF EXISTS test_x", calls)


if __name__ == "__main__":
    unittest.main()
