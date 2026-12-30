"""タスク種別（feature / bugfix / refactor）のテスト。設計: notes/harness/design-docs/factory/task-kinds.md

実行: PYTHONPATH=factory/tests python3 -m unittest factory/tests/test_kinds.py
"""

import json
import shutil
import textwrap
import unittest
from pathlib import Path

from test_factory import JOB_ID, PLAN, WORKSPACE, FactoryCase, pr_md, sh
from test_parallel import FAKE_WT

KIND_PLAN = PLAN.replace("## リスク", "## 種別\n\n{kind}\n\n## リスク")

BUGFIX_SECTIONS = textwrap.dedent("""\

    ## 不具合

    - 再現手順: 1. 1 と 2 を足す
    - 期待: 3
    - 実際: 例外
    - 原因（見立て）: apps/foo/calc.py が無い
    - 画面で再現: いいえ

    ## 回帰の範囲

    | 振る舞い | 守るテスト |
    |---|---|
    | 引き算は変わらない | `apps/foo/tests/test_sub.py` |

    E2E: {e2e}
    """)

REFACTOR_PLAN = textwrap.dedent("""\
    # plan-be: sample

    ## 種別

    refactor

    ## 不変条件

    - add の戻り値は変わらない

    ## 外部前提の確認

    | 前提 | 確かめた場所 | 結果 |
    |---|---|---|
    | なし | 既存の関数の整理（apps/foo/calc.py:1） | — |

    ## リスク

    low

    ## 影響面

    none

    ## 回帰の範囲

    | 振る舞い | 守るテスト |
    |---|---|
    | add の戻り値 | {guard} |

    ## タスク分割

    | タスク | リポ | ブランチ | 起点 | 依存 | 担当パス | AC | テストチケット |
    |---|---|---|---|---|---|---|---|
    | calc | backend | release/TASK-9002 | origin/master | {deps} | apps/foo/* | — | TASK-9100 |
    """)

# 起点（calc.py が無い）でテストが落ちる checks。lint を飛ばすとき（起点との比較）もテストを流す
CHECKS_NEEDS_CALC = "#!/bin/sh\n[ -f apps/foo/calc.py ] || { echo 'テストが落ちた' >&2; exit 1; }\necho \"checks ok scope=$FACTORY_TEST_SCOPE\"\n"
TEST_CALC = "class CalcTest:\n    def test_add(self):\n        pass\n"
# いつでも通る checks（範囲を記録する）
CHECKS_SCOPE = "#!/bin/sh\necho \"scope=$FACTORY_TEST_SCOPE skip=${FACTORY_SKIP_LINT:-0}\" >> \"$(dirname \"$0\")/scope.log\"\n"


class KindCase(FactoryCase):
    def write_bugfix(self, e2e="なし", screen="いいえ"):
        (self.work / "plan-be.md").write_text(
            KIND_PLAN.format(kind="bugfix", task="calc", owned="apps/foo/*")
            + BUGFIX_SECTIONS.format(e2e=e2e).replace("画面で再現: いいえ", f"画面で再現: {screen}"))

    def write_refactor(self, guard="`apps/foo/tests/test_calc.py`", deps="—", extra=""):
        (self.work / "plan-be.md").write_text(REFACTOR_PLAN.format(guard=guard, deps=deps) + extra)

    def create(self):
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.state()

    def to_gate(self):
        r = self.job("task", JOB_ID, "calc", "build")
        self.assertEqual(r.returncode, 0, r.stderr)

    def next_lines(self):
        return self.job("next", JOB_ID).stdout


class DesignGateTest(KindCase):
    def test_kind_defaults_to_feature(self):
        self.write_plan()
        self.assertEqual(self.create()["kind"], "feature")
        self.assertIn("feature", self.job("status", JOB_ID).stdout)

    def test_refuses_unknown_kind(self):
        (self.work / "plan-be.md").write_text(KIND_PLAN.format(kind="hotfix", task="calc", owned="apps/foo/*"))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("種別", r.stderr)

    def test_bugfix_requires_its_sections(self):
        (self.work / "plan-be.md").write_text(KIND_PLAN.format(kind="bugfix", task="calc", owned="apps/foo/*"))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("不具合", r.stderr)
        self.assertIn("回帰の範囲", r.stderr)
        self.assertIn("E2E:", r.stderr)

    def test_bugfix_requires_screen_line(self):
        self.write_bugfix()
        plan = (self.work / "plan-be.md").read_text().replace("- 画面で再現: いいえ\n", "")
        (self.work / "plan-be.md").write_text(plan)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("画面で再現", r.stderr)

    def test_bugfix_refuses_missing_e2e_scenario(self):
        self.write_bugfix(e2e="tests/sample-product/none.spec.ts")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("E2E のシナリオが無い", r.stderr)

    def test_bugfix_records_kind_and_e2e(self):
        scen = self.root / "repos" / "playwright" / "tests" / "sample-product" / "calc.spec.ts"
        scen.parent.mkdir(parents=True)
        scen.write_text("")
        self.write_bugfix(e2e="tests/sample-product/calc.spec.ts")
        job = self.create()
        self.assertEqual((job["kind"], job["e2e"], job["repro_on_screen"]),
                         ("bugfix", ["tests/sample-product/calc.spec.ts"], False))

    def test_refactor_needs_no_ac(self):
        self.write_refactor()
        job = self.create()
        self.assertEqual(job["kind"], "refactor")
        self.assertEqual(job["tasks"]["calc"]["ac"], [])
        self.assertNotIn("ux", job["reviewers"])

    def test_refactor_refuses_unguarded_behavior(self):
        self.write_refactor(guard="なし")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("守るテストが空", r.stderr)

    def test_refactor_characterization_task_must_come_first(self):
        extra = "| pin | backend | release/TASK-9003 | origin/master | — | apps/foo/tests/* | — | TASK-9100 |\n"
        self.write_refactor(guard="task: pin", extra=extra)
        plan = (self.work / "plan-be.md").read_text().replace("apps/foo/* | — | TASK-9100", "apps/foo/calc.py | — | TASK-9100")
        (self.work / "plan-be.md").write_text(plan)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("特性テストのタスク pin", r.stderr)
        # 依存に入れれば通る
        (self.work / "plan-be.md").write_text(plan.replace("| calc | backend | release/TASK-9002 | origin/master | — |",
                                                           "| calc | backend | release/TASK-9002 | origin/master | pin |"))
        self.create()

    def test_mixed_kinds_refused(self):
        self.write_refactor()
        (self.work / "plan-fe.md").write_text("## 種別\n\nfeature\n")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("食い違う", r.stderr)


class ProfileTest(KindCase):
    def test_brief_tells_kind_and_scope(self):
        self.write_bugfix()
        self.create()
        self.to_gate()
        out = self.job("brief", JOB_ID, "calc").stdout
        self.assertIn("Kind: bugfix", out)
        self.assertIn("Test scope: importers", out)
        self.assertIn("Baseline: 再現テストだけのコミット", out)

    def test_refactor_rounds_and_flags(self):
        self.write_refactor()
        self.create()
        self.to_gate()
        out = self.job("brief", JOB_ID, "calc").stdout
        self.assertIn("Red first: no", out)
        self.assertIn("Freeze tests: yes", out)
        self.assertIn("予算 1/2", self.job("status", JOB_ID).stdout)

    def test_bugfix_skips_approver_unless_high_risk(self):
        self.write_bugfix()
        self.set_checks(CHECKS_NEEDS_CALC)
        self.create()
        self.to_gate()
        self.commit({"apps/foo/tests/__init__.py": "", "apps/foo/tests/test_calc.py": TEST_CALC}, "再現テスト")
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n"}, "直す")
        self.write_build()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"), ("gate-integration",)):
            self.assertEqual(self.job(*args).returncode, 0)
        self.assertIn("advance reviewing", self.next_lines())  # 画面で再現しない・E2E なし → 受け入れテストなし
        self.assertEqual(self.job("advance", JOB_ID, "reviewing").returncode, 0)
        self.write_review("VERDICT: PASS")
        self.assertIn("advance human-review", self.next_lines())


class GateTest(KindCase):
    def test_bugfix_repro_test_must_fail_before_fix(self):
        self.write_bugfix()
        self.set_checks(CHECKS_NEEDS_CALC)
        self.create()
        self.to_gate()
        # 再現テストのコミットの時点で、もう直っている（calc.py がある）→ 再現できていない
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n", "apps/foo/tests/__init__.py": "",
                     "apps/foo/tests/test_calc.py": TEST_CALC}, "まとめて")
        self.write_build()
        self.job("task", JOB_ID, "calc", "gate")
        r = self.gate()
        self.assertEqual(r.returncode, 1)
        self.assertIn("テストだけのコミット", r.stdout)

    def test_bugfix_passes_when_repro_fails_first(self):
        self.write_bugfix()
        self.set_checks(CHECKS_NEEDS_CALC)
        self.create()
        self.to_gate()
        self.commit({"apps/foo/tests/__init__.py": "", "apps/foo/tests/test_calc.py": TEST_CALC}, "再現テスト")
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n"}, "直す")
        self.write_build()
        self.job("task", JOB_ID, "calc", "gate")
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout)
        checks = (self.work / "job" / "tasks" / "calc" / "round-1" / "checks.md").read_text()
        self.assertIn("## 起点との比較", checks)
        self.assertIn("範囲 importers", checks)
        self.assertEqual(sh("git", "branch", "--show-current", cwd=self.wt()).stdout.strip(), "release/TASK-9002")

    def seed_test(self):
        """起点に既存のテストを置く（refactor が守るもの）。"""
        (self.backend / "apps" / "foo" / "tests").mkdir()
        (self.backend / "apps" / "foo" / "tests" / "test_calc.py").write_text("x = 1\n")
        (self.backend / "apps" / "foo" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        sh("git", "add", ".", cwd=self.backend)
        sh("git", "commit", "-q", "-m", "seed", cwd=self.backend)
        sh("git", "push", "-q", "origin", "master", cwd=self.backend)

    def refactor_build(self, files, changes=""):
        self.write_refactor()
        self.create()
        self.to_gate()
        self.commit(files, "整理")
        d = self.work / "job" / "tasks" / "calc"
        (d / "build.md").write_text("STATUS: READY\n\n## Summary\n- 整理した\n" + changes)
        (d / "pr.md").write_text(pr_md("TASK-9002", "整理"))
        self.job("task", JOB_ID, "calc", "gate")
        return self.gate()

    def test_refactor_refuses_changing_existing_tests(self):
        self.seed_test()
        r = self.refactor_build({"apps/foo/tests/test_calc.py": "x = 2\n"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("既存のテストを変えている", r.stdout)

    def test_refactor_allows_listed_test_change_and_new_tests(self):
        self.seed_test()
        self.set_checks(CHECKS_SCOPE)
        r = self.refactor_build({"apps/foo/tests/test_calc.py": "x = 2\n", "apps/foo/tests/test_more.py": "y = 1\n"},
                                "\n## テストの変更\n- apps/foo/tests/test_calc.py: import の付け替え\n")
        self.assertEqual(r.returncode, 0, r.stdout)
        log = (self.checks / "scope.log").read_text()
        self.assertIn("scope=importers skip=1", log)  # 起点との比較（lint なし）
        self.assertIn("scope=importers skip=0", log)  # 本番の checks

    def test_gate_refuses_added_skip_in_tests(self):
        # #297: テストのファイルに足した skip・only は、種別を問わず FAIL
        self.seed_test()
        added = "\n".join(["describe.only('x')", "@pytest.mark.skip", "xit('y')", ""])
        r = self.refactor_build({"apps/foo/tests/test_more.py": added}, "")
        self.assertEqual(r.returncode, 1)
        self.assertIn("テストを skip・only・xfail にしている: 3 件", r.stdout)

    def test_gate_ignores_skip_in_prod_code_and_existing_skip(self):
        (self.backend / "apps" / "foo" / "tests").mkdir()
        (self.backend / "apps" / "foo" / "tests" / "test_calc.py").write_text("@pytest.mark.skip\nx = 1\n")
        (self.backend / "apps" / "foo" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        sh("git", "add", ".", cwd=self.backend)
        sh("git", "commit", "-q", "-m", "seed", cwd=self.backend)
        sh("git", "push", "-q", "origin", "master", cwd=self.backend)
        self.set_checks(CHECKS_SCOPE)
        r = self.refactor_build({"apps/foo/calc.py": "# it.skip(\ndef add(a, b):\n    return a + b\n"},
                                "")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_refactor_base_must_be_green(self):
        # 起点に calc.py が無い（起点でテストが落ちる）
        self.set_checks(CHECKS_NEEDS_CALC)
        r = self.refactor_build({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("起点でもテストが落ちる", r.stdout)


FAKE_E2E = """#!/bin/sh
# regression-e2e アダプタの代わり: FAIL_SCENARIO に挙げたものを落とす
env_md=$1; out=$2; shift 2
mkdir -p "$out"
status=0
for s in "$@"; do
  if [ "$s" = "${FAIL_SCENARIO:-}" ]; then echo "failed=$s"; status=1; fi
done
exit $status
"""


class RegressionTest(KindCase):
    """bugfix の回帰の E2E（パックを写して、E2E のアダプタと画面に足すリポを差し替える）。"""

    def setUp(self):
        super().setUp()
        products = self.root / "products"
        shutil.copytree(WORKSPACE / "products" / "sample-product", products / "sample-product")
        pj = products / "sample-product" / "product.json"
        data = json.loads(pj.read_text())
        data["adapters"]["regression-e2e"] = "adapters/fake-e2e.sh"
        data["e2e"]["repos"] = {}  # job の backend だけで画面を起動する
        pj.write_text(json.dumps(data, ensure_ascii=False))
        (products / "sample-product" / "adapters" / "fake-e2e.sh").write_text(FAKE_E2E)
        bin_dir = self.root / "fakebin"
        bin_dir.mkdir()
        (bin_dir / "wt.sh").write_text(FAKE_WT)
        (bin_dir / "wt.sh").chmod(0o755)
        self.slots = self.root / "slots.tsv"
        self.env.update({"FACTORY_PRODUCTS": str(products), "FACTORY_WT": str(bin_dir / "wt.sh"),
                         "FACTORY_WT_SLOTS": str(self.slots)})
        scen = self.root / "repos" / "playwright" / "tests" / "calc.spec.ts"
        scen.parent.mkdir(parents=True)
        scen.write_text("")
        self.set_checks(CHECKS_NEEDS_CALC)

    def to_accepting(self):
        self.write_bugfix(e2e="tests/calc.spec.ts")
        self.create()
        self.to_gate()
        self.commit({"apps/foo/tests/__init__.py": "", "apps/foo/tests/test_calc.py": TEST_CALC}, "再現テスト")
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n"}, "直す")
        self.write_build()
        self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(self.gate().returncode, 0)
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"), ("gate-integration",)):
            r = self.job(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("advance accepting", self.next_lines())  # BE だけでも E2E があれば画面を起動する
        r = self.job("advance", JOB_ID, "accepting")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("env up", self.next_lines())
        r = self.job("env", JOB_ID, "up")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("regress", self.next_lines())

    def regress(self, fail=None):
        env = {**self.env, **({"FAIL_SCENARIO": fail} if fail else {})}
        return sh("python3", str(WORKSPACE / "factory" / "bin" / "gate"), JOB_ID, "--regression", env=env, check=False)

    def test_pass_goes_to_reviewing(self):
        self.to_accepting()
        r = self.regress()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("env down", self.next_lines())
        self.job("env", JOB_ID, "down")
        self.assertIn("advance reviewing", self.next_lines())
        r = self.job("advance", JOB_ID, "reviewing")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_fail_goes_to_needs_human(self):
        self.to_accepting()
        r = self.regress(fail="tests/calc.spec.ts")
        self.assertEqual(r.returncode, 1)
        md = (self.work / "job" / "acceptance" / "round-1" / "regression.md").read_text()
        self.assertTrue(md.startswith("REGRESS: FAIL"))
        self.assertIn("落ちた: tests/calc.spec.ts", md)
        self.job("env", JOB_ID, "down")
        self.assertIn("advance needs-human", self.next_lines())
        self.assertEqual(self.job("advance", JOB_ID, "reviewing").returncode, 1)


class EnvDestroyTest(KindCase):
    """画面を使わない job（BE だけの bugfix）でも、統合ブランチの画面は done・cleanup で必ず片付ける。"""

    def setUp(self):
        super().setUp()
        self.set_checks(CHECKS_NEEDS_CALC)

    def to_human_review(self):
        self.write_bugfix()
        self.create()
        self.to_gate()
        self.commit({"apps/foo/tests/__init__.py": "", "apps/foo/tests/test_calc.py": TEST_CALC}, "再現テスト")
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n"}, "直す")
        self.write_build()
        self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(self.gate().returncode, 0)
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"), ("gate-integration",),
                     ("advance", JOB_ID, "reviewing")):
            r = self.job(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.write_review("VERDICT: PASS")
        self.assertEqual(self.job("advance", JOB_ID, "human-review").returncode, 0)

    def destroys(self):
        log = Path(self.env["FACTORY_WT_SLOTS"] + ".log")
        return [l for l in log.read_text().splitlines() if l.startswith("destroy")] if log.exists() else []

    def test_done_destroys_screen_of_a_no_screen_job(self):
        self.to_human_review()
        self.finish_steps()
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 0)
        self.assertIn(f"destroy {self.state()['integration']['branch']} --product sample-product", self.destroys())

    def test_cleanup_destroys_screen_of_a_no_screen_job(self):
        self.to_human_review()
        self.finish_steps()
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 0)
        Path(self.env["FACTORY_WT_SLOTS"] + ".log").unlink()
        env = {k: v for k, v in self.env.items() if k != "FACTORY_DRY_REMOTE"}
        r = sh("python3", str(WORKSPACE / "factory" / "bin" / "job"), "cleanup", JOB_ID, env=env, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"destroy {self.state()['integration']['branch']} --product sample-product", self.destroys())


class CommentsReviewerTest(KindCase):
    """コメントのレビュアー（comments）は、影響面に関わらず種別のプロファイル（add_reviewers）で足す。"""

    def test_every_kind_routes_comments_reviewer(self):
        for kind, write in (("feature", self.write_plan), ("bugfix", self.write_bugfix), ("refactor", self.write_refactor)):
            with self.subTest(kind=kind):
                shutil.rmtree(self.work / "job", ignore_errors=True)
                write()
                job = self.create()
                self.assertEqual(job["kind"], kind)
                self.assertEqual(job["reviewers"].get("comments"), "sonnet")

    def test_drop_reviewers_wins_over_add_reviewers(self):
        self.write_refactor()
        products = self.pack_with_kinds({"refactor": {"drop_reviewers": ["ux", "comments"]}})
        self.env["FACTORY_PRODUCTS"] = str(products)
        self.assertNotIn("comments", self.create()["reviewers"])

    def test_pack_turns_off_comments_reviewer_with_null_model(self):
        self.write_plan()
        products = self.pack_with_kinds({"feature": {"add_reviewers": {"comments": None}}})
        self.env["FACTORY_PRODUCTS"] = str(products)
        job = self.create()
        self.assertNotIn("comments", job["reviewers"])
        self.assertIn("code", job["reviewers"])

    def pack_with_kinds(self, kinds):
        products = self.root / "products"
        shutil.copytree(WORKSPACE / "products" / "sample-product", products / "sample-product")
        pj = products / "sample-product" / "product.json"
        data = json.loads(pj.read_text())
        data["kinds"] = kinds
        pj.write_text(json.dumps(data, ensure_ascii=False))
        return products


if __name__ == "__main__":
    unittest.main()
