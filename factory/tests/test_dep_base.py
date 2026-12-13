"""依存先の未マージの PR の上に積むタスク（起点 `origin/<ブランチ> #<PR>`）と、retarget のテスト。

gh は呼ばない: PATH の先頭に置いた偽の gh が、用意した PR の JSON（pr.json）を返す。
実行: PYTHONPATH=factory/tests python3 -m unittest factory.tests.test_dep_base（ワークスペースのルートで）
"""

import json
import os
import stat
from pathlib import Path

from factory.tests.test_factory import JOB_ID, PLAN, FactoryCase, sh

FAKE_GH = """#!/bin/sh
echo "$*" >> "$FAKE_GH_DIR/calls.log"
if [ "$1 $2" = "pr view" ]; then
  f="$FAKE_GH_DIR/pr-$3.json"
  [ -f "$f" ] || f="$FAKE_GH_DIR/pr.json"
  [ -f "$f" ] || exit 1
  cat "$f"
  exit 0
fi
exit 0
"""

DEP = "release/TASK-222"


class DepBaseTest(FactoryCase):
    def setUp(self):
        super().setUp()
        self.gh = Path(self.tmp.name) / "fake-gh"
        self.gh.mkdir()
        (self.gh / "gh").write_text(FAKE_GH)
        (self.gh / "gh").chmod((self.gh / "gh").stat().st_mode | stat.S_IEXEC)
        self.env["PATH"] = f"{self.gh}{os.pathsep}{self.env['PATH']}"
        self.env["FAKE_GH_DIR"] = str(self.gh)
        # 依存先の PR のブランチ（master から 1 コミット進んだもの）
        self.push_dep(DEP, "base.py")

    def push_dep(self, branch, name):
        sh("git", "switch", "-q", "-c", branch, "master", cwd=self.backend)
        (self.backend / "apps" / "foo" / name).write_text("BASE = 1\n")
        sh("git", "add", ".", cwd=self.backend)
        sh("git", "commit", "-q", "-m", f"依存先 {branch}", cwd=self.backend)
        sh("git", "push", "-q", "origin", branch, cwd=self.backend)
        sh("git", "switch", "-q", "master", cwd=self.backend)

    def merge_dep(self, branch):
        sh("git", "pull", "-q", "--ff-only", "origin", "master", cwd=self.backend)
        sh("git", "merge", "-q", "--no-ff", "--no-edit", f"origin/{branch}", cwd=self.backend)
        sh("git", "push", "-q", "origin", "master", cwd=self.backend)

    def set_pr(self, state="OPEN", head=DEP, base="master", number=None):
        (self.gh / (f"pr-{number}.json" if number else "pr.json")).write_text(json.dumps(
            {"state": state, "headRefName": head, "baseRefName": base, "url": f"https://github.com/o/backend/pull/{number or 42}"}))

    def mark_done(self, tid="calc"):
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"][tid]["stage"] = "done"
        path.write_text(json.dumps(job))
        self.restamp()

    def plan_on(self, base_cell):
        (self.work / "plan-be.md").write_text(PLAN.format(task="calc", owned="apps/foo/*").replace(
            "| origin/master | — |", f"| {base_cell} | — |"))

    def test_create_accepts_open_dependency_pr(self):
        self.set_pr()
        self.plan_on(f"origin/{DEP} #42")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        t = self.state()["tasks"]["calc"]
        self.assertEqual(t["base_spec"], f"origin/{DEP}")
        self.assertEqual(t["base_prs"][0]["into"], "master")
        self.assertEqual(t["base_prs"][0]["url"], "https://github.com/o/backend/pull/42")
        r = self.job("task", JOB_ID, "calc", "build")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.wt() / "apps" / "foo" / "base.py").exists())  # 依存先の上に切った

    def test_create_accepts_pr_url_in_parens(self):
        self.set_pr()
        self.plan_on(f"origin/{DEP}（https://github.com/o/backend/pull/42）")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_create_refuses_branch_without_pr(self):
        self.plan_on(f"origin/{DEP}")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("#<PR の番号>", r.stderr)

    def test_create_refuses_merged_or_mismatched_pr(self):
        self.plan_on(f"origin/{DEP} #42")
        self.set_pr(state="MERGED")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("マージ済み。起点から外す（ほかに無ければ origin/master）", r.stderr)
        self.set_pr(head="release/TASK-221")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("PR #42 のブランチは release/TASK-221", r.stderr)
        self.set_pr(state="CLOSED")
        self.assertIn("開いていない", self.job("create", JOB_ID).stderr)

    def test_create_refuses_pr_on_regular_base(self):
        self.set_pr()
        self.plan_on("origin/master #42")
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("PR を添えられる起点", r.stderr)

    def test_retarget_after_dependency_merged(self):
        self.set_pr()
        self.plan_on(f"origin/{DEP} #42")
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.commit({"apps/foo/calc.py": "def add(a, b):\n    return a + b\n"}, "足し算")
        r = self.job("retarget", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("作業中", r.stderr)  # build の間は載せ替えない
        self.mark_done()
        r = self.job("retarget", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("まだマージされていない", r.stderr)
        self.merge_dep(DEP)
        self.set_pr(state="MERGED")
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["verified"] = {"approve": {"round": 1, "spec": job["spec_version"]}}  # 前に通った検証の記録
        path.write_text(json.dumps(job))
        self.restamp()
        r = self.job("retarget", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        # 依存先をそのまま取り込んだだけで、タスクの差分（patch-id）は同じなので、通った検証の記録を残す
        self.assertEqual(self.state()["verified"]["approve"]["round"], 1)
        self.assertIn("差分（patch-id）は同じ", r.stdout)
        t = self.state()["tasks"]["calc"]
        self.assertEqual((t["base_spec"], t["base"]), ("origin/master", "origin/master"))
        self.assertTrue(t["base_prs"][0]["retargeted"])
        merged = sh("git", "merge-base", "--is-ancestor", "origin/master", "HEAD", cwd=self.wt(), check=False)
        self.assertEqual(merged.returncode, 0)  # master を取り込んだ
        self.assertEqual(self.job("retarget", JOB_ID).returncode, 1)  # 二度目は無い

    def test_retarget_drops_verified_when_patch_changes(self):
        # 依存先のファイルを複数行にしておき、タスクはその 1 行目を変える
        sh("git", "switch", "-q", DEP, cwd=self.backend)
        (self.backend / "apps" / "foo" / "base.py").write_text("A = 1\nB = 1\nC = 1\nD = 1\nE = 1\nF = 1\n")
        sh("git", "commit", "-q", "-am", "依存先を複数行に", cwd=self.backend)
        sh("git", "push", "-q", "origin", DEP, cwd=self.backend)
        sh("git", "switch", "-q", "master", cwd=self.backend)
        self.set_pr()
        self.plan_on(f"origin/{DEP} #42")
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.commit({"apps/foo/base.py": "A = 2\nB = 1\nC = 1\nD = 1\nE = 1\nF = 1\n"}, "A を変える")
        self.mark_done()
        # 依存先がマージの前に直された（タスクの差分の前後の行が変わる。衝突はしない）
        sh("git", "switch", "-q", DEP, cwd=self.backend)
        (self.backend / "apps" / "foo" / "base.py").write_text("A = 1\nB = 1\nC = 9\nD = 1\nE = 1\nF = 1\n")
        sh("git", "commit", "-q", "-am", "依存先の指摘を直す", cwd=self.backend)
        sh("git", "push", "-q", "origin", DEP, cwd=self.backend)
        sh("git", "switch", "-q", "master", cwd=self.backend)
        self.merge_dep(DEP)
        self.set_pr(state="MERGED")
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["verified"] = {"approve": {"round": 1, "spec": job["spec_version"]}}
        path.write_text(json.dumps(job))
        self.restamp()
        r = self.job("retarget", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("差分が変わった", r.stdout)
        self.assertNotIn("verified", self.state())  # 差分が変わったので、次の作り直しでは検証を流し直す
        self.assertEqual((self.wt() / "apps" / "foo" / "base.py").read_text(),
                         "A = 2\nB = 1\nC = 9\nD = 1\nE = 1\nF = 1\n")

    def test_retarget_refuses_without_dependency(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        r = self.job("retarget", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("載せ替えるタスクが無い", r.stderr)

    # ---- 複数の依存先 ----

    def multi(self):
        self.push_dep("release/TASK-223", "other.py")
        self.set_pr(number=42)
        self.set_pr(head="release/TASK-223", number=43)
        self.plan_on(f"origin/{DEP} #42, origin/release/TASK-223 #43")

    def test_create_and_build_on_multiple_dependency_prs(self):
        self.multi()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        t = self.state()["tasks"]["calc"]
        self.assertEqual(t["base_spec"], "origin/master")
        self.assertEqual([bp["number"] for bp in t["base_prs"]], [42, 43])
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        t = self.state()["tasks"]["calc"]
        self.assertEqual(t["base"], "factory/base-TASK-9001-sample-work-calc")  # 2 本を取り込んだローカルの起点
        for name in ("base.py", "other.py"):
            self.assertTrue((self.wt() / "apps" / "foo" / name).exists())
        self.commit({"apps/foo/calc.py": "X = 1\n"}, "足し算")
        ahead = sh("git", "rev-list", "--count", f"{t['base']}..HEAD", cwd=self.wt()).stdout.strip()
        self.assertEqual(ahead, "1")  # gate が見るのは自分のコミットだけ

    def requeue_and_build(self):
        """worktree を作るところからもう一度通す（job を作り直して、残っている worktree を使い回すとき）。"""
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"]["calc"]["stage"] = "queued"
        path.write_text(json.dumps(job))
        self.restamp()
        r = self.job("task", JOB_ID, "calc", "build")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_rebuild_keeps_synth_base_and_appends_updated_dependency(self):
        self.multi()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        name = self.state()["tasks"]["calc"]["base"]
        rev = lambda: sh("git", "rev-parse", name, cwd=self.backend).stdout.strip()
        first = rev()
        self.commit({"apps/foo/calc.py": "X = 1\n"}, "足し算")
        self.requeue_and_build()
        self.assertEqual(rev(), first)  # 取り込み済みなら作り直さない（ハッシュが変わらない）
        # 依存先にコミットが足された: 今の起点の上にマージを足す
        sh("git", "switch", "-q", DEP, cwd=self.backend)
        (self.backend / "apps" / "foo" / "base2.py").write_text("B = 1\n")
        sh("git", "add", ".", cwd=self.backend)
        sh("git", "commit", "-q", "-m", "依存先の更新", cwd=self.backend)
        sh("git", "push", "-q", "origin", DEP, cwd=self.backend)
        sh("git", "switch", "-q", "master", cwd=self.backend)
        self.requeue_and_build()
        self.assertNotEqual(rev(), first)
        self.assertEqual(sh("git", "merge-base", "--is-ancestor", first, name, cwd=self.backend, check=False).returncode, 0)
        self.assertEqual(sh("git", "merge-base", "--is-ancestor", f"origin/{DEP}", name, cwd=self.backend,
                            check=False).returncode, 0)

    def test_integration_starts_from_synth_base(self):
        self.multi()
        out = Path(self.tmp.name) / "integration-diff.txt"
        self.set_checks(f'git diff --name-only "$1"...HEAD > {out}\n')
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.build_good()
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"), ("gate-integration",)):
            r = self.job(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        synth = self.state()["tasks"]["calc"]["synth_base"]
        self.assertEqual(self.state()["integration"]["bases"]["backend"], synth)
        changed = out.read_text().split()
        self.assertIn("apps/foo/calc.py", changed)
        self.assertNotIn("apps/foo/base.py", changed)  # 依存先の差分は統合の差分に入れない
        self.assertNotIn("apps/foo/other.py", changed)
        # needs-human から、タスクを作り直さずに統合をやり直せる
        self.assertEqual(self.job("advance", JOB_ID, "needs-human", input="統合をやり直す\n").returncode, 0)
        r = self.job("advance", JOB_ID, "integrating")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["integration_round"], 2)
        self.assertEqual(self.job("gate-integration").returncode, 0)

    def test_create_refuses_multiple_prs_into_different_bases(self):
        self.multi()
        self.set_pr(head="release/TASK-223", base="develop", number=43)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("マージ先がそろって", r.stderr)

    def test_retarget_multiple_dependencies_one_by_one(self):
        self.multi()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.commit({"apps/foo/calc.py": "X = 1\n"}, "足し算")
        self.mark_done()
        r = self.job("retarget", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("まだマージされていない", r.stderr)
        # 1 本目がマージされた
        self.merge_dep(DEP)
        self.set_pr(state="MERGED", number=42)
        r = self.job("retarget", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("残り #43", r.stdout)
        t = self.state()["tasks"]["calc"]
        self.assertEqual(t["base"], "factory/base-TASK-9001-sample-work-calc")
        ahead = sh("git", "rev-list", "--count", f"{t['base']}..HEAD", cwd=self.wt()).stdout.strip()
        self.assertEqual(ahead, "2")  # 自分のコミットと、master を取り込んだマージ
        # 2 本目もマージされた
        self.merge_dep("release/TASK-223")
        self.set_pr(state="MERGED", head="release/TASK-223", number=43)
        r = self.job("retarget", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        t = self.state()["tasks"]["calc"]
        self.assertEqual((t["base_spec"], t["base"]), ("origin/master", "origin/master"))
        self.assertNotIn("synth_base", t)
        gone = sh("git", "rev-parse", "--verify", "--quiet", "refs/heads/factory/base-TASK-9001-sample-work-calc",
                  cwd=self.backend, check=False)
        self.assertNotEqual(gone.returncode, 0)  # 取り込んだ起点のブランチを消した

    def test_create_refuses_conflicting_dependencies(self):
        self.multi()
        sh("git", "switch", "-q", "release/TASK-223", cwd=self.backend)
        (self.backend / "apps" / "foo" / "base.py").write_text("BASE = 2\n")  # 1 本目と同じファイルを違う中身で足す
        sh("git", "add", ".", cwd=self.backend)
        sh("git", "commit", "-q", "-m", "衝突", cwd=self.backend)
        sh("git", "push", "-q", "origin", "release/TASK-223", cwd=self.backend)
        sh("git", "switch", "-q", "master", cwd=self.backend)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("まとめて取り込めない", r.stderr)
        self.assertIn("apps/foo/base.py", r.stderr)
