"""factory/bin/job と factory/bin/gate のテスト。一時ディレクトリに notes と backend の git リポを作って流す。

実行: python3 -m unittest factory/tests/test_factory.py
"""

import hashlib
import json
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
JOB = WORKSPACE / "factory" / "bin" / "job"
GATE = WORKSPACE / "factory" / "bin" / "gate"
JOB_ID = "TASK-9001/sample-work"

PLAN = textwrap.dedent("""\
    # plan-be: sample

    ## 受け入れ条件

    | AC | 受け入れ条件 |
    |---|---|
    | AC-1 | 足し算ができる |

    ## 外部前提の確認

    | 前提 | 確かめた場所 | 結果 |
    |---|---|---|
    | なし | 既存の機能に触らない新規の関数（apps/foo/calc.py:1） | — |

    ## リスク

    low

    ## 影響面

    none

    ## タスク分割

    | タスク | リポ | ブランチ | 起点 | 依存 | 担当パス | AC | テストチケット |
    |---|---|---|---|---|---|---|---|
    | {task} | backend | release/TASK-9002 | origin/master | — | {owned} | AC-1 | TASK-9100 |
    """)

CHECKS_OK = "#!/bin/sh\necho checks ok\n"
CHECKS_NG = "#!/bin/sh\necho checks failed >&2\nexit 1\n"


def pr_md(ticket, what, test="TASK-9100"):
    """sample-product のパックの PR の形（タイトル・チケットのリンク・動作確認のテストチケット）に合う pr.md。"""
    return (f"# {ticket} 計算>足し算>{what}\n\n## チケット\nhttps://tickets.example.com/browse/{ticket}\n\n## 概要\n\n"
            f"## 動作確認\nhttps://tickets.example.com/browse/{test}\n")


def write_test_ticket_run(work, factors=None, cases=None, ac_ids="S-01\n"):
    """テストチケットの test-ticket-run/（因子・水準表・ケース・受け入れ基準の ID）。既定は検査を通る中身。"""
    run = work / "test-ticket-run"
    run.mkdir(exist_ok=True)
    (run / "factors.csv").write_text(factors or (
        "因子,型,水準,区分,根拠\n選択肢,列挙,OptionA,代表,S-01\n対象日,日付,12-10,境界,S-01\n対象日,日付,12-11,境界,S-01\n"))
    (run / "testcases.csv").write_text(cases or (
        "No,受け入れ基準,水準,テスト手順\n1,S-01,選択肢=OptionA; 対象日=12-10,x\n2,S-01,選択肢=OptionA; 対象日=12-11,x\n"))
    (run / "ac-ids.txt").write_text(ac_ids)
    return run


def sh(*args, cwd=None, check=True, env=None, input=None):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=check, env=env, input=input)


def point_origin(repo, bare, remote):
    """repo の origin の URL を GitHub の remote（owner/name）にし、実際の通信は insteadOf でローカルの bare に向ける。"""
    url = f"https://github.com/{remote}.git"
    sh("git", "remote", "set-url", "origin", url, cwd=repo)
    sh("git", "config", f"url.{bare}.insteadOf", url, cwd=repo)


SPEC_CHANGES = "# 仕様の変更\n\n## 変更ログ\n\n| 日付 | 変更 | 根拠 | SRS | plan |\n|---|---|---|---|---|\n"


class FactoryCase(unittest.TestCase):
    """一時ディレクトリの notes・backend と、job を動かす道具。テストは持たない。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.root = root
        self.checks = root / "checks"
        self.checks.mkdir()
        self.set_checks(CHECKS_OK)
        # origin（bare）と backend のチェックアウト
        sh("git", "init", "-q", "--bare", "-b", "master", str(root / "origin.git"))
        backend = root / "repos" / "backend"
        sh("git", "clone", "-q", str(root / "origin.git"), str(backend))
        point_origin(backend, root / "origin.git", "example/sample-product-backend")  # パックの remote に合わせる
        sh("git", "config", "wt.basedir", ".worktrees", cwd=backend)
        sh("git", "config", "user.email", "t@example.com", cwd=backend)
        sh("git", "config", "user.name", "t", cwd=backend)
        (backend / ".gitignore").write_text(".worktrees/\n")
        (backend / "apps" / "foo").mkdir(parents=True)
        (backend / "apps" / "foo" / "__init__.py").write_text("")
        sh("git", "add", ".", cwd=backend)
        sh("git", "commit", "-q", "-m", "init", cwd=backend)
        sh("git", "push", "-q", "origin", "master", cwd=backend)
        self.backend = backend
        self.work = root / "notes" / "sample-product" / "design-docs" / "TASK-9001" / "works" / "sample-work"
        self.work.mkdir(parents=True)
        (self.work.parents[1] / "spec-changes.md").write_text(SPEC_CHANGES)
        # 要件のチケット（SAMPLE は REQ）の記録。資産計上の確かめ（test_requirement.py）のほかは、要件を実装しない work にする
        (self.work / "requirement.json").write_text(json.dumps({"none": "テストの work"}))
        # 設計の段で Jira に書く項目の記録。確かめは test_design_record.py（ほかのテストは書いた体にする）
        (self.work / "design-records.json").write_text(json.dumps({
            "設計チケット": {"ticket": "TASK-9000", "at": "t"}, "[DEV] バグ原因": {"ticket": "TASK-9000", "at": "t"}}))
        # テストチケットの成果物（因子・水準表とケース）。before-done の done_check が確かめる。確かめは test_steps.py
        write_test_ticket_run(self.work)
        # 画面の片付け（env destroy）は job の種類によらず呼ばれるので、本物の wt.sh に届かないよう記録だけする偽物を置く
        fake_wt = root / "fakewt" / "wt.sh"
        fake_wt.parent.mkdir()
        fake_wt.write_text('#!/bin/sh\necho "$*" >> "$FACTORY_WT_SLOTS.log"\n')
        fake_wt.chmod(0o755)
        self.env = {**os.environ, "FACTORY_ROOT": str(root), "FACTORY_CHECKS_DIR": str(self.checks),
                    "FACTORY_CONFIG": str(WORKSPACE / "factory/tests/fixtures/routing.json"),
                    "FACTORY_SKIP_TESTDB": "1", "FACTORY_DRY_REMOTE": "1",
                    "FACTORY_SKIP_TICKET_SYNC": "1",
                    "FACTORY_WT": str(fake_wt), "FACTORY_WT_SLOTS": str(root / "fakewt" / "slots.tsv")}

    def tearDown(self):
        self.tmp.cleanup()

    # ---- 道具 ----

    def set_checks(self, body):
        (self.checks / "backend.sh").write_text(body)

    def write_plan(self, task="calc", owned="apps/foo/*", extra=""):
        (self.work / "plan-be.md").write_text(PLAN.format(task=task, owned=owned) + extra)

    def job(self, *args, input=None):
        if args == ("approve-and-open",):
            # approver の APPROVE を経て、PR を出すところまで（作り直しで APPROVE を引き継ぐ場面は、テストで human-review を直接呼ぶ）
            r = self.job("advance", JOB_ID, "approving")
            if r.returncode != 0:
                return r
            d = self.work / "job" / "approve" / f"round-{self.state()['review_round']}"
            (d / "decision.md").write_text("APPROVE\n\n## Summary\n- よい\n")
            return self.job("advance", JOB_ID, "human-review")
        if args == ("gate-integration",):
            return sh("python3", str(GATE), JOB_ID, "--integration", env=self.env, check=False)
        return sh("python3", str(JOB), *args, env=self.env, check=False, input=input or "")

    def restamp(self):
        """テストが job.json を直接書き換えて状態を作る場面のために、ハッシュを今の中身に合わせる。"""
        path = self.work / "job" / "job.json"
        if path.exists():
            (self.work / "job" / "job.json.sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest() + "\n")

    def gate(self, task="calc"):
        return sh("python3", str(GATE), JOB_ID, task, env=self.env, check=False)

    def state(self):
        return json.loads((self.work / "job" / "job.json").read_text())

    def wt(self):
        return Path(self.state()["tasks"]["calc"]["worktree"])

    def commit(self, files, msg, raw=False):
        if not raw:
            msg = f"TASK-9002 {msg}"  # パックの禁止パターン（件名はチケット番号から始める）
        wt = self.wt()
        for path, body in files.items():
            (wt / path).parent.mkdir(parents=True, exist_ok=True)
            (wt / path).write_text(body)
        sh("git", "add", *files, cwd=wt)
        sh("git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", msg, cwd=wt)

    def write_build(self, status="STATUS: READY"):
        d = self.work / "job" / "tasks" / "calc"
        (d / "build.md").write_text(textwrap.dedent(f"""\
            {status}

            ## Summary
            - 足し算を足した

            ## テスト対応表

            | AC | テスト | 補足 |
            |---|---|---|
            | AC-1 | `apps/foo/tests/test_calc.py::CalcTest::test_add` | |
            """))
        (d / "pr.md").write_text(pr_md("TASK-9002", "足し算を足す"))

    def build_good(self):
        self.commit({"apps/foo/tests/__init__.py": "",
                     "apps/foo/tests/test_calc.py": "class CalcTest:\n    def test_add(self):\n        pass\n"},
                    "テストを足す")
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n"}, "足し算を足す")
        self.write_build()

    def start(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        r = self.job("task", JOB_ID, "calc", "build")
        self.assertEqual(r.returncode, 0, r.stderr)

    def to_reviewing(self):
        self.start()
        self.build_good()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"),
                     ("gate-integration",), ("advance", JOB_ID, "reviewing")):
            r = self.job(*args)
            self.assertEqual(r.returncode, 0, r.stderr)

    def finish_steps(self):
        """パックの before-done の skill（SAMPLE はテストチケット → feature 環境）を、設計セッションが順に回し終えたことにする。"""
        packs = Path(self.env.get("FACTORY_PRODUCTS") or WORKSPACE / "products")
        specs = json.loads((packs / "sample-product" / "product.json").read_text()).get("steps", {}).get("before-done") or []
        for spec in specs if isinstance(specs, list) else [specs]:
            r = self.job("step", JOB_ID, "before-done", "done", "--skill", spec["skill"], input=f"{spec['label']}: 済み\n")
            self.assertEqual(r.returncode, 0, r.stderr)

    def write_review(self, verdict, findings="なし"):
        d = self.work / "job" / "review" / f"round-{self.state()['review_round']}"
        d.mkdir(parents=True, exist_ok=True)
        for r in self.state()["reviewers"]:
            body = f"{verdict}\n\n## Summary\n- 見た\n\n## Findings\n{findings}\n" if r == "code" else \
                "VERDICT: PASS\n\n## Summary\n- 見た\n\n## Findings\nなし\n"
            (d / f"review-{r}.md").write_text(body)


class FactoryTest(FactoryCase):
    # ---- 設計ゲート ----

    def test_create_refuses_without_task_table(self):
        (self.work / "plan-be.md").write_text("## 受け入れ条件\n\n| AC | 受け入れ条件 |\n|---|---|\n| AC-1 | x |\n")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("タスク分割", r.stderr)

    def test_create_refuses_overlapping_owned_paths(self):
        self.write_plan(extra="| other | backend | release/TASK-9003 | origin/master | — | apps/foo/calc.py | AC-1 | TASK-9100 |\n")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("担当パスが重なる", r.stderr)

    def test_create_refuses_dependency_cycle(self):
        self.write_plan(task="a", extra=(
            "| b | backend | release/TASK-9003 | a | a | apps/bar/* | AC-1 | TASK-9100 |\n"))
        plan = (self.work / "plan-be.md").read_text().replace(
            "| a | backend | release/TASK-9002 | origin/master | — |", "| a | backend | release/TASK-9002 | b | b |")
        (self.work / "plan-be.md").write_text(plan)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("循環", r.stderr)

    def test_create_refuses_unassigned_ac(self):
        self.write_plan()
        plan = (self.work / "plan-be.md").read_text().replace("| AC-1 | 足し算ができる |", "| AC-1 | 足し算ができる |\n| AC-2 | 引き算ができる |")
        (self.work / "plan-be.md").write_text(plan)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("AC-2", r.stderr)

    def test_create_refuses_open_questions(self):
        self.write_plan()
        (self.work / "open-questions.md").write_text(
            "| ID | 問い | 仮決定 | 根拠 | 状態 | 決定 |\n|---|---|---|---|---|---|\n| P-1 | 丸めは？ | 切り捨て | x | 仮決定 | |\n")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("open-questions", r.stderr)

    def test_create_refuses_same_branch_twice_in_a_repo(self):
        self.write_plan(extra="| other | backend | release/TASK-9002 | origin/master | — | apps/bar/* | AC-1 | TASK-9100 |\n")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("タスクごとにブランチを分ける", r.stderr)

    def test_create_refuses_branch_used_by_open_job(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        other = self.work.parent / "other-work"
        other.mkdir()
        (other / "plan-be.md").write_text((self.work / "plan-be.md").read_text())
        r = self.job("create", "TASK-9001/other-work")
        self.assertEqual(r.returncode, 1)
        self.assertIn("終わっていない job TASK-9001/sample-work が使っている", r.stderr)

    def test_create_requires_spec_changes(self):
        (self.work.parents[1] / "spec-changes.md").unlink()
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("spec-changes.md", r.stderr)

    def test_create_freezes_spec_and_routes_by_risk(self):
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        job = self.state()
        self.assertEqual(job["risk"], "low")
        self.assertEqual(job["reviewers"], {"code": "sonnet", "comments": "sonnet"})
        self.assertTrue((self.work / "job" / "spec-v1" / "plan-be.md").exists())
        self.assertEqual(self.job("next", JOB_ID).stdout.split()[0:2], ["start", "calc"])

    # ---- タスクと gate ----

    def test_happy_path_to_done(self):
        self.to_reviewing()
        self.assertIn("review code sonnet", self.job("next", JOB_ID).stdout)
        self.write_review("VERDICT: PASS")
        self.assertEqual(self.job("advance", JOB_ID, "human-review").returncode, 1)  # approver を通してから
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.state()["tasks"]["calc"]["pr"].startswith("dry-run:release/TASK-9002→master"))
        self.finish_steps()
        self.assertEqual(self.job("advance", JOB_ID, "done").returncode, 0)

    def test_gate_refuses_to_start_without_commits_or_pr_body(self):
        self.start()
        self.write_build()
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 1)
        self.assertIn("コミットが無い", r.stderr)

    def test_gate_refuses_dirty_worktree(self):
        self.start()
        self.build_good()
        (self.wt() / "apps" / "foo" / "calc.py").write_text("x = 1\n")
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 1)
        self.assertIn("未コミット", r.stderr)

    def test_gate_fails_outside_owned_paths_and_without_red_first(self):
        self.start()
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n", "apps/bar.py": "x = 1\n"}, "まとめて")
        self.commit({"apps/foo/tests/__init__.py": "",
                     "apps/foo/tests/test_calc.py": "class CalcTest:\n    def test_add(self):\n        pass\n"}, "テスト")
        self.write_build()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 1)
        checks = (self.work / "job" / "tasks" / "calc" / "round-1" / "checks.md").read_text()
        self.assertTrue(checks.startswith("GATE: FAIL"))
        self.assertIn("apps/bar.py", checks)
        self.assertIn("テストだけのコミットが無い", checks)

    def test_gate_fails_when_ac_has_no_test(self):
        self.start()
        self.build_good()
        build = self.work / "job" / "tasks" / "calc" / "build.md"
        build.write_text(build.read_text().replace("| AC-1 |", "| AC外 |"))
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 1)
        self.assertIn("trace-ac", r.stdout)

    def test_gate_fail_loops_until_max_rounds_then_blocked(self):
        self.start()
        self.build_good()
        self.set_checks(CHECKS_NG)
        for n in range(1, 4):
            self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
            self.assertEqual(self.gate().returncode, 1)
            self.assertEqual(self.job("task", JOB_ID, "calc", "done").returncode, 1)
            if n < 3:
                r = self.job("task", JOB_ID, "calc", "build")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.commit({"apps/foo/calc.py": f"def add(a, b):\n    return a + b  # {n}\n"}, f"直す {n}")
        # 2 回続けて落ちた round から、直し方でなく前提を疑わせる
        rounds = self.work / "job" / "tasks" / "calc"
        self.assertNotIn("## 前提を疑う", (rounds / "round-1" / "checks.md").read_text())
        second = (rounds / "round-2" / "checks.md").read_text()
        self.assertIn("## 前提を疑う", second)
        self.assertIn("round 1 と round 2 の gate が続けて FAIL", second)
        self.assertIn("checks/backend.sh が exit", second.split("## 前提を疑う")[1])
        r = self.job("task", JOB_ID, "calc", "build")
        self.assertEqual(r.returncode, 1)
        self.assertIn("上限", r.stderr)
        self.assertEqual(self.job("task", JOB_ID, "calc", "blocked").returncode, 1)  # 理由が要る
        self.assertEqual(self.job("task", JOB_ID, "calc", "blocked", input="gate が 3 回落ちた").returncode, 0)
        self.assertEqual(self.state()["stage"], "needs-human")
        # 人が決めて feedback で戻すと、予算が戻り、round のディレクトリは上書きされない
        self.assertEqual(self.job("feedback", JOB_ID, input="checks を直した").returncode, 0)
        self.set_checks(CHECKS_OK)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.assertEqual(self.state()["tasks"]["calc"]["round"], 4)
        self.assertTrue((self.work / "job" / "tasks" / "calc" / "round-1" / "checks.md").exists())

    def test_done_refuses_when_head_moved_after_gate(self):
        self.start()
        self.build_good()
        self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(self.gate().returncode, 0)
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return b + a\n"}, "gate のあとに変えた")
        r = self.job("task", JOB_ID, "calc", "done")
        self.assertEqual(r.returncode, 1)
        self.assertIn("HEAD", r.stderr)

    # ---- レビューと人の指摘 ----

    def test_review_changes_sends_owning_task_back(self):
        self.to_reviewing()
        self.write_review("VERDICT: CHANGES", "1. apps/foo/calc.py:2 引数の型を見ていない")
        self.assertEqual(self.job("advance", JOB_ID, "human-review").returncode, 1)
        r = self.job("advance", JOB_ID, "building")
        self.assertEqual(r.returncode, 0, r.stderr)
        job = self.state()
        self.assertEqual(job["tasks"]["calc"]["stage"], "rework")
        self.assertEqual(job["review_round"], 2)
        self.assertIn("rebuild calc", self.job("next", JOB_ID).stdout)

    def test_feedback_resets_round_budget(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        self.job("approve-and-open")
        r = self.job("feedback", JOB_ID, input="エラーメッセージを日本語に")
        self.assertEqual(r.returncode, 0, r.stderr)
        job = self.state()
        self.assertEqual(job["stage"], "building")
        self.assertEqual((job["tasks"]["calc"]["stage"], job["tasks"]["calc"]["used"]), ("rework", 0))
        self.assertEqual(job["review_used"], 0)
        self.assertTrue((self.work / "job" / "feedback-1.md").exists())

    def test_rework_at_round_limit_can_be_blocked(self):
        self.to_reviewing()
        job = self.state()
        job["tasks"]["calc"]["used"] = 3
        (self.work / "job" / "job.json").write_text(json.dumps(job))
        self.restamp()
        self.write_review("VERDICT: CHANGES", "1. apps/foo/calc.py:2 直す")
        self.assertEqual(self.job("advance", JOB_ID, "building").returncode, 0)
        self.assertIn("block calc", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 1)
        self.assertEqual(self.job("task", JOB_ID, "calc", "blocked", input="周回の上限").returncode, 0)

    # ---- job の状態の改ざん ----

    def repair_on_tty(self, reason):
        """人が端末で repair-hash を打つ（stdin を擬似端末にして、理由を入力する）。"""
        import pty
        master, slave = pty.openpty()
        os.write(master, (reason + "\n").encode())
        try:
            return subprocess.run(["python3", str(JOB), "repair-hash", JOB_ID], stdin=slave, env=self.env,
                                  capture_output=True, text=True, timeout=30)
        finally:
            os.close(slave)
            os.close(master)

    def test_job_json_edited_outside_job_is_refused_until_repaired(self):
        self.start()
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"]["calc"]["stage"] = "done"
        path.write_text(json.dumps(job, ensure_ascii=False, indent=2) + "\n")
        for args in (("status", JOB_ID), ("next", JOB_ID)):
            r = self.job(*args)
            self.assertEqual(r.returncode, 1, args)
            self.assertIn("repair-hash", r.stderr)
        r = self.job("repair-hash", JOB_ID, input="確かめた\n")  # エージェント（端末なし）は受け入れられない
        self.assertEqual(r.returncode, 1)
        self.assertIn("端末", r.stderr)
        self.assertEqual(self.repair_on_tty("").returncode, 1)  # 理由が空
        r = self.repair_on_tty("git diff で stage だけの変更と確かめた")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.job("status", JOB_ID).returncode, 0)
        self.assertIn("repair-hash", json.dumps(self.state()["history"], ensure_ascii=False))
        self.assertIn("stage だけ", json.dumps(self.state()["history"], ensure_ascii=False))
        self.assertEqual(self.repair_on_tty("x").returncode, 1)  # 書き換えられていない

    def known_failure_on_tty(self, *args, reason=""):
        """人が端末で known-failure を打つ（stdin を擬似端末にして、理由を入力する）。"""
        import pty
        master, slave = pty.openpty()
        os.write(master, (reason + "\n").encode())
        try:
            return subprocess.run(["python3", str(JOB), "known-failure", JOB_ID, *args], stdin=slave, env=self.env,
                                  capture_output=True, text=True, timeout=30)
        finally:
            os.close(slave)
            os.close(master)

    def test_known_failure_is_recorded_only_by_a_human_with_a_full_name(self):
        self.start()
        name = "apps.takken.tests.test_x.TestX.test_upload"
        r = self.job("known-failure", JOB_ID, name, input="master の既存の不具合\n")  # エージェント（端末なし）は打てない
        self.assertEqual(r.returncode, 1)
        self.assertIn("端末", r.stderr)
        self.assertEqual(self.known_failure_on_tty("test_upload", reason="x").returncode, 1)  # メソッド名だけ
        self.assertEqual(self.known_failure_on_tty(name, reason="").returncode, 1)  # 理由が空
        r = self.known_failure_on_tty(name, reason="master の既存の不具合。TASK-214 で直す")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([k["test"] for k in self.state()["known_failures"]], [name])
        self.assertIn("TASK-214", self.state()["known_failures"][0]["reason"])
        self.assertEqual(self.known_failure_on_tty(name, reason="x").returncode, 1)  # 記録済み
        self.assertEqual(self.known_failure_on_tty(name, "--remove").returncode, 0)
        self.assertEqual(self.state()["known_failures"], [])
        self.assertEqual(self.known_failure_on_tty(name, "--remove").returncode, 1)  # 記録が無い

    def test_watch_tells_the_human_and_status_lists_the_rest(self):
        self.start()
        path = self.work / "job" / "job.json"
        path.write_text(path.read_text().replace('"stage": "building"', '"stage": "done"', 1))
        out = self.job("watch", "--once").stdout
        self.assertIn(f"{JOB_ID} TAMPERED", out)
        self.assertNotIn("TAMPERED", self.job("watch", "--once").stdout)  # 同じ書き換えは 1 回だけ
        r = self.job("status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("外で書き換えられた", r.stdout)

    def gate_fail_then_rebuild(self):
        self.set_checks(CHECKS_NG)
        self.assertNotEqual(self.gate().returncode, 0)
        r = self.job("task", JOB_ID, "calc", "build")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_decisions_tsv_rows_removed_are_refused_at_next_gate(self):
        self.start()
        self.build_good()
        log = self.work / "job" / "tasks" / "calc" / "decisions.tsv"
        log.write_text("t1\tbuild\t一\tなぜ\t証拠\t結果\nt2\tbuild\t二\tなぜ\t証拠\t結果\n")
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        self.gate_fail_then_rebuild()
        log.write_text(log.read_text().splitlines(True)[1])  # 1 行目を消す
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 1)
        self.assertIn("decisions.tsv", r.stderr)
        self.assertEqual(self.state()["tasks"]["calc"]["stage"], "build")

    def test_decisions_tsv_rewritten_row_is_refused_but_appended_row_passes(self):
        self.start()
        self.build_good()
        log = self.work / "job" / "tasks" / "calc" / "decisions.tsv"
        log.write_text("t1\tbuild\t一\tなぜ\t証拠\t結果\n")
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        self.gate_fail_then_rebuild()
        log.write_text(log.read_text() + "t2\tbuild\t訂正\tなぜ\t証拠\t結果\n")  # 足しただけ
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        self.gate_fail_then_rebuild()
        log.write_text(log.read_text().replace("一", "書き換え"))
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 1)
        self.assertIn("decisions.tsv", r.stderr)

    def test_create_refuses_unassigned_ac_in_plan_without_tasks(self):
        self.write_plan()
        (self.work / "plan-fe-console.md").write_text(
            "## 受け入れ条件\n\n| AC | 受け入れ条件 |\n|---|---|\n| AC-9 | 画面に出る |\n")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("AC-9", r.stderr)

    def test_gate_fails_on_added_protected_file(self):
        self.write_plan(owned="apps/foo/*, .github/*")
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.build_good()
        self.commit({".github/workflows/x.yml": "on: push\n"}, "CI を足す")
        self.job("task", JOB_ID, "calc", "gate")
        r = self.gate()
        self.assertEqual(r.returncode, 1)
        self.assertIn("保護パス", r.stdout)

    def test_gate_reads_compact_ac_table(self):
        self.write_plan()
        plan = (self.work / "plan-be.md").read_text().replace("| AC-1 | 足し算ができる |", "|AC-1|足し算ができる|")
        (self.work / "plan-be.md").write_text(plan)
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.build_good()
        self.job("task", JOB_ID, "calc", "gate")
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout)

    def prior_work_branch(self, files):
        """Generic regression contract; fixtures are fictional."""
        sh("git", "checkout", "-q", "-b", "release/TASK-9002", cwd=self.backend)
        for path, body in files.items():
            (self.backend / path).parent.mkdir(parents=True, exist_ok=True)
            (self.backend / path).write_text(body)
        sh("git", "add", *files, cwd=self.backend)
        sh("git", "commit", "-q", "-m", "TASK-9002 前の work", cwd=self.backend)
        sh("git", "checkout", "-q", "master", cwd=self.backend)

    def checks_md(self):
        return (self.work / "job" / "tasks" / "calc" / "round-1" / "checks.md").read_text()

    def test_reused_branch_does_not_count_previous_work_tests_or_paths(self):
        # BUG-199 round 1 の形: 前の work のテストが「追加テスト」に入る・前の work の担当パスの外が「担当パスの外」に入る
        self.prior_work_branch({"apps/foo/tests/__init__.py": "",
                                "apps/foo/tests/test_prev.py": "def test_prev_work():\n    pass\n",
                                "apps/bar.py": "x = 1\n"})
        self.start()
        self.assertTrue(self.state()["tasks"]["calc"]["start"])
        self.build_good()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        checks = self.checks_md()
        self.assertIn("追加テスト 1 件", checks)
        self.assertNotIn("apps/bar.py", checks)

    def test_reused_branch_with_existing_worktree_records_start(self):
        # 人が使い回すブランチの worktree をすでに持っている（git wt で切った）ときも、前の work を差分に入れない
        self.prior_work_branch({"apps/foo/tests/__init__.py": "",
                                "apps/foo/tests/test_prev.py": "def test_prev_work():\n    pass\n",
                                "apps/bar.py": "x = 1\n"})
        sh("git", "worktree", "add", "-q", str(self.root / "human-wt"), "release/TASK-9002", cwd=self.backend)
        self.start()
        task = self.state()["tasks"]["calc"]
        self.assertEqual(Path(task["worktree"]).resolve(), (self.root / "human-wt").resolve())
        start = task["start"]
        self.build_good()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("apps/bar.py", self.checks_md())
        self.assertEqual(self.state()["tasks"]["calc"]["start"], start)  # 作り直しで動かさない

    def test_review_brief_uses_job_start_for_reused_branch(self):
        # TASK-6674 の形: PR の向き先から差分を取ると、前の work のファイルまでレビュアーが指摘する
        self.prior_work_branch({"apps/bar.py": "x = 1\n"})
        self.to_reviewing()
        start = self.state()["tasks"]["calc"]["start"]
        out = self.job("brief", JOB_ID, "review", "code").stdout
        self.assertIn(f"Base: {start}", out)
        self.assertIn("Owned: ", out)
        self.assertIn("Notes に書く", out)

    def test_review_brief_uses_base_for_new_branch(self):
        self.to_reviewing()
        t = self.state()["tasks"]["calc"]
        self.assertIn(f"Base: {t['base']}.", self.job("brief", JOB_ID, "review", "code").stdout)

    def test_new_branch_has_no_start(self):
        self.start()
        self.assertNotIn("start", self.state()["tasks"]["calc"])

    def test_base_moving_ahead_does_not_count_removed_tests_as_added(self):
        # BUG-199 round 3 の形: 起点が先に進んでテストを消した（ブランチは古い版を持っている）
        self.commit_master({"apps/foo/tests/__init__.py": "", "apps/foo/tests/test_old.py": "def test_old():\n    pass\n"})
        self.start()
        self.build_good()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        self.set_checks(CHECKS_NG)
        self.assertNotEqual(self.gate().returncode, 0)
        self.commit_master({}, remove=["apps/foo/tests/test_old.py"])
        self.set_checks(CHECKS_OK)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)  # 起点を取り直す
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b  # 2\n"}, "直す")
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("追加テスト 1 件", (self.work / "job" / "tasks" / "calc" / "round-2" / "checks.md").read_text())

    def commit_master(self, files, remove=()):
        clone = self.root / "other"
        if not clone.exists():
            sh("git", "clone", "-q", str(self.root / "origin.git"), str(clone))
        sh("git", "pull", "-q", "origin", "master", cwd=clone)
        for path, body in files.items():
            (clone / path).parent.mkdir(parents=True, exist_ok=True)
            (clone / path).write_text(body)
        for path in remove:
            sh("git", "rm", "-q", path, cwd=clone)
        sh("git", "add", "-A", cwd=clone)
        sh("git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "master", cwd=clone)
        sh("git", "push", "-q", "origin", "master", cwd=clone)

    def test_practice_job_never_pushes_or_opens_prs(self):
        self.write_plan()
        self.env.pop("FACTORY_DRY_REMOTE")
        self.assertEqual(self.job("create", JOB_ID, "--practice").returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.build_good()
        self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(self.gate().returncode, 0)
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"), ("gate-integration",),
                     ("advance", JOB_ID, "reviewing")):
            self.assertEqual(self.job(*args).returncode, 0)
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.state()["tasks"]["calc"]["pr"].startswith("dry-run:"))
        remote = sh("git", "ls-remote", "--heads", str(self.root / "origin.git")).stdout
        self.assertNotIn("TASK-9002", remote)  # push していない

    def test_illegal_job_transition_is_refused(self):
        self.write_plan()
        self.job("create", JOB_ID)
        r = self.job("advance", JOB_ID, "human-review")
        self.assertEqual(r.returncode, 1)
        self.assertIn("動かせない", r.stderr)


if __name__ == "__main__":
    unittest.main()
