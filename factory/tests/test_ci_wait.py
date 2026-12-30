"""gate のテストを関係するものに絞る範囲（importers）と、human-review の前に PR の CI を待つ job ci のテスト。

uv・gh は呼ばない: PATH の先頭に置いた偽物が、流すテストのラベルを記録する（uv）・用意したチェックの JSON を返す（gh）。
実行: PYTHONPATH=factory/tests python3 -m unittest factory.tests.test_ci_wait（ワークスペースのルートで）
"""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from factory.tests.test_factory import JOB_ID, FactoryCase, sh

ROOT = Path(__file__).resolve().parents[2]
BACKEND_CHECKS = ROOT / "products" / "sample-product" / "checks" / "backend.sh"

FAKE_UV = '#!/bin/sh\necho "$*" >> "$FAKE_UV_LOG"\n'

FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_GH_DIR"]
open(os.path.join(d, "calls.log"), "a").write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:3] == ["pr", "checks"]:
    if os.path.exists(os.path.join(d, "gh-error")):
        sys.stderr.write("HTTP 401: Bad credentials\\n")
        sys.exit(1)
    one = os.path.join(d, f"checks-{sys.argv[3]}.json")  # PR ごとのチェック: {"checks": [...], "required": [名前] か null}
    if os.path.exists(one):
        data = json.load(open(one))
        flaky = os.path.join(d, f"flaky-{sys.argv[3]}")  # 中の数だけ成功したあと、1 回だけ失敗する
        if os.path.exists(flaky):
            left = int(open(flaky).read())
            if left == 0:
                os.remove(flaky)
                sys.stderr.write("HTTP 502\\n")
                sys.exit(1)
            open(flaky, "w").write(str(left - 1))
        if "--required" in sys.argv and data["required"] is None:
            sys.stderr.write("no required checks reported on the 'x' branch\\n")
            sys.exit(1)
        print(json.dumps([c for c in data["checks"] if "--required" not in sys.argv or c["name"] in data["required"]]))
        sys.exit(0)
    if not os.path.exists(os.path.join(d, "checks.json")):
        sys.stderr.write("no checks reported on the 'x' branch\\n")
        sys.exit(1)
    if "--required" in sys.argv and os.path.exists(os.path.join(d, "no-required")):
        sys.stderr.write("no required checks reported on the 'x' branch\\n")
        sys.exit(1)
    print(open(os.path.join(d, "checks.json")).read())
    sys.exit(0)

def read(name, default):
    p = os.path.join(d, name)
    return open(p).read() if os.path.exists(p) else default

if sys.argv[1:3] == ["pr", "view"]:
    print(read("pr.json", '{"baseRefName": "master", "headRefName": "fix", "headRefOid": "abc123"}'))
elif sys.argv[1:3] == ["run", "list"]:
    print(read("runs.json", "[]"))
elif sys.argv[1:3] == ["run", "view"]:
    print(read("run.json", "{}"))
sys.exit(0)
"""

PR = "https://github.com/o/backend/pull/42"


def executable(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class ImportersScopeTest(unittest.TestCase):
    """backend.sh の FACTORY_TEST_SCOPE=importers が、変えたモジュールを参照するテストだけを流すこと。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / "repo"
        files = {
            "apps/foo/__init__.py": "",
            "apps/foo/calc.py": "def add(a, b):\n    return a - b\n",
            "apps/foo/other.py": "X = 1\n",
            "apps/foo/tests/__init__.py": "",
            "apps/foo/tests/test_calc.py": "from apps.foo.calc import add\n",
            "apps/foo/tests/test_other.py": "from apps.foo.other import X\n",
            "apps/bar/__init__.py": "",
            "apps/bar/tests/__init__.py": "",
            "apps/bar/tests/test_from_parent.py": "from apps.foo import (\n    other,\n    calc,\n)\n",
            "apps/bar/tests/test_patch.py": "PATCH = 'apps.foo.calc.add'\n",
            "apps/bar/tests/test_prefix_only.py": "import apps.foo.calculator\n",
            "apps/foo/tests/calc_test_support.py": "def make():\n    return 1\n",
            "apps/bar/tests/test_uses_support.py": "from apps.foo.tests.calc_test_support import make\n",
            "scripts/one_off/tests/test_uses_calc.py": "from apps.foo.calc import add\n",
        }
        for name, body in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(body)
        sh("git", "init", "-q", "-b", "master", str(self.repo))
        sh("git", "config", "user.email", "t@example.com", cwd=self.repo)
        sh("git", "config", "user.name", "t", cwd=self.repo)
        sh("git", "add", ".", cwd=self.repo)
        sh("git", "commit", "-q", "-m", "init", cwd=self.repo)
        sh("git", "switch", "-q", "-c", "fix", cwd=self.repo)  # 起点（master）からの差分を流す
        self.bin = root / "bin"
        self.bin.mkdir()
        executable(self.bin / "uv", FAKE_UV)
        self.log = root / "uv.log"

    def tearDown(self):
        self.tmp.cleanup()

    def run_checks(self, *modules, limit=None):
        env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "FAKE_UV_LOG": str(self.log),
               "FACTORY_TEST_SCOPE": "importers", "FACTORY_SKIP_LINT": "1"}
        if limit is not None:
            env["FACTORY_IMPORTERS_MAX"] = str(limit)
        r = sh("sh", str(BACKEND_CHECKS), "master", "testdb", *modules, cwd=self.repo, env=env, check=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.output = r.stdout + r.stderr
        tests = [ln for ln in self.log.read_text().splitlines() if "manage.py test" in ln]
        self.assertEqual(len(tests), 1, tests)
        return set(tests[0].split("manage.py test ")[1].split(" --settings")[0].split())

    def test_runs_tests_that_reference_changed_module(self):
        (self.repo / "apps/foo/calc.py").write_text("def add(a, b):\n    return a + b\n")
        sh("git", "commit", "-q", "-am", "直す", cwd=self.repo)
        labels = self.run_checks()
        # scripts/ の下のテストは CI でも流さないので拾わない
        self.assertEqual(labels, {"apps.foo.tests.test_calc", "apps.bar.tests.test_from_parent", "apps.bar.tests.test_patch"})

    def test_falls_back_to_passed_and_changed_tests_over_limit(self):
        # 参照するテストが上限を超えたら（多くのテストが import するモジュール）、手元では渡したものと変えたテストだけ
        (self.repo / "apps/foo/calc.py").write_text("def add(a, b):\n    return a + b\n")
        (self.repo / "apps/foo/tests/test_other.py").write_text("from apps.foo.other import X\nY = 2\n")
        sh("git", "commit", "-q", "-am", "直す", cwd=self.repo)
        labels = self.run_checks("apps.foo.tests.test_calc", limit=2)
        self.assertEqual(labels, {"apps.foo.tests.test_calc", "apps.foo.tests.test_other"})
        self.assertIn("上限 2 を超えた", self.output)

    def test_runs_all_importers_within_limit(self):
        (self.repo / "apps/foo/calc.py").write_text("def add(a, b):\n    return a + b\n")
        sh("git", "commit", "-q", "-am", "直す", cwd=self.repo)
        self.assertEqual(len(self.run_checks(limit=3)), 3)

    def test_runs_tests_that_use_changed_test_support(self):
        (self.repo / "apps/foo/tests/calc_test_support.py").write_text("def make():\n    return 2\n")
        sh("git", "commit", "-q", "-am", "部品を変える", cwd=self.repo)
        self.assertEqual(self.run_checks(), {"apps.bar.tests.test_uses_support"})

    def test_adds_changed_tests_and_passed_modules_once(self):
        (self.repo / "apps/foo/tests/test_other.py").write_text("from apps.foo.other import X\nY = 2\n")
        sh("git", "commit", "-q", "-am", "テストを足す", cwd=self.repo)
        labels = self.run_checks("apps.foo.tests.test_other", "apps.foo.tests.test_calc")
        self.assertEqual(labels, {"apps.foo.tests.test_other", "apps.foo.tests.test_calc"})


class CiWaitTest(FactoryCase):
    """human-review の PR の CI が通るまで、レビューページに進まないこと。落ちたら作り直しへ戻ること。"""

    def setUp(self):
        super().setUp()
        self.gh = Path(self.tmp.name) / "fake-gh"
        self.gh.mkdir()
        executable(self.gh / "gh", FAKE_GH)
        self.env["PATH"] = f"{self.gh}{os.pathsep}{self.env['PATH']}"
        self.env["FAKE_GH_DIR"] = str(self.gh)
        self.env["FACTORY_CI_POLL_SEC"] = "0"
        self.env["FACTORY_CI_SETTLE_SEC"] = "0"
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.job("task", JOB_ID, "calc", "build")
        self.assertEqual(r.returncode, 0, r.stderr)
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["stage"] = "human-review"
        job["tasks"]["calc"]["stage"] = "done"
        job["tasks"]["calc"]["pr"] = PR
        path.write_text(json.dumps(job))
        self.restamp()

    def set_checks_json(self, *buckets, others=()):
        """単体テストのチェック（パックの ci_checks に当たる名前）と、others の (名前, bucket) のほかのチェック。"""
        checks = [{"name": f"Unit Test shard for develop ({i})", "bucket": b, "link": f"https://ci/{i}"} for i, b in enumerate(buckets)]
        checks += [{"name": n, "bucket": b, "link": f"https://ci/{n}"} for n, b in others]
        (self.gh / "checks.json").write_text(json.dumps(checks))

    def test_next_waits_for_ci_before_review_page(self):
        out = self.job("next", JOB_ID).stdout
        self.assertIn(f"ci  # factory/bin/job ci {JOB_ID}", out)
        self.assertNotIn("review-page", out)

    def test_passing_ci_unlocks_review_page(self):
        self.set_checks_json("pass", "skipping")
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.state()["ci"]["failed"], {})
        out = self.job("next", JOB_ID).stdout
        self.assertNotIn("ci  #", out)
        self.assertIn("review-page calc", out)
        self.assertFalse((self.work / "job" / "ci.running").exists())

    def test_watches_only_unit_test_checks(self):
        # TASK-6674 の形: feature 環境の DB を向ける一時コミットで validate-db-connection が落ちる。変更とは関係ない
        self.set_checks_json("pass", others=[("validate-db-connection", "fail"), ("Type Check by Based Pyright", "pending")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.state()["ci"]["failed"], {})
        calls = (self.gh / "calls.log").read_text().splitlines()
        self.assertFalse(any("--required" in c for c in calls))  # 必須かどうかでなく、名前で選ぶ

    def test_falls_back_to_required_checks_without_ci_checks(self):
        packs = self.packs_without_ci_checks()
        self.env["FACTORY_PRODUCTS"] = str(packs)
        (self.gh / "no-required").write_text("")
        self.set_checks_json(others=[("validate-db-connection", "fail")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)  # 設定が無ければ全部を見る
        calls = (self.gh / "calls.log").read_text().splitlines()
        self.assertTrue(any("--required" in c for c in calls))
        self.assertTrue(any("--required" not in c for c in calls))

    def packs_without_ci_checks(self, name="packs"):
        import shutil
        src = Path(self.env.get("FACTORY_PRODUCTS") or ROOT / "products")
        dst = Path(self.tmp.name) / name
        shutil.copytree(src, dst)
        path = dst / "sample-product" / "product.json"
        data = json.loads(path.read_text())
        for repo in data["repos"].values():
            repo.pop("ci_checks", None)
        path.write_text(json.dumps(data, ensure_ascii=False))
        return dst

    # ---- 見ていないチェック（#438） ----

    def test_openapi_failure_only_in_dispatched_run_is_not_a_pass(self):
        # 積んだ PR で手で起動した実行の openapi だけが落ちた。PR のチェックの一覧には出ない
        self.set_checks_json(others=[("gitleaks", "pass")])
        self.to_release_base([("Unit Test shard for develop (0)", "success"), ("Unit Test for develop", "success"),
                              ("Check openapi spec generation by drf-yasg", "failure"), ("Save CI success state", "failure")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.state()["ci"]["failed"],
                         {"calc": ["pull-request-for-develop.yaml: Check openapi spec generation by drf-yasg"]})

    def test_pass_names_checks_that_were_not_watched(self):
        self.set_checks_json("pass", others=[("Type Check by ty", "pass"), ("validate-db-connection", "fail"),
                                             ("Copy and Paste Detection by jscpd", "pending"), ("gitleaks", "pass")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        seen, unseen = r.stdout.strip().splitlines()[-2:]
        self.assertIn("見たチェック: Unit Test shard for develop (0): pass, Type Check by ty: pass", seen)
        self.assertIn("見ていないチェックで通っていないもの: validate-db-connection: fail, Copy and Paste Detection by jscpd: pending", unseen)
        self.assertNotIn("gitleaks", r.stdout)

    def test_pass_names_failed_pr_checks_when_tests_are_dispatched(self):
        self.set_checks_json(others=[("gitleaks", "fail")])
        self.to_release_base([("Unit Test shard for develop (0)", "success")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("見ていないチェックで通っていないもの: gitleaks: fail", r.stdout)

    def test_lint_and_type_failures_in_dispatched_run_do_not_rework(self):
        # 手で起動すると直前のコミットと比べるので、起点を取り込んだ直後は他人の変更で落ちる
        self.to_release_base([("Unit Test shard for develop (0)", "success"), ("Type Check by ty", "failure"),
                              ("Style Guide Check by flake8 for develop", "failure")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("通っていないもの: pull-request-for-develop.yaml: Type Check by ty: fail, "
                      "pull-request-for-develop.yaml: Style Guide Check by flake8 for develop: fail", r.stdout)

    def test_lint_failure_on_pr_check_goes_to_rework(self):
        self.set_checks_json("pass", others=[("Style Guide Check by flake8 for develop", "fail")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.state()["ci"]["failed"], {"calc": ["Style Guide Check by flake8 for develop"]})

    def test_pass_names_unwatched_jobs_of_dispatched_run(self):
        self.to_release_base([("Unit Test shard for develop (0)", "success"), ("Save CI success state", "failure")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("通っていないもの: pull-request-for-develop.yaml: Save CI success state: fail", r.stdout)

    def test_lint_pass_does_not_stand_in_for_missing_unit_tests(self):
        self.env["FACTORY_CI_GRACE_SEC"] = "0"
        self.set_checks_json(others=[("Type Check by ty", "pass")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("単体テストのチェックが 1 つも通っていない", (self.work / "job" / "feedback-1.md").read_text())

    def test_waits_for_test_check_registered_after_other_checks(self):
        # sample-board の test は、ほかの job が終わってから登録される
        self.env["FACTORY_CI_GRACE_SEC"] = "0"
        self.env["FACTORY_CI_TIMEOUT_SEC"] = "0"
        self.set_checks_json(others=[("Type Check by ty", "pass"), ("E2E", "pending")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(self.state()["stage"], "human-review")

    # ---- 積んだ PR の直し先（#445） ----

    def stack(self, lower, upper, required=("test",)):
        """calc（#42）の上に screen（#43）を積む。下の向き先は必須があり、上（ブランチ向け）には無い。"""
        self.env["FACTORY_PRODUCTS"] = str(self.packs_without_ci_checks())
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"]["screen"] = {**json.loads(json.dumps(job["tasks"]["calc"])), "base_spec": "calc", "deps": ["calc"],
                                  "pr": "https://github.com/o/backend/pull/43"}
        path.write_text(json.dumps(job))
        self.restamp()
        for num, buckets, req in ((42, lower, list(required)), (43, upper, None)):
            (self.gh / f"checks-{num}.json").write_text(json.dumps({"required": req, "checks": [
                {"name": n, "bucket": b, "link": f"https://ci/{num}/{n}"} for n, b in buckets.items()]}))

    def test_failure_shared_with_lower_pr_goes_to_lower_task(self):
        # BOARD-51/settings の形: check は両方で落ちたが、下の PR で必須なのは test だけなので、上だけが作り直しに回った
        self.stack({"test": "pass", "check": "fail"}, {"test": "pass", "check": "fail"})
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.state()["ci"]["failed"], {"calc": ["check"], "screen": ["check"]})
        self.assertEqual(self.state()["tasks"]["calc"]["stage"], "rework")
        lower, upper = (self.work / "job" / "feedback-1.md").read_text().strip().splitlines()[-2:]
        self.assertTrue(lower.endswith("https://ci/42/check"), lower)
        self.assertIn("下の calc の PR でも落ちている", upper)

    def test_gh_error_while_checking_lower_pr_is_retried(self):
        self.stack({"test": "pass", "check": "fail"}, {"test": "pass", "check": "fail"})
        self.env["FACTORY_PRODUCTS"] = str(self.packs_without_ci_checks("packs-flaky"))
        self.assertEqual(self.job("ci", JOB_ID).returncode, 1)
        lower = [c for c in (self.gh / "calls.log").read_text().splitlines() if c.startswith("pr checks 42 ")]
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["stage"] = "human-review"
        for t in job["tasks"].values():
            t["stage"] = "done"
        path.write_text(json.dumps(job))
        self.restamp()
        (self.gh / "flaky-42").write_text(str(len(lower) - 2))  # 最後に下を見るとき（全部と必須の 2 回）に失敗させる
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse((self.gh / "flaky-42").exists())
        self.assertEqual(self.state()["ci"]["failed"], {"calc": ["check"], "screen": ["check"]})

    def test_failure_only_in_upper_pr_stays_with_upper_task(self):
        self.stack({"test": "pass", "check": "pass", "mutation": "fail"}, {"test": "pass", "check": "fail"})
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.state()["ci"]["failed"], {"screen": ["check"]})
        self.assertEqual(self.state()["tasks"]["calc"]["stage"], "done")

    def test_failing_ci_sends_task_back_with_feedback(self):
        self.set_checks_json("pass", "fail")
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        job = self.state()
        self.assertEqual(job["stage"], "building")
        self.assertEqual(job["tasks"]["calc"]["stage"], "rework")
        feedback = (self.work / "job" / "feedback-1.md").read_text()
        self.assertIn("Unit Test shard for develop (1) https://ci/1", feedback)
        self.assertNotIn("(0)", feedback)

    def test_stops_after_rework_limit(self):
        self.set_checks_json("fail")
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["ci_rework"] = 2
        path.write_text(json.dumps(job))
        self.restamp()
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("advance needs-human", r.stdout)
        self.assertEqual(self.state()["stage"], "human-review")
        out = self.job("next", JOB_ID).stdout
        self.assertIn("advance needs-human", out)
        self.assertNotIn("\nci ", "\n" + out)

    def test_done_waits_for_ci_unless_a_person_gives_a_reason(self):
        self.set_checks_json("fail")
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("CI がまだ通っていない", r.stderr)
        r = self.job("advance", JOB_ID, "done", input="起点でも落ちる既存の失敗")
        self.assertNotIn("CI がまだ通っていない", r.stderr)

    def test_waits_while_no_checks_are_registered(self):
        # push の直後はチェックがまだ無い。猶予のあいだは通過にしない
        self.env["FACTORY_CI_TIMEOUT_SEC"] = "0"
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("ci", self.state())

    def test_no_unit_test_checks_after_grace_fails(self):
        # 単体テストが流れていないのに通過にしない
        self.env["FACTORY_CI_GRACE_SEC"] = "0"
        self.set_checks_json(others=[("gitleaks", "pass")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("単体テストのチェックが 1 つも通っていない", (self.work / "job" / "feedback-1.md").read_text())

    def test_waits_until_checks_settle(self):
        # 準備の job が終わった直後は、テストの job がまだ登録されていない。終わったように見えてもすぐ結果にしない
        self.env["FACTORY_CI_SETTLE_SEC"] = "3600"
        self.env["FACTORY_CI_TIMEOUT_SEC"] = "0"
        self.set_checks_json("pass")
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("ci", self.state())

    def test_gh_errors_stop_without_rework(self):
        (self.gh / "gh-error").write_text("")
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("gh でチェックを取れない", r.stdout)
        self.assertEqual(self.state()["stage"], "human-review")

    def to_release_base(self, run_jobs=None, status="completed"):
        """PR の向き先を、テストの CI が自動で動かない release ブランチにする。run_jobs を渡すと、head のコミットで手で起動した実行がある。"""
        (self.gh / "pr.json").write_text(json.dumps(
            {"baseRefName": "release/TASK-9001", "headRefName": "release/TASK-9002", "headRefOid": "abc123"}))
        if run_jobs is not None:
            (self.gh / "runs.json").write_text(json.dumps([{"databaseId": 7, "headSha": "abc123"}]))
            (self.gh / "run.json").write_text(json.dumps({"status": status, "url": "https://ci/run/7", "jobs": [
                {"name": name, "status": "completed", "conclusion": c, "url": f"https://ci/job/{name}"} for name, c in run_jobs]}))

    def test_dispatches_unit_test_ci_for_release_base(self):
        self.set_checks_json("pass")
        self.to_release_base()
        self.env["FACTORY_CI_TIMEOUT_SEC"] = "0"
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)  # 起動した実行を待っている間に時間切れ
        calls = (self.gh / "calls.log").read_text().splitlines()
        dispatches = [c for c in calls if c.startswith("workflow run")]
        self.assertEqual(dispatches, ["workflow run pull-request-for-develop.yaml -R o/backend "
                                      "--ref release/TASK-9002 -f base_branch=develop"])

    def test_waits_for_dispatched_run_and_passes(self):
        self.set_checks_json(others=[("validate-db-connection", "fail")])  # PR のチェックは見ない
        # PR の文脈が要る job（Save CI success state）は手で起動すると落ちるが、テストの job ではないので見ない
        self.to_release_base([("Unit Test shard for develop (0)", "success"), ("Save CI success state", "failure")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = (self.gh / "calls.log").read_text()
        self.assertNotIn("workflow run", calls)  # head のコミットの実行が既にあるので起動しない

    def test_failing_dispatched_run_sends_task_back(self):
        self.set_checks_json("pass")
        self.to_release_base([("Unit Test shard for develop (3)", "failure"), ("Unit Test shard for develop (0)", "success")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        feedback = (self.work / "job" / "feedback-1.md").read_text()
        self.assertIn("pull-request-for-develop.yaml: Unit Test shard for develop (3) https://ci/job/", feedback)
        self.assertNotIn("(0)", feedback)

    def test_dispatched_run_without_tests_fails(self):
        # 準備の job が落ちるとテストの job は飛ばされる。テストが流れていないので通さない
        self.set_checks_json("pass")
        self.to_release_base([("Prepare categorized test files and venv cache", "failure"),
                              ("Unit Test shard for develop (0)", "skipped")])
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        feedback = (self.work / "job" / "feedback-1.md").read_text()
        self.assertIn("Prepare categorized test files and venv cache", feedback)
        self.assertIn("テストの job が 1 つも通っていない", feedback)

    def test_does_not_dispatch_when_base_runs_ci(self):
        self.set_checks_json("pass")
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = (self.gh / "calls.log").read_text()
        self.assertNotIn("run list", calls)
        self.assertNotIn("workflow run", calls)

    def test_times_out_while_pending(self):
        self.set_checks_json("pending")
        self.env["FACTORY_CI_TIMEOUT_SEC"] = "0"
        r = self.job("ci", JOB_ID)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("終わらない", r.stdout)
        self.assertFalse((self.work / "job" / "ci.running").exists())


if __name__ == "__main__":
    unittest.main()
