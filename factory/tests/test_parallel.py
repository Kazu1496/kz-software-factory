"""P3: タスクの並列・統合・受け入れテストのテスト。backend と web-console の一時リポで流す。

実行: python3 -m unittest factory.tests.test_parallel（ワークスペースのルートで）
"""

import json
import textwrap
from pathlib import Path

from factory.tests.test_factory import CHECKS_OK, JOB_ID, WORKSPACE, FactoryCase, point_origin, pr_md, sh

PLAN_BE = textwrap.dedent("""\
    # plan-be

    ## 受け入れ条件

    | AC | 受け入れ条件 |
    |---|---|
    | AC-1 | 足し算ができる |
    | AC-2 | 引き算ができる |

    ## 外部前提の確認

    | 前提 | 確かめた場所 | 結果 |
    |---|---|---|
    | なし | 新規（apps/foo/calc.py:1） | — |

    ## 影響面

    none

    ## タスク分割

    | タスク | リポ | ブランチ | 起点 | 依存 | 担当パス | AC | テストチケット |
    |---|---|---|---|---|---|---|---|
    | calc | backend | release/TASK-9002 | origin/master | — | apps/foo/* | AC-1 | TASK-9100 |
    | sub | backend | release/TASK-9003 | calc | calc | apps/bar/* | AC-2 | TASK-9100 |
    """)

PLAN_FE = textwrap.dedent("""\
    # plan-fe-console

    ## 受け入れ条件

    | AC | 受け入れ条件 |
    |---|---|
    | AC-1 | 画面に合計が出る |

    ## API 契約

    GET /api/calc?a=&b= → {"sum": number}

    ## 外部前提の確認

    | 前提 | 確かめた場所 | 結果 |
    |---|---|---|
    | なし | 新規の画面（src/app/calc/calc.component.ts:1） | — |

    ## 影響面

    ui

    ## タスク分割

    | タスク | リポ | ブランチ | 起点 | 依存 | 担当パス | AC | テストチケット |
    |---|---|---|---|---|---|---|---|
    | screen | web-console | release/TASK-9004 | origin/master | — | src/app/calc/* | AC-1 | TASK-9100 |
    """)

FAKE_WT = """#!/bin/sh
# wt.sh の代わり: up でスロット 3 を割り当てる
case "$1" in
  up) printf '3\\t%s\\n' "$2" >> "$FACTORY_WT_SLOTS"; echo "$*" >> "$FACTORY_WT_SLOTS.log" ;;
  *) echo "$*" >> "$FACTORY_WT_SLOTS.log" ;;
esac
"""
FAKE_LOGIN = """#!/bin/sh
echo "http://login.example/token" > "$4"
"""


class ParallelTest(FactoryCase):
    def setUp(self):
        super().setUp()
        root = self.root
        sh("git", "init", "-q", "--bare", "-b", "master", str(root / "origin-fe.git"))
        fe = root / "repos" / "web-console"
        sh("git", "clone", "-q", str(root / "origin-fe.git"), str(fe))
        point_origin(fe, root / "origin-fe.git", "example/sample-product-web-console")
        for k, v in (("wt.basedir", ".worktrees"), ("user.email", "t@example.com"), ("user.name", "t")):
            sh("git", "config", k, v, cwd=fe)
        (fe / ".gitignore").write_text(".worktrees/\n")
        (fe / "src" / "app").mkdir(parents=True)
        (fe / "src" / "app" / "app.ts").write_text("export {};\n")
        sh("git", "add", ".", cwd=fe)
        sh("git", "commit", "-q", "-m", "init", cwd=fe)
        sh("git", "push", "-q", "origin", "master", cwd=fe)
        self.fe = fe
        (self.checks / "web-console.sh").write_text(CHECKS_OK)
        bin_dir = root / "fakebin"
        bin_dir.mkdir()
        (bin_dir / "wt.sh").write_text(FAKE_WT)
        (bin_dir / "wt.sh").chmod(0o755)
        (bin_dir / "login-link.sh").write_text(FAKE_LOGIN)
        self.slots = root / "slots.tsv"
        self.env.update({"FACTORY_WT": str(bin_dir / "wt.sh"), "FACTORY_LOGIN_LINK": str(bin_dir / "login-link.sh"),
                         "FACTORY_WT_SLOTS": str(self.slots), "FACTORY_ACCEPT_LOGIN": "E2E-Sample"})
        (self.work / "plan-be.md").write_text(PLAN_BE)
        (self.work / "plan-fe-console.md").write_text(PLAN_FE)

    # ---- 道具 ----

    def wt_of(self, tid):
        return Path(self.state()["tasks"][tid]["worktree"])

    def commit_in(self, tid, files, msg):
        wt = self.wt_of(tid)
        for path, body in files.items():
            (wt / path).parent.mkdir(parents=True, exist_ok=True)
            (wt / path).write_text(body)
        sh("git", "add", *files, cwd=wt)
        ticket = self.state()["tasks"][tid]["branch"].split("/")[1]  # 件名はタスクのチケットの番号から始める
        sh("git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", f"{ticket} {msg}", cwd=wt)

    def build_md(self, tid, test_ref=None):
        d = self.work / "job" / "tasks" / tid
        d.mkdir(parents=True, exist_ok=True)
        table = f"\n## テスト対応表\n\n| AC | テスト | 補足 |\n|---|---|---|\n{test_ref}\n" if test_ref else ""
        (d / "build.md").write_text(f"STATUS: READY\n\n## Summary\n- 作った\n{table}")
        (d / "pr.md").write_text(pr_md(self.state()["tasks"][tid]["ticket"], tid))

    def build_calc(self):
        self.commit_in("calc", {"apps/foo/tests/test_calc.py": "class CalcTest:\n    def test_add(self):\n        pass\n"}, "テスト")
        self.commit_in("calc", {"apps/foo/calc.py": "def add(a, b):\n    return a + b\n"}, "足し算")
        self.build_md("calc", "| AC-1 | `apps/foo/tests/test_calc.py::CalcTest::test_add` | |")

    def build_sub(self):
        self.commit_in("sub", {"apps/bar/tests/test_sub.py": "class SubTest:\n    def test_sub(self):\n        pass\n"}, "テスト")
        self.commit_in("sub", {"apps/bar/sub.py": "def sub(a, b):\n    return a - b\n"}, "引き算")
        self.build_md("sub", "| AC-2 | `apps/bar/tests/test_sub.py::SubTest::test_sub` | |")

    def build_screen(self):
        self.commit_in("screen", {"src/app/calc/calc.component.ts": "export const sum = 1;\n"}, "画面")
        self.build_md("screen")

    def finish(self, tid):
        for step in ("gate",):
            r = self.job("task", JOB_ID, tid, step)
            self.assertEqual(r.returncode, 0, r.stderr)
        r = self.gate(tid)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.job("task", JOB_ID, tid, "done")
        self.assertEqual(r.returncode, 0, r.stderr)

    def all_built(self):
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        for tid in ("calc", "screen"):
            r = self.job("task", JOB_ID, tid, "build")
            self.assertEqual(r.returncode, 0, r.stderr)
        self.build_calc()
        self.build_screen()
        self.finish("calc")
        self.finish("screen")
        r = self.job("task", JOB_ID, "sub", "build")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.build_sub()
        self.finish("sub")

    def viewpoints(self, ac="AC-1"):
        r = self.job("design-accept", JOB_ID, "plan-fe-console.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        Path(r.stdout.strip()).write_text(
            f"VIEWPOINTS: 1\n\n| id | 観点 | 導いた仕様 | 種類 |\n|---|---|---|---|\n| A1 | 合計が出る | {ac}（plan-fe-console.md） | 正常系 |\n")

    def to_accepting(self):
        self.all_built()
        self.viewpoints()
        for args in (("advance", JOB_ID, "integrating"), ("gate-integration",), ("advance", JOB_ID, "accepting")):
            r = self.job(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def write_result(self, verdict, rows):
        d = self.work / "job" / "acceptance" / f"round-{self.state()['accept_round']}"
        (d / "result.md").write_text(f"{verdict}\n\n| 観点 | AC | 結果 | 見た事実 |\n|---|---|---|---|\n" + "\n".join(rows) + "\n")

    # ---- 設計ゲート ----

    def test_create_requires_api_contract_for_fe(self):
        (self.work / "plan-fe-console.md").write_text(PLAN_FE.replace("## API 契約", "## メモ"))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("API 契約", r.stderr)

    def test_create_refuses_base_task_in_other_repo(self):
        (self.work / "plan-fe-console.md").write_text(PLAN_FE.replace(
            "| screen | web-console | release/TASK-9004 | origin/master | — |",
            "| screen | web-console | release/TASK-9004 | calc | calc |"))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("別のリポ", r.stderr)

    def test_builder_model_is_routed_by_role(self):
        config = json.loads((WORKSPACE / "factory" / "tests/fixtures/routing.json").read_text())
        config["builder_models_by_role"] = {"fe": {"medium": "sonnet"}}
        self.env["FACTORY_CONFIG"] = str(self.root / "config.json")
        (self.root / "config.json").write_text(json.dumps(config))
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        out = self.job("next", JOB_ID).stdout
        self.assertEqual(self.state()["risk"], "medium")
        # medium の BE は builder_models のまま、FE は builder_models_by_role の上書き
        self.assertIn("start calc opus", out)
        self.assertIn("start screen sonnet", out)

    def test_create_refuses_two_root_bases_in_one_repo(self):
        (self.work / "plan-be.md").write_text(PLAN_BE.replace("| sub | backend | release/TASK-9003 | calc | calc |",
                                                              "| sub | backend | feature/TASK-9003 | origin/develop | — |"))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("根の起点が複数", r.stderr)

    # ---- 並列 ----

    def test_independent_tasks_start_in_parallel_and_viewpoints_are_requested(self):
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        out = self.job("next", JOB_ID).stdout
        self.assertIn("start calc", out)
        self.assertIn("start screen", out)
        self.assertIn("hold sub", out)
        self.assertIn("design-accept plan-fe-console.md", out)
        self.viewpoints()
        self.assertNotIn("design-accept", self.job("next", JOB_ID).stdout)
        r = self.job("design-accept", JOB_ID, "plan-fe-console.md")
        self.assertEqual(r.returncode, 1)  # 2 度は頼まない

    def test_concurrency_limit_holds_extra_tasks(self):
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "screen", "build").returncode, 0)
        self.build_calc()
        self.finish("calc")
        # calc が終わったので sub は始められる（枠は screen と sub で 2）
        self.assertIn("start sub", self.job("next", JOB_ID).stdout)

    # ---- 統合 ----

    def test_integration_merges_tasks_per_repo_in_dependency_order(self):
        self.all_built()
        self.viewpoints()
        self.assertEqual(self.job("advance", JOB_ID, "integrating").returncode, 0)
        self.assertIn("gate integration", self.job("next", JOB_ID).stdout)
        r = self.job("gate-integration")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        integ = self.state()["integration"]
        self.assertEqual(integ["branch"], "factory/TASK-9001-sample-work")
        be = Path(integ["worktrees"]["backend"])
        self.assertTrue((be / "apps" / "foo" / "calc.py").exists())
        self.assertTrue((be / "apps" / "bar" / "sub.py").exists())
        self.assertTrue((Path(integ["worktrees"]["web-console"]) / "src" / "app" / "calc" / "calc.component.ts").exists())
        checks = (self.work / "job" / "integration" / "round-1" / "checks.md").read_text()
        self.assertTrue(checks.startswith("GATE: PASS"))
        self.assertIn("取り込んだタスク: calc, sub", checks)
        self.assertIn("advance accepting", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("advance", JOB_ID, "reviewing").returncode, 1)  # FE があるので受け入れが先

    def test_integration_conflict_fails_gate(self):
        self.all_built()
        self.viewpoints()
        self.job("advance", JOB_ID, "integrating")
        # 統合のあいだに calc のブランチを書き換えて、sub と衝突させる
        sub_wt = self.wt_of("sub")
        (sub_wt / "apps" / "foo" / "calc.py").write_text("def add(a, b):\n    return b + a  # sub\n")
        sh("git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qam", "x", cwd=sub_wt)
        calc_wt = self.wt_of("calc")
        (calc_wt / "apps" / "foo" / "calc.py").write_text("def add(a, b):\n    return a + b + 0\n")
        sh("git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qam", "y", cwd=calc_wt)
        r = self.job("gate-integration")
        self.assertEqual(r.returncode, 1)
        self.assertIn("衝突", r.stdout)
        self.assertIn("advance needs-human", self.job("next", JOB_ID).stdout)

    # ---- 受け入れテスト ----

    def test_accepting_needs_viewpoints(self):
        self.all_built()
        self.job("advance", JOB_ID, "integrating")
        self.job("gate-integration")
        r = self.job("advance", JOB_ID, "accepting")
        self.assertEqual(r.returncode, 1)
        self.assertIn("受け入れ観点", r.stderr)

    def test_env_up_in_human_review_and_feedback_stops_it(self):
        """テストチケット・操作マニュアルのため、human-review でも画面を起動できる。指摘で作り直すときは止める。"""
        self.to_accepting()
        self.job("env", JOB_ID, "up")
        self.write_result("ACCEPT: PASS", ["| A1 | AC-1 | OK | 合計が出た |"])
        self.job("env", JOB_ID, "down")
        self.assertEqual(self.job("advance", JOB_ID, "reviewing").returncode, 0)
        self.write_review("VERDICT: PASS")
        self.assertEqual(self.job("approve-and-open").returncode, 0)
        r = self.job("env", JOB_ID, "up")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.state()["env"])
        r = self.job("feedback", JOB_ID, "screen", input="テストチケットで NG: 合計がずれる")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["stage"], "building")
        self.assertIsNone(self.state()["env"])
        self.assertIn("down", (self.slots.parent / (self.slots.name + ".log")).read_text())

    def test_env_up_prepares_urls_and_login_then_down_removes_login(self):
        self.to_accepting()
        self.assertIn("env up", self.job("next", JOB_ID).stdout)
        r = self.job("env", JOB_ID, "up")
        self.assertEqual(r.returncode, 0, r.stderr)
        env = self.state()["env"]
        self.assertEqual(env["urls"], {"backend": "http://localhost:18003", "web-console": "http://localhost:14203"})
        d = self.work / "job" / "acceptance" / "round-1"
        self.assertIn("http://localhost:14203", (d / "env.md").read_text())
        self.assertNotIn("login.example", (d / "env.md").read_text())  # ログイン URL の中身は書き写さない
        self.assertIn("acceptance/features/README.md", (d / "env.md").read_text())  # パックの機能マップの場所
        self.assertTrue((d / "login-url.txt").exists())
        self.assertIn("accept ", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("env", JOB_ID, "down").returncode, 0)
        self.assertFalse((d / "login-url.txt").exists())

    def test_env_up_refuses_without_e2e_cl(self):
        self.to_accepting()
        # パックの accept.login_account を空にしたもの
        import json
        import shutil
        products = self.root / "products"
        shutil.copytree(WORKSPACE / "products" / "sample-product", products / "sample-product")
        conf = products / "sample-product" / "product.json"
        data = json.loads(conf.read_text())
        data["accept"]["login_account"] = ""
        conf.write_text(json.dumps(data, ensure_ascii=False))
        self.env["FACTORY_PRODUCTS"] = str(products)
        self.env["FACTORY_ACCEPT_LOGIN"] = ""
        r = self.job("env", JOB_ID, "up")
        self.assertEqual(r.returncode, 1)
        self.assertIn("accept.login_account", r.stderr)

    # ---- 作り直しのあとの検証の引き継ぎ ----

    def to_human_review(self):
        self.to_accepting()
        self.job("env", JOB_ID, "up")
        self.write_result("ACCEPT: PASS", ["| A1 | AC-1 | OK | 合計が出た |"])
        self.job("env", JOB_ID, "down")
        self.assertEqual(self.job("advance", JOB_ID, "reviewing").returncode, 0)
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)

    def rebuild_reworked(self, n):
        """rework のタスクを、依存の順に作り直して done にする。"""
        for tid in ("calc", "sub", "screen"):
            if self.state()["tasks"][tid]["stage"] != "rework":
                continue
            r = self.job("task", JOB_ID, tid, "build")
            self.assertEqual(r.returncode, 0, r.stderr)
            path = {"calc": "apps/foo/calc.py", "sub": "apps/bar/sub.py", "screen": "src/app/calc/calc.component.ts"}[tid]
            if tid == "sub":
                sh("git", "merge", "-q", "--no-edit", "release/TASK-9002", cwd=self.wt_of("sub"))
            self.commit_in(tid, {path: (self.wt_of(tid) / path).read_text() + f"// fix {n}\n"}, f"直す {n}")
            self.build_md(tid, {"calc": "| AC-1 | `apps/foo/tests/test_calc.py::CalcTest::test_add` | |",
                                "sub": "| AC-2 | `apps/bar/tests/test_sub.py::SubTest::test_sub` | |"}.get(tid))
            self.finish(tid)
        for args in (("advance", JOB_ID, "integrating"), ("gate-integration",)):
            r = self.job(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_be_only_rework_carries_acceptance_ux_and_approve(self):
        self.to_human_review()
        self.assertEqual(self.job("feedback", JOB_ID, "calc", input="コメントを直して").returncode, 0)
        self.rebuild_reworked(1)
        out = self.job("next", JOB_ID).stdout
        self.assertIn("advance reviewing", out)  # FE のタスクも spec の版も同じなので受け入れテストは流さない
        r = self.job("advance", JOB_ID, "reviewing")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("受け入れテストは round 1 の PASS を引き継ぐ", r.stdout)
        out = self.job("next", JOB_ID).stdout
        self.assertIn("review code", out)  # BE を直したので code は流し直す
        self.assertIn("review comments", out)  # comments の担当は全タスク
        self.assertNotIn("review ux", out)  # ux の担当（FE）は変わっていない
        rnd = self.state()["review_round"]
        d = self.work / "job" / "review" / f"round-{rnd}"
        d.mkdir(parents=True, exist_ok=True)
        for r in ("code", "comments"):
            (d / f"review-{r}.md").write_text("VERDICT: PASS\n\n## Findings\nなし\n")
        out = self.job("next", JOB_ID).stdout
        self.assertIn("advance human-review", out)  # spec の版が同じなので approver の APPROVE を引き継ぐ
        self.assertEqual(self.job("advance", JOB_ID, "approving").returncode, 1)
        r = self.job("advance", JOB_ID, "human-review")
        self.assertEqual(r.returncode, 0, r.stderr)
        body = (self.work / "job" / "tasks" / "calc" / "pr-body.md").read_text()
        self.assertIn("approver: APPROVE（round 1 を引き継ぎ", body)
        self.assertIn("レビュー（ux）: VERDICT: PASS（round 1 を引き継ぎ", body)
        self.assertIn("受け入れテスト: ACCEPT: PASS（round 1 を引き継ぎ", body)

    def test_review_changes_carries_only_the_reviewers_whose_scope_did_not_change(self):
        self.to_accepting()
        self.job("env", JOB_ID, "up")
        self.write_result("ACCEPT: PASS", ["| A1 | AC-1 | OK | 合計が出た |"])
        self.job("env", JOB_ID, "down")
        self.assertEqual(self.job("advance", JOB_ID, "reviewing").returncode, 0)
        self.write_review("VERDICT: CHANGES", findings="1. apps/foo/calc.py:1 名前が分かりにくい")
        r = self.job("advance", JOB_ID, "building")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.rebuild_reworked(1)  # calc（と積んだ sub）だけを作り直す
        self.assertEqual(self.job("advance", JOB_ID, "reviewing").returncode, 0)  # FE が同じなので受け入れテストは引き継ぐ
        out = self.job("next", JOB_ID).stdout
        self.assertIn("review code", out)
        self.assertNotIn("review ux", out)
        self.assertEqual(self.state()["review_carried"]["by"], {"ux": 1})

    def test_spec_change_runs_acceptance_again(self):
        self.to_human_review()
        plan = self.work / "plan-be.md"
        plan.write_text(plan.read_text().replace("| AC-1 | 足し算ができる |", "| AC-1 | 足し算ができる（整数のみ） |"))
        self.assertEqual(self.job("feedback", JOB_ID, "calc", input="整数だけにする").returncode, 0)
        self.assertEqual(self.state()["spec_version"], 2)
        self.rebuild_reworked(1)
        self.assertIn("advance accepting", self.job("next", JOB_ID).stdout)

    def test_fe_rework_runs_acceptance_again(self):
        self.to_human_review()
        self.assertEqual(self.job("feedback", JOB_ID, "screen", input="文言を直して").returncode, 0)
        self.rebuild_reworked(1)
        self.assertIn("advance accepting", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("advance", JOB_ID, "reviewing").returncode, 1)

    def test_accept_ng_sends_owning_fe_task_back(self):
        self.to_accepting()
        self.job("env", JOB_ID, "up")
        self.write_result("ACCEPT: NG", ["| A1 | AC-1（plan-fe-console.md） | NG | 合計が出ない |"])
        self.assertEqual(self.job("advance", JOB_ID, "building").returncode, 1)  # 画面が起動したまま
        self.assertIn("env down", self.job("next", JOB_ID).stdout)
        self.job("env", JOB_ID, "down")
        r = self.job("advance", JOB_ID, "building")
        self.assertEqual(r.returncode, 0, r.stderr)
        tasks = self.state()["tasks"]
        self.assertEqual({tid: t["stage"] for tid, t in tasks.items()}, {"calc": "done", "sub": "done", "screen": "rework"})

    def test_accept_ng_without_plan_also_sends_be_task_and_its_stack_back(self):
        self.to_accepting()
        self.write_result("ACCEPT: NG", ["| A1 | AC-1 | NG | 合計が 0 |"])
        r = self.job("advance", JOB_ID, "building")
        self.assertEqual(r.returncode, 0, r.stderr)
        stages = {tid: t["stage"] for tid, t in self.state()["tasks"].items()}
        # AC-1 は BE（calc）と FE（screen）の両方。calc の上に積んだ sub も取り込み直す
        self.assertEqual(stages, {"calc": "rework", "sub": "rework", "screen": "rework"})
        out = self.job("next", JOB_ID).stdout
        self.assertIn("rebuild calc", out)
        self.assertIn("hold sub", out)
        r = self.job("task", JOB_ID, "sub", "build")
        self.assertEqual(r.returncode, 1)  # 起点の calc が作り直し中
        self.assertIn("依存タスクが終わっていない", r.stderr)

    def test_accept_ng_caused_by_be_sends_be_tasks_back_not_fe(self):
        self.to_accepting()
        self.write_result("ACCEPT: NG", ["| A1 | AC-1（plan-fe-console.md） | NG | 原因: BE。API が 400 を返した |"])
        r = self.job("advance", JOB_ID, "building")
        self.assertEqual(r.returncode, 0, r.stderr)
        stages = {tid: t["stage"] for tid, t in self.state()["tasks"].items()}
        # 画面ではなく BE の応答が違うので、FE（screen）は作り直さない。calc の上に積んだ sub も取り込み直す
        self.assertEqual(stages, {"calc": "rework", "sub": "rework", "screen": "done"})

    def test_feedback_on_base_task_also_reworks_its_stack(self):
        self.to_human_review()
        r = self.job("feedback", JOB_ID, "calc", input="calc の計算を直す")
        self.assertEqual(r.returncode, 0, r.stderr)
        stages = {tid: t["stage"] for tid, t in self.state()["tasks"].items()}
        # calc の上に積んだ sub も、直した calc を取り込み直す（取り込まないまま統合・レビューに進まない）
        self.assertEqual(stages, {"calc": "rework", "sub": "rework", "screen": "done"})

    def test_needs_human_from_accepting_stops_env(self):
        self.to_accepting()
        self.job("env", JOB_ID, "up")
        login = self.work / "job" / "acceptance" / "round-1" / "login-url.txt"
        self.assertTrue(login.exists())
        r = self.job("advance", JOB_ID, "needs-human", input="既存データの変更が要る")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.state()["env"])
        self.assertFalse(login.exists())

    def test_env_up_failure_cleans_up(self):
        self.to_accepting()
        (self.root / "fakebin" / "wt.sh").write_text("#!/bin/sh\necho \"$*\" >> \"$FACTORY_WT_SLOTS.log\"\n")  # スロットを書かない
        r = self.job("env", JOB_ID, "up")
        self.assertEqual(r.returncode, 1)
        self.assertIsNone(self.state().get("env"))
        self.assertIn("down factory/TASK-9001-sample-work", (self.root / "slots.tsv.log").read_text())

    def test_design_accept_and_accept_start_are_not_doubled(self):
        self.to_accepting()
        self.job("env", JOB_ID, "up")
        self.assertIn("accept ", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("accept-start", JOB_ID).returncode, 0)
        self.assertIn("wait accept", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("accept-start", JOB_ID).returncode, 1)
        self.assertEqual(self.job("accept-start", JOB_ID, "--again").returncode, 0)
        self.assertEqual(self.job("design-accept", JOB_ID, "plan-fe-console.md", "--again").returncode, 1)  # もうある

    def test_integration_refuses_to_reset_other_worktree(self):
        self.all_built()
        self.viewpoints()
        self.job("advance", JOB_ID, "integrating")
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["integration"]["worktrees"]["backend"] = job["tasks"]["calc"]["worktree"]
        path.write_text(json.dumps(job))
        self.restamp()
        r = self.job("gate-integration")
        self.assertEqual(r.returncode, 1)
        self.assertIn("統合ブランチの worktree ではない", r.stdout)
        self.assertTrue((self.wt_of("calc") / "apps" / "foo" / "calc.py").exists())  # 消していない

    # ---- FE だけの job（受け入れテストの BE を指定のブランチから起動する） ----

    def push_be_branch(self, branch):
        sh("git", "switch", "-q", "-c", branch, cwd=self.backend)
        (self.backend / "apps" / "foo" / "api.py").write_text("API = 1\n")
        sh("git", "add", ".", cwd=self.backend)
        sh("git", "commit", "-q", "-m", "BE の修正", cwd=self.backend)
        sh("git", "push", "-q", "origin", branch, cwd=self.backend)
        sh("git", "switch", "-q", "master", cwd=self.backend)

    def fe_only(self, section=None):
        (self.work / "plan-be.md").unlink()
        if section is not None:
            (self.work / "plan-fe-console.md").write_text(PLAN_FE + f"\n## 受け入れテストの BE\n\n{section}\n")

    def test_fe_only_job_defaults_to_pack_be_base(self):
        self.fe_only()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)  # origin に develop が無い
        self.assertIn("origin/develop", r.stderr)
        self.push_be_branch("develop")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["accept_be"], {"repo": "backend", "base": "origin/develop"})

    def test_fe_only_job_starts_given_be_branch_for_acceptance(self):
        self.push_be_branch("release/TASK-222")
        self.fe_only("`origin/release/TASK-222`（BE の PR #115。develop に未マージ）")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["accept_be"]["base"], "origin/release/TASK-222")
        self.assertEqual(self.job("task", JOB_ID, "screen", "build").returncode, 0)
        self.build_screen()
        self.finish("screen")
        self.viewpoints()
        for args in (("advance", JOB_ID, "integrating"), ("gate-integration",), ("advance", JOB_ID, "accepting")):
            r = self.job(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        integ = self.state()["integration"]
        self.assertEqual(sorted(integ["worktrees"]), ["web-console"])  # BE は統合しない
        be_wt = Path(integ["accept_be"]["worktree"])
        self.assertEqual(sh("git", "branch", "--show-current", cwd=be_wt).stdout.strip(), integ["branch"])
        self.assertTrue((be_wt / "apps" / "foo" / "api.py").exists())  # 指定のブランチから切った
        r = self.job("env", JOB_ID, "up")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(self.state()["env"]["urls"]), ["backend", "web-console"])
        self.assertIn("origin/release/TASK-222", (self.work / "job" / "acceptance" / "round-1" / "env.md").read_text())

    def test_accept_be_section_only_for_fe_only_job(self):
        (self.work / "plan-fe-console.md").write_text(PLAN_FE + "\n## 受け入れテストの BE\n\norigin/develop\n")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("FE だけの job でだけ書く", r.stderr)

    def test_accept_pass_requires_viewpoints_covering_all_fe_acs(self):
        self.all_built()
        self.viewpoints(ac="AC-9")  # plan に無い AC を参照している
        for args in (("advance", JOB_ID, "integrating"), ("gate-integration",), ("advance", JOB_ID, "accepting")):
            self.job(*args)
        self.write_result("ACCEPT: PASS", ["| A1 | AC-1 | OK | 合計が出た |"])
        r = self.job("advance", JOB_ID, "reviewing")
        self.assertEqual(r.returncode, 1)
        self.assertIn("trace-ac", r.stderr)

    def test_accept_pass_moves_to_review_with_all_tasks(self):
        self.to_accepting()
        self.job("env", JOB_ID, "up")
        self.write_result("ACCEPT: PASS", ["| A1 | AC-1 | OK | 合計が出た |"])
        self.job("env", JOB_ID, "down")
        self.assertIn("advance reviewing", self.job("next", JOB_ID).stdout)
        r = self.job("advance", JOB_ID, "reviewing")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        prs = {tid: t["pr"] for tid, t in self.state()["tasks"].items()}
        self.assertEqual(prs["sub"], "dry-run:release/TASK-9003→release/TASK-9002")  # 依存先に積む
        self.assertEqual(prs["screen"], "dry-run:release/TASK-9004→master")

    def test_accept_blocked_goes_to_human(self):
        self.to_accepting()
        self.job("env", JOB_ID, "up")
        self.write_result("ACCEPT: BLOCKED", ["| A1 | AC-1 | 確認できない | 既存の MEMBER の設定を変える必要 |"])
        self.job("env", JOB_ID, "down")
        self.assertIn("advance needs-human", self.job("next", JOB_ID).stdout)


if __name__ == "__main__":
    import unittest
    unittest.main()
