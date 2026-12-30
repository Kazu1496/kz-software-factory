"""job cleanup のテスト。done の job の worktree・ブランチ・テスト DB を消し、push していない人の作業は残す。

実行: python3 -m unittest factory.tests.test_cleanup（ワークスペースのルートで）
"""

import json
import shutil
import unittest

from factory.tests.test_factory import JOB, JOB_ID, WORKSPACE, FactoryCase, sh

TASK_BRANCH = "release/TASK-9002"
INTEG_BRANCH = "factory/TASK-9001-sample-work"
REAL_PR = "https://github.com/example/backend/pull/1"


class CleanupTest(FactoryCase):
    def setUp(self):
        super().setUp()
        # 消す時点の環境変数ではなく、job に残った事実で決めることを確かめるため、cleanup は DRY を外して流す
        self.real_env = {k: v for k, v in self.env.items() if k != "FACTORY_DRY_REMOTE"}

    def to_done(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.finish_steps()
        r = self.job("advance", JOB_ID, "done")
        self.assertEqual(r.returncode, 0, r.stderr)

    def edit_job(self, **task_fields):
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["practice"] = task_fields.pop("practice", job["practice"])
        job["tasks"]["calc"].update(task_fields)
        path.write_text(json.dumps(job, ensure_ascii=False))
        self.restamp()

    def cleanup(self, env=None):
        return sh("python3", str(JOB), "cleanup", JOB_ID, env=env or self.real_env, check=False)

    def branches(self):
        return sh("git", "branch", "--format=%(refname:short)", cwd=self.backend).stdout.split()

    def worktrees(self):
        return sh("git", "worktree", "list", "--porcelain", cwd=self.backend).stdout

    def test_refuses_before_done(self):
        self.to_reviewing()
        r = self.cleanup()
        self.assertEqual(r.returncode, 1)
        self.assertIn("done か abandoned の job だけ", r.stderr)
        self.assertIn(TASK_BRANCH, self.branches())

    def test_removes_branches_the_dry_job_made(self):
        self.to_done()
        self.assertTrue(self.state()["tasks"]["calc"]["created_branch"])
        self.assertIn("cleanup", self.job("next", JOB_ID).stdout)
        r = self.cleanup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.branches(), ["master"])
        self.assertNotIn(".worktrees", self.worktrees())
        self.assertIn(f"backend: {INTEG_BRANCH}", r.stdout)
        self.assertTrue(self.state()["cleaned"])
        self.assertIn("none", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.cleanup().returncode, 0)  # 2 回目は何も無い

    def test_practice_job_removes_its_own_unpushed_branch(self):
        self.to_done()
        self.edit_job(practice=True, pr=REAL_PR)
        r = self.cleanup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.branches(), ["master"])

    def test_keeps_unpushed_branch_of_real_job(self):
        self.to_done()
        self.edit_job(pr=REAL_PR)
        r = self.cleanup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"残した: backend: {TASK_BRANCH}", r.stdout)
        self.assertEqual(self.branches(), ["master", TASK_BRANCH])
        self.assertNotIn(".worktrees", self.worktrees())
        # push してあれば消す
        sh("git", "push", "-q", "origin", TASK_BRANCH, cwd=self.backend)
        r = self.cleanup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.branches(), ["master"])

    def test_keeps_branch_ahead_of_origin(self):
        self.to_done()
        self.edit_job(pr=REAL_PR)
        sh("git", "push", "-q", "origin", TASK_BRANCH, cwd=self.wt())
        self.commit({"apps/foo/later.py": "y = 2\n"}, "push のあとの修正")
        r = self.cleanup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(TASK_BRANCH, self.branches())
        self.assertNotIn(INTEG_BRANCH, self.branches())

    def test_practice_job_keeps_branch_it_reused(self):
        """練習の job でも、前からあった（人の）ブランチは強制削除しない。"""
        sh("git", "branch", TASK_BRANCH, cwd=self.backend)
        self.to_done()
        self.assertNotIn("created_branch", self.state()["tasks"]["calc"])
        self.edit_job(practice=True)
        r = self.cleanup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(TASK_BRANCH, self.branches())

    def test_refuses_branch_checked_out_in_main_and_deletes_nothing(self):
        self.to_done()
        sh("git", "wt", "-d", TASK_BRANCH, cwd=self.backend)  # worktree だけ消える（未マージ）
        sh("git", "checkout", "-q", TASK_BRANCH, cwd=self.backend)
        r = self.cleanup()
        self.assertEqual(r.returncode, 1)
        self.assertIn("メインのチェックアウト", r.stderr)
        self.assertIn(INTEG_BRANCH, self.branches())
        self.assertNotIn("cleaned", self.state())

    def test_abandon_then_cleanup(self):
        self.to_reviewing()
        self.assertEqual(self.job("abandon", JOB_ID, input="").returncode, 1)  # 理由が要る
        r = self.job("abandon", JOB_ID, input="タスク分割を直して設計からやり直す")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["stage"], "abandoned")
        self.assertIn("cleanup", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("abandon", JOB_ID, input="もう一度").returncode, 1)
        self.assertEqual(self.job("answer", JOB_ID, "Q-1", input="x").returncode, 1)
        r = self.cleanup()
        self.assertEqual(r.returncode, 0, r.stderr)
        # PR を出す前（reviewing）に取り下げた job は push していないので、作業のブランチは残す。統合ブランチは消す
        self.assertEqual(self.branches(), ["master", TASK_BRANCH])
        self.assertIn(f"残した: backend: {TASK_BRANCH}", r.stdout)

    def test_refuses_dirty_worktree_and_deletes_nothing(self):
        self.to_done()
        (self.wt() / "apps" / "foo" / "wip.py").write_text("x = 1\n")
        r = self.cleanup()
        self.assertEqual(r.returncode, 1)
        self.assertIn("未コミットの変更", r.stderr)
        self.assertIn(TASK_BRANCH, self.branches())
        self.assertIn(INTEG_BRANCH, self.branches())
        self.assertNotIn("cleaned", self.state())
        self.assertIn("cleanup", self.job("next", JOB_ID).stdout)

    def test_drops_each_test_db_once(self):
        products = self.root / "products"
        shutil.copytree(WORKSPACE / "products" / "sample-product", products / "sample-product")
        calls = self.root / "testdb-calls"
        (products / "sample-product" / "adapters" / "testdb.sh").write_text(f'echo "$@" >> {calls}\n')
        self.env["FACTORY_PRODUCTS"] = str(products)
        self.env.pop("FACTORY_SKIP_TESTDB")
        self.to_done()
        env = {k: v for k, v in self.env.items() if k != "FACTORY_DRY_REMOTE"}
        r = self.cleanup(env)
        self.assertEqual(r.returncode, 0, r.stderr)
        drops = [line for line in calls.read_text().splitlines() if line.startswith("--drop")]
        self.assertEqual(drops, ["--drop sample_task9001_calc", "--drop sample_task9001_sample_work_int"])

    def test_drops_attackers_test_dbs(self):
        products = self.root / "products"
        shutil.copytree(WORKSPACE / "products" / "sample-product", products / "sample-product")
        calls = self.root / "testdb-calls"
        (products / "sample-product" / "adapters" / "testdb.sh").write_text(f'echo "$@" >> {calls}\n')
        self.env["FACTORY_PRODUCTS"] = str(products)
        self.env.pop("FACTORY_SKIP_TESTDB")
        self.to_done()
        job = self.state()
        job["reviewers"]["adversarial"] = "opus"
        job["attackers"] = ["input", "state"]
        (self.work / "job" / "job.json").write_text(json.dumps(job, ensure_ascii=False))
        self.restamp()
        env = {k: v for k, v in self.env.items() if k != "FACTORY_DRY_REMOTE"}
        r = self.cleanup(env)
        self.assertEqual(r.returncode, 0, r.stderr)
        drops = [line for line in calls.read_text().splitlines() if line.startswith("--drop")]
        self.assertEqual(drops, ["--drop sample_task9001_calc", "--drop sample_task9001_calc_atk_input",
                                 "--drop sample_task9001_calc_atk_state", "--drop sample_task9001_sample_work_int"])


if __name__ == "__main__":
    unittest.main()
