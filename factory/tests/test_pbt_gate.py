"""gate のプロパティベーステスト（PBT）の検査のテスト。

パックの pbt_surfaces（SAMPLE は money）に当たる job で、本番コードを変えたタスクに、PBT か build.md の「## PBT」
（書かない理由）を求める。ライブラリがリポの依存に無ければ求めない。例の固定はルールの forbid が止める。
"""

from factory.tests.test_factory import JOB_ID, FactoryCase, PLAN, sh

TEST_PLAIN = "class CalcTest:\n    def test_add(self):\n        pass\n"
TEST_PBT = ("from hypothesis import given, settings\n\nclass CalcTest:\n"
            "    @settings(derandomize=True, deadline=None, max_examples=100)\n"
            "    @given(st.integers())\n    def test_add(self, a):\n        pass\n")

TEST_MARKER = ("import random\n\nclass CalcTest:\n    def test_add(self):\n"
               "        \"\"\"不変条件: 対象のときだけ差額は翌月分のサンプル金額\"\"\"\n"
               "        rng = random.Random(20261212)\n"
               "        for offset in [0, 1, 20, 21] + [rng.randint(0, 75) for _ in range(50)]:\n            pass\n")


class PbtGateTest(FactoryCase):
    def seed_deps(self, body):
        (self.backend / "pyproject.toml").write_text(body)
        sh("git", "add", ".", cwd=self.backend)
        sh("git", "commit", "-q", "-m", "deps", cwd=self.backend)
        sh("git", "push", "-q", "origin", "master", cwd=self.backend)

    def build(self, test_body, surfaces="money", deps='[dependency-groups]\ndev = ["hypothesis==6.0"]\n', pbt_section=""):
        self.seed_deps(deps)
        (self.work / "plan-be.md").write_text(
            PLAN.format(task="calc", owned="apps/foo/*").replace("## 影響面\n\nnone", f"## 影響面\n\n{surfaces}"))
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.commit({"apps/foo/tests/__init__.py": "", "apps/foo/tests/test_calc.py": test_body}, "テストを足す")
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n"}, "足し算を足す")
        self.write_build()
        if pbt_section:
            build_md = self.work / "job" / "tasks" / "calc" / "build.md"
            build_md.write_text(build_md.read_text() + f"\n## PBT\n{pbt_section}\n")
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        return self.gate()

    def checks_md(self):
        return next((self.work / "job" / "tasks" / "calc").glob("round-*/checks.md")).read_text()

    def test_money_without_pbt_or_reason_fails(self):
        r = self.build(TEST_PLAIN)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("プロパティベーステストも build.md の「## PBT」（書かない理由）も無い", r.stdout)

    def test_reason_in_build_md_passes(self):
        r = self.build(TEST_PLAIN, pbt_section="- 入力が 3 通りで、例のテストで尽くせる")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("PBT を書かない理由", self.checks_md())

    def test_pbt_with_fixed_examples_passes(self):
        r = self.build(TEST_PBT)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("PBT を足した", self.checks_md())

    def test_settings_without_derandomize_is_forbidden(self):
        r = self.build(TEST_PBT.replace("derandomize=True, ", ""))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("禁止パターンに当たる", r.stdout)
        self.assertIn("derandomize=True を入れて例を固定する", self.checks_md())

    def test_without_library_still_required_and_marker_passes(self):
        no_lib = '[dependency-groups]\ndev = ["coverage"]\n'
        r = self.build(TEST_PLAIN, deps=no_lib)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("ライブラリは依存に無いので、ライブラリなしで書く", self.checks_md())

    def test_marker_without_library_passes(self):
        r = self.build(TEST_MARKER, deps='[dependency-groups]\ndev = ["coverage"]\n')
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("不変条件: 対象のときだけ差額は翌月分のサンプル金額", self.checks_md())

    def test_library_call_without_library_in_deps_is_not_pbt(self):
        """依存に無いライブラリの呼び出し（@given）だけでは PBT と見なさない（動かないテストのため）。"""
        r = self.build(TEST_PBT, deps='[dependency-groups]\ndev = ["coverage"]\n')
        self.assertEqual(r.returncode, 1, r.stdout)

    def test_random_without_seed_is_forbidden(self):
        r = self.build(TEST_MARKER.replace("random.Random(20261212)", "random.Random()"))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("random.Random(<固定のシード>)", self.checks_md())

    def test_module_random_is_forbidden(self):
        r = self.build(TEST_MARKER.replace("rng.randint(0, 75)", "random.randint(0, 75)"))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("random.Random(<固定のシード>)", self.checks_md())

    def test_not_required_for_other_surfaces(self):
        r = self.build(TEST_PLAIN, surfaces="ui")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("対象外（影響面", self.checks_md())


class PbtConfigTest(FactoryCase):
    def test_broken_pbt_config_is_refused_when_loading_the_pack(self):
        import json
        from pathlib import Path
        from factory.lib import product as P
        from factory.tests.test_factory import WORKSPACE
        data = json.loads((WORKSPACE / "products/sample-product/product.json").read_text())
        data["repos"]["backend"]["pbt"] = {"patterns": ["@given\\("]}
        with self.assertRaisesRegex(ValueError, "repos.backend.pbt は"):
            P.Product(Path("/x"), data)
        data["repos"]["backend"]["pbt"] = {"patterns": ["(("], "requires": {"files": ["pyproject.toml"], "pattern": "x"}}
        with self.assertRaisesRegex(ValueError, "正規表現が壊れている"):
            P.Product(Path("/x"), data)
