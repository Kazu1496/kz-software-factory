"""プロダクトパックのテスト。SAMPLE 以外のパック（env アダプタ無し）でも、エンジンが同じように動くか。

実行: python3 -m unittest factory/tests/test_product.py
"""

import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from factory.lib.product import Product
from factory.lib.product import normalize_remote
from test_factory import CHECKS_NG, CHECKS_OK, GATE, JOB, SPEC_CHANGES, WORKSPACE, FactoryCase, point_origin, sh

SAMPLE_ID = "SMP-1/web-only"

SAMPLE_PRODUCT = {
    "name": "sample",
    "ticket": {"pattern": "SMP-\\d+", "design_docs": "notes/sample/design-docs"},
    "branch": {"pattern": "feature/{ticket}(-[a-z0-9-]+)?", "hint": "feature/SMP-<番号>", "bases": ["origin/master"]},
    "repos": {
        "api": {"path": "repos/backend", "remote": "example/sample-product-backend", "role": "be", "test_globs": ["*/tests/*"], "protected_paths": []},
        "web": {"path": "repos/web", "remote": "example/sample-web", "role": "fe", "test_globs": ["*.test.ts"], "protected_paths": ["package-lock.json"]},
    },
}

SAMPLE_PLAN = textwrap.dedent("""\
    # plan-fe: sample

    ## 受け入れ条件

    | AC | 受け入れ条件 |
    |---|---|
    | AC-1 | 合計が出る |

    ## 外部前提の確認

    | 前提 | 確かめた場所 | 結果 |
    |---|---|---|
    | なし | 新しい画面（src/total.ts:1） | — |

    ## リスク

    low

    ## 影響面

    ui

    ## API 契約

    なし（画面だけ）

    ## タスク分割

    | タスク | リポ | ブランチ | 起点 | 依存 | 担当パス | AC |
    |---|---|---|---|---|---|---|
    | screen | web | {branch} | origin/master | — | src/* | AC-1 |
    """)


class ProductCase(FactoryCase):
    """パックの置き場所を一時ディレクトリにし、SAMPLE のパックと sample のパックを置く。"""

    def setUp(self):
        super().setUp()
        products = self.root / "products"
        shutil.copytree(WORKSPACE / "products" / "sample-product", products / "sample-product")
        (products / "sample").mkdir()
        (products / "sample" / "product.json").write_text(json.dumps(SAMPLE_PRODUCT, ensure_ascii=False))
        self.env["FACTORY_PRODUCTS"] = str(products)
        for name in ("api", "web"):
            (self.checks / f"{name}.sh").write_text(CHECKS_OK)
        # web のリポ（origin は backend と同じ bare を使わず、別に作る）
        sh("git", "init", "-q", "--bare", "-b", "master", str(self.root / "web.git"))
        web = self.root / "repos" / "web"
        sh("git", "clone", "-q", str(self.root / "web.git"), str(web))
        point_origin(web, self.root / "web.git", "example/sample-web")
        for k, v in (("wt.basedir", ".worktrees"), ("user.email", "t@example.com"), ("user.name", "t")):
            sh("git", "config", k, v, cwd=web)
        (web / ".gitignore").write_text(".worktrees/\n")
        (web / "src").mkdir()
        (web / "src" / "index.ts").write_text("")
        sh("git", "add", ".", cwd=web)
        sh("git", "commit", "-q", "-m", "init", cwd=web)
        sh("git", "push", "-q", "origin", "master", cwd=web)
        self.sample_work = self.root / "notes" / "sample" / "design-docs" / "SMP-1" / "works" / "web-only"
        self.sample_work.mkdir(parents=True)
        (self.sample_work.parents[1] / "spec-changes.md").write_text(SPEC_CHANGES)

    def sjob(self, *args):
        return sh("python3", str(JOB), *args, env=self.env, check=False)

    def sstate(self):
        return json.loads((self.sample_work / "job" / "job.json").read_text())

    def write_sample_plan(self, branch="feature/SMP-1"):
        (self.sample_work / "plan-fe.md").write_text(SAMPLE_PLAN.format(branch=branch))


class ProductSelectionTest(ProductCase):
    def test_unknown_ticket_is_refused(self):
        r = self.sjob("create", "FOO-1/x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("合うプロダクトが無い", r.stderr)

    def test_ticket_matching_two_products_is_refused(self):
        other = dict(SAMPLE_PRODUCT, name="other")
        (self.root / "products" / "other").mkdir()
        (self.root / "products" / "other" / "product.json").write_text(json.dumps(other))
        r = self.sjob("create", SAMPLE_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("複数", r.stderr)

    def overlap_pack(self, design_docs="notes/other/design-docs"):
        """sample と同じ種別のチケット（SMP）を扱う別のプロダクト。"""
        other = json.loads(json.dumps(SAMPLE_PRODUCT))
        other["name"] = "other"
        other["ticket"]["design_docs"] = design_docs
        (self.root / "products" / "other").mkdir()
        (self.root / "products" / "other" / "product.json").write_text(json.dumps(other))

    def test_product_option_picks_the_pack(self):
        self.overlap_pack(design_docs="notes/sample/design-docs")  # work の置き場所では決まらない
        self.write_sample_plan()
        r = self.sjob("create", SAMPLE_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("--product", r.stderr)
        r = self.sjob("create", SAMPLE_ID, "--product", "other")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.sstate()["product"], "other")
        # 以後のコマンドは job.json の product で決まる
        self.assertIn("start screen", self.sjob("next", SAMPLE_ID).stdout)
        self.assertEqual(self.sjob("status").stdout.count(SAMPLE_ID), 1)

    def test_work_location_picks_the_pack(self):
        """同じ種別を扱うパックが複数でも、work を置いたパックが 1 つならそれを使う。"""
        self.overlap_pack()
        self.write_sample_plan()
        r = self.sjob("create", SAMPLE_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.sstate()["product"], "sample")

    def test_product_option_must_own_the_ticket(self):
        self.write_sample_plan()
        r = self.sjob("create", SAMPLE_ID, "--product", "sample-product")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ticket.pattern に足す", r.stderr)

    def test_unknown_product_option_is_refused(self):
        self.write_sample_plan()
        r = self.sjob("create", SAMPLE_ID, "--product", "nope")
        self.assertEqual(r.returncode, 1)
        self.assertIn("パックが無い", r.stderr)

    def test_branch_and_repo_follow_the_pack(self):
        self.write_sample_plan(branch="release/TASK-1")
        r = self.sjob("create", SAMPLE_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ブランチは feature/SMP-<番号>", r.stderr)

    def test_pack_without_remote_is_unreadable(self):
        """Generic regression contract; fixtures are fictional."""
        bad = json.loads(json.dumps(SAMPLE_PRODUCT))
        del bad["repos"]["web"]["remote"]
        (self.root / "products" / "sample" / "product.json").write_text(json.dumps(bad))
        self.write_sample_plan()
        r = self.sjob("create", SAMPLE_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("repos.web.remote", r.stderr)

    def test_create_refuses_repo_whose_origin_is_another_repo(self):
        """Generic regression contract; fixtures are fictional."""
        self.write_sample_plan()
        point_origin(self.root / "repos" / "web", self.root / "web.git", "example/sample-product-web-secondary")
        r = self.sjob("create", SAMPLE_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("example/sample-web", r.stderr)
        self.assertIn("example/sample-product-web-secondary", r.stderr)
        self.assertFalse((self.sample_work / "job" / "job.json").exists())

    def test_create_accepts_origin_in_any_url_form(self):
        """一致すれば通る（https・ssh・scp 形式・`.git` 付き・大文字小文字違い）。"""
        self.write_sample_plan()
        web = self.root / "repos" / "web"
        sh("git", "remote", "set-url", "origin", "git@github.com:Example/Sample-Web.git", cwd=web)
        sh("git", "config", f"url.{self.root / 'web.git'}.insteadOf", "git@github.com:Example/Sample-Web.git", cwd=web)
        r = self.sjob("create", SAMPLE_ID)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_normalize_remote(self):
        for url in ("https://github.com/Example/Repo.git", "git@github.com:example/repo.git", "ssh://git@github.com/example/repo"):
            self.assertEqual(normalize_remote(url), "example/repo", url)
        self.assertEqual(normalize_remote(""), "")

    def test_sample_job_records_its_product(self):
        self.write_plan()
        self.assertEqual(self.job("create", "TASK-9001/sample-work").returncode, 0)
        self.assertEqual((self.state()["product"], self.state()["ticket"]), ("sample-product", "TASK-9001"))
        self.assertEqual(self.state()["tasks"]["calc"]["test_db"], "sample_task9001_calc")


    def test_broken_pack_does_not_stop_other_products(self):
        (self.root / "products" / "broken").mkdir()
        (self.root / "products" / "broken" / "product.json").write_text("{")
        self.write_plan()
        r = self.job("create", "TASK-9001/sample-work")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("TASK-9001/sample-work", self.job("status").stdout)
        r = self.sjob("create", "FOO-1/x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("読めないパック", r.stderr)

    def test_job_records_pack_version(self):
        self.write_plan()
        self.assertEqual(self.job("create", "TASK-9001/sample-work").returncode, 0)
        self.assertEqual(set(self.state()["product_version"]), {"commit", "dirty"})

    def test_job_made_before_packs_still_works(self):
        """汎用化の前に作った job.json（task_key キーがあり、product・ticket が無い）も読める。"""
        self.write_plan()
        self.assertEqual(self.job("create", "TASK-9001/sample-work").returncode, 0)
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        for k in ("product", "product_version", "ticket"):
            job.pop(k)
        job["task_key"] = "TASK-9001"
        path.write_text(json.dumps(job, ensure_ascii=False))
        self.restamp()
        self.assertIn("start calc", self.job("next", "TASK-9001/sample-work").stdout)
        r = self.job("task", "TASK-9001/sample-work", "calc", "build")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("TASK-9001/sample-work", self.job("status").stdout)


class StandaloneBrowserPackTest(ProductCase):
    def setUp(self):
        super().setUp()
        pack = self.root / "products" / "sample"
        data = json.loads((pack / "product.json").read_text())
        data["repos"].pop("api")
        data["adapters"] = {"env": "env.sh"}
        (pack / "product.json").write_text(json.dumps(data))
        (pack / "env.sh").write_text("#!/bin/sh\nexit 0\n")

    def test_browser_only_pack_keeps_acceptance_without_backend(self):
        self.write_sample_plan()
        result = self.sjob("create", SAMPLE_ID)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(self.sstate()["accept_be"])
        self.assertIn("design-accept", self.sjob("next", SAMPLE_ID).stdout)

    def test_nonexistent_backend_is_not_silently_accepted(self):
        self.write_sample_plan()
        plan = self.sample_work / "plan-fe.md"
        plan.write_text(plan.read_text() + "\n## 受け入れテストの BE\n\norigin/master\n")
        result = self.sjob("create", SAMPLE_ID)
        self.assertEqual(result.returncode, 1)
        self.assertIn("パックに BE のリポが無い", result.stderr)


class PackWithoutEnvTest(ProductCase):
    """env アダプタの無いパック: FE だけの job を受け付け、受け入れテストを飛ばして reviewing へ進む。"""

    def to_integrated(self):
        self.write_sample_plan()
        r = self.sjob("create", SAMPLE_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.sstate()["product"], "sample")
        self.assertIsNone(self.sstate()["tasks"]["screen"]["test_db"])  # testdb の無いリポ
        self.assertNotIn("design-accept", self.sjob("next", SAMPLE_ID).stdout)
        self.assertEqual(self.sjob("task", SAMPLE_ID, "screen", "build").returncode, 0)
        wt = Path(self.sstate()["tasks"]["screen"]["worktree"])
        (wt / "src" / "total.ts").write_text("export const total = 1;\n")
        sh("git", "add", "src/total.ts", cwd=wt)
        sh("git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "合計", cwd=wt)
        d = self.sample_work / "job" / "tasks" / "screen"
        (d / "build.md").write_text("STATUS: READY\n\n## Summary\n- 合計\n")
        (d / "pr.md").write_text("# 合計\n")
        self.assertEqual(self.sjob("task", SAMPLE_ID, "screen", "gate").returncode, 0)
        r = sh("python3", str(GATE), SAMPLE_ID, "screen", env=self.env, check=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # red_first・trace_ac の無いリポ
        for args in (("task", SAMPLE_ID, "screen", "done"), ("advance", SAMPLE_ID, "integrating")):
            r = self.sjob(*args)
            self.assertEqual(r.returncode, 0, r.stderr)
        r = sh("python3", str(GATE), SAMPLE_ID, "--integration", env=self.env, check=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_fe_only_job_skips_acceptance(self):
        self.to_integrated()
        self.assertEqual(self.sstate()["integration"]["branch"], "factory/SMP-1-web-only")
        self.assertIn("advance reviewing", self.sjob("next", SAMPLE_ID).stdout)
        r = self.sjob("advance", SAMPLE_ID, "accepting")
        self.assertEqual(r.returncode, 1)
        self.assertIn("受け入れテストを流さない job", r.stderr)
        self.assertEqual(self.sjob("advance", SAMPLE_ID, "reviewing").returncode, 0)

    def test_job_is_listed_with_other_products(self):
        self.write_plan()
        self.assertEqual(self.job("create", "TASK-9001/sample-work").returncode, 0)
        self.write_sample_plan()
        self.assertEqual(self.sjob("create", SAMPLE_ID).returncode, 0)
        out = self.sjob("status").stdout
        self.assertIn("TASK-9001/sample-work", out)
        self.assertIn(SAMPLE_ID, out)


SETUP_OK = textwrap.dedent("""\
    #!/bin/sh
    # 準備: git の追跡外のファイルを置き、呼ばれた回数と元のクローンを残す
    set -eu
    mkdir -p .prep
    printf '*\\n' > .prep/.gitignore
    echo "$FACTORY_MAIN_CHECKOUT" >> .prep/calls
    """)


class WorktreeSetupTest(ProductCase):
    """Generic regression contract; fixtures are fictional."""

    def use_setup(self, body):
        pack = self.root / "products" / "sample"
        (pack / "setup").mkdir(exist_ok=True)
        (pack / "setup" / "web.sh").write_text(body)
        data = json.loads(json.dumps(SAMPLE_PRODUCT))
        data["repos"]["web"]["setup"] = "setup/web.sh"
        (pack / "product.json").write_text(json.dumps(data, ensure_ascii=False))

    def test_setup_runs_in_task_and_integration_worktrees(self):
        self.use_setup(SETUP_OK)
        PackWithoutEnvTest.to_integrated(self)  # 準備のファイルがあっても、未コミットの変更と数えずに gate を通る
        task_wt = Path(self.sstate()["tasks"]["screen"]["worktree"])
        int_wt = Path(self.sstate()["integration"]["worktrees"]["web"])
        main = (self.root / "repos" / "web").resolve()
        for wt in (task_wt, int_wt):
            calls = (wt / ".prep" / "calls").read_text().split()
            self.assertTrue(calls)
            self.assertEqual({Path(c).resolve() for c in calls}, {main})

    def test_setup_runs_again_on_rework(self):
        self.use_setup(SETUP_OK)
        self.write_sample_plan()
        self.assertEqual(self.sjob("create", SAMPLE_ID).returncode, 0)
        self.assertEqual(self.sjob("task", SAMPLE_ID, "screen", "build").returncode, 0)
        wt = Path(self.sstate()["tasks"]["screen"]["worktree"])
        shutil.rmtree(wt / ".prep")  # 準備のファイルが消えた（前の round のあとに準備が足された）
        d = self.sample_work / "job" / "tasks" / "screen"
        (d / "build.md").write_text("STATUS: READY\n\n## Summary\n- 合計\n")
        (wt / "src" / "total.ts").write_text("export const total = 1;\n")
        sh("git", "add", "src/total.ts", cwd=wt)
        sh("git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "合計", cwd=wt)
        (d / "pr.md").write_text("# 合計\n")
        self.assertEqual(self.sjob("task", SAMPLE_ID, "screen", "gate").returncode, 0)
        (self.checks / "web.sh").write_text(CHECKS_NG)
        self.assertNotEqual(sh("python3", str(GATE), SAMPLE_ID, "screen", env=self.env, check=False).returncode, 0)
        r = self.sjob("task", SAMPLE_ID, "screen", "build")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((wt / ".prep" / "calls").exists())

    def test_failed_setup_stops_the_task(self):
        self.use_setup("#!/bin/sh\necho husky.sh が無い >&2\nexit 1\n")
        self.write_sample_plan()
        self.assertEqual(self.sjob("create", SAMPLE_ID).returncode, 0)
        r = self.sjob("task", SAMPLE_ID, "screen", "build")
        self.assertEqual(r.returncode, 1)
        self.assertIn("worktree の準備", r.stderr)
        self.assertIn("husky.sh が無い", r.stderr)


class FrontCrmSetupTest(unittest.TestCase):
    """sample-product の web-support の準備: .husky/_/husky.sh を元のクローンから写す。"""

    SCRIPT = WORKSPACE / "products" / "sample-product" / "setup" / "web-support.sh"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.main = self.root / "main"
        (self.main / ".husky" / "_").mkdir(parents=True)
        (self.main / ".husky" / "_" / "husky.sh").write_text("# husky\n")
        self.wt = self.root / "wt"
        (self.wt / ".husky").mkdir(parents=True)

    def setup(self):
        env = {**os.environ, "FACTORY_MAIN_CHECKOUT": str(self.main)}
        return subprocess.run(["sh", str(self.SCRIPT)], cwd=self.wt, env=env, capture_output=True, text=True)

    def test_copies_husky_sh_from_main_checkout_and_ignores_it(self):
        r = self.setup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.wt / ".husky" / "_" / "husky.sh").read_text(), "# husky\n")
        self.assertEqual((self.wt / ".husky" / "_" / ".gitignore").read_text(), "*\n")
        self.assertEqual(self.setup().returncode, 0)  # 2 回目は何もしない

    def test_falls_back_to_husky_in_node_modules(self):
        shutil.rmtree(self.main / ".husky")
        (self.wt / "node_modules" / "husky").mkdir(parents=True)  # node-modules.sh はあれば何もしない
        (self.wt / "node_modules" / "husky" / "husky.sh").write_text("# from package\n")
        r = self.setup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.wt / ".husky" / "_" / "husky.sh").read_text(), "# from package\n")

    def test_repo_without_husky_needs_nothing(self):
        (self.wt / ".husky").rmdir()
        self.assertEqual(self.setup().returncode, 0)
        self.assertFalse((self.wt / ".husky").exists())


TEMPLATE = "<!-- 注意: 不要な項目は消す -->\n## チケット\n\n## 概要\n\n## 動作確認\n- [ ] 確かめた\n"
TEMPLATE_BODY = "# SMP-1 足す\n\n## チケット\n\n## 概要\n\n## 動作確認\n- [x] 確かめた\n"


class PrTemplateTest(unittest.TestCase):
    """pr.md がリポの pull_request_template の見出しに沿うか。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wt = Path(tmp.name)
        (self.wt / ".github").mkdir()
        data = {**SAMPLE_PRODUCT, "repos": {"api": {"path": "repos/backend", "remote": "example/sample-product-backend", "role": "be",
                                                    "repo_rules": ["CLAUDE.md", ".github/pull_request_template.md"]}}}
        self.prod = Product(self.wt, data)

    def problems(self, body, template=TEMPLATE):
        if template is not None:
            (self.wt / ".github" / "pull_request_template.md").write_text(template)
        return self.prod.pr_problems("SMP-1", "SMP-1 足す", body, [], repo="api", worktree=self.wt)

    def test_missing_heading_is_listed(self):
        errors = self.problems(TEMPLATE_BODY.replace("## 動作確認\n- [x] 確かめた\n", ""))
        self.assertEqual(len(errors), 1)
        self.assertIn("## 動作確認", errors[0])

    def test_complete_headings_pass(self):
        self.assertEqual(self.problems(TEMPLATE_BODY), [])

    def test_template_comment_left_in_body_is_refused(self):
        errors = self.problems("<!-- 注意: 不要な項目は消す -->\n" + TEMPLATE_BODY)
        self.assertEqual(len(errors), 1)
        self.assertIn("注意書き", errors[0])

    def test_comment_listed_in_template_keep_may_stay(self):
        self.prod.repos["api"]["pr"] = {"template_keep": ["<!-- 注意: 不要な項目は消す -->"]}
        self.assertEqual(self.problems("<!-- 注意: 不要な項目は消す -->\n" + TEMPLATE_BODY), [])

    def test_repo_without_template_is_skipped(self):
        self.assertEqual(self.problems("# SMP-1 足す\n\n## 背景\n", template=None), [])


if __name__ == "__main__":
    unittest.main()
