"""Generic regression contract; fixtures are fictional."""

import json

from factory.lib import product as P
from factory.tests.test_factory import JOB_ID, PLAN, WORKSPACE, FactoryCase, pr_md, sh


class PrTicketTest(FactoryCase):
    def write_pr(self, text):
        (self.work / "job" / "tasks" / "calc" / "pr.md").write_text(text)

    def gate_refusal(self, text):
        self.start()
        self.build_good()
        self.write_pr(text)
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 1, r.stdout)
        return r.stderr

    def test_create_refuses_branch_with_slug_suffix(self):
        (self.work / "plan-be.md").write_text(PLAN.format(task="calc", owned="apps/foo/*")
                                              .replace("release/TASK-9002", "release/TASK-9001-sample-work"))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("-<slug> を付けない", r.stderr)

    def create_with_note(self, note):
        (self.work / "plan-be.md").write_text(PLAN.format(task="calc", owned="apps/foo/*") + "\n" + note + "\n")
        return self.job("create", JOB_ID)

    def test_create_refuses_plan_pr_title_not_in_pack_shape_whatever_the_phrasing(self):
        """Generic regression contract; fixtures are fictional."""
        for note in ("pr.md の 1 行目は「TASK-9002 入力フォームの数値を直す」",
                     "PR タイトルは『TASK-9002 変更を一行』とする",
                     "タイトル: `TASK-9002 変更を一行`"):
            with self.subTest(note=note):
                r = self.create_with_note(note)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("PR タイトルの候補", r.stderr)
                self.assertIn("<案件名>", r.stderr)

    def test_create_ignores_commit_subject_examples_in_plan(self):
        r = self.create_with_note("コミットの件名は `TASK-9002 fix: 足し算を直す` の形にする")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_create_accepts_plan_pr_title_in_pack_shape(self):
        r = self.create_with_note("pr.md の 1 行目は「TASK-9002 計算>足し算>足し算を足す」")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_task_ticket_comes_from_branch_and_reaches_builder(self):
        self.start()
        self.assertEqual(self.state()["ticket"], "TASK-9001")
        self.assertEqual(self.state()["tasks"]["calc"]["ticket"], "TASK-9002")
        r = self.job("brief", JOB_ID, "calc")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Ticket: TASK-9002", r.stdout)

    def test_gate_accepts_pr_in_pack_shape(self):
        self.start()
        self.build_good()
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_gate_refuses_title_with_job_name(self):
        err = self.gate_refusal(pr_md("TASK-9002", "足し算を足す").replace("# TASK-9002", "# TASK-9001-sample-work TASK-9002"))
        self.assertIn("TASK-9001-sample-work", err)

    def test_gate_refuses_title_with_job_ticket(self):
        err = self.gate_refusal(pr_md("TASK-9002", "足し算を足す").replace("# TASK-9002", "# TASK-9001"))
        self.assertIn("チケットは TASK-9002", err)

    def test_gate_refuses_link_with_branch_like_key(self):
        err = self.gate_refusal(pr_md("TASK-9002", "足し算を足す").replace("browse/TASK-9002", "browse/TASK-9002-calc")
                                + "関連: https://tickets.example.com/browse/TASK-9002\n")
        self.assertIn("'TASK-9002-calc'", err)

    def test_gate_refuses_missing_ticket_link(self):
        err = self.gate_refusal(pr_md("TASK-9002", "足し算を足す").replace("browse/TASK-9002", "browse/TASK-9001"))
        self.assertIn("リンク https://tickets.example.com/browse/TASK-9002 が無い", err)

    def test_opening_prs_refuses_pr_md_broken_after_gate(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        self.write_pr(pr_md("TASK-9002", "足し算を足す").replace("# TASK-9002", "# TASK-9001-sample-work TASK-9002"))
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 1)
        self.assertIn("PR の説明が PR の形に合わない", r.stderr)
        self.assertIsNone(self.state()["tasks"]["calc"]["pr"])
        self.assertEqual(self.state()["stage"], "approving")


class PrShapeUnitTest(FactoryCase):
    """パックの読み方（本物の sample-product のパック）。"""

    def pack(self):
        return P.by_name("sample-product")

    def test_branch_ticket(self):
        pack = self.pack()
        self.assertEqual(pack.branch_ticket("release/TASK-207"), "TASK-207")
        self.assertEqual(pack.branch_ticket("feature/TASK-207"), "TASK-207")
        self.assertIsNone(pack.branch_ticket("release/TASK-212-mypage-sample-field"))

    def test_repo_pr_spec_overrides_pack_title_pattern(self):
        """リポの `pr` があれば、そのリポの PR のタイトルはそちらの形で確かめる（ほかの項目はパックのまま）。"""
        pack = self.pack()
        body = "\n".join(pr_md("TASK-215", "x").splitlines()[1:])
        repo_style = "TASK-215 タスク一覧の取得にサンプル API を使う"
        self.assertEqual(pack.pr_problems("TASK-215", repo_style, body, [], repo="sample-product-sam"), [])
        self.assertEqual(len(pack.pr_problems("TASK-215", repo_style, body, [], repo="backend")), 1)
        self.assertEqual(len(pack.pr_problems("TASK-215", repo_style, body, [])), 1)
        self.assertTrue(pack.pr_spec("aws-terraform")["ticket_link"])
        self.assertEqual(len(pack.pr_problems("TASK-215", "タスク一覧のルートを足す", body, [], repo="aws-terraform")), 1)

    def test_unknown_ticket_skips_ticket_checks_but_still_catches_branch_like_links(self):
        """形を変える前に作った job（ブランチから番号が取れない）でも、PR を出し直せる。"""
        pack = self.pack()
        ok = pr_md("TASK-207", "x").splitlines()
        self.assertEqual(pack.pr_problems(None, ok[0][2:], "\n".join(ok), ["release/TASK-212-mypage"]), [])
        bad = "\n".join(ok).replace("browse/TASK-207", "browse/TASK-212-mypage")
        self.assertEqual(len(pack.pr_problems(None, ok[0][2:], bad, [])), 1)

    def test_old_job_without_task_ticket_is_not_blocked(self):
        self.start()
        self.build_good()
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        del job["tasks"]["calc"]["ticket"]  # 形を変える前に作った job
        path.write_text(json.dumps(job, ensure_ascii=False))
        self.restamp()
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 0, r.stderr)  # ブランチ release/TASK-9002 から番号が取れる


def with_anken(plan, anken="TASK-9050", test="TASK-9100"):
    """Generic regression contract; fixtures are fictional."""
    return (plan.replace("| AC | テストチケット |", "| AC | 案件 | テストチケット |")
                .replace("|---|---|---|---|---|---|---|---|", "|---|---|---|---|---|---|---|---|---|")
                .replace("| AC-1 | TASK-9100 |", f"| AC-1 | {anken} | {test} |"))


class LinkedTicketTest(FactoryCase):
    """パックの task_tickets（SAMPLE は案件・テストチケット）。"""

    def start_with_anken(self):
        (self.work / "plan-be.md").write_text(with_anken(PLAN.format(task="calc", owned="apps/foo/*")))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)

    def anken_pr(self, order=("TASK-9002", "TASK-9050")):
        links = "".join(f"https://tickets.example.com/browse/{t}\n" for t in order)
        return (f"# TASK-9002 計算>足し算>足し算を足す\n\n## チケット\n{links}\n## 概要\n\n"
                "## 動作確認\nhttps://tickets.example.com/browse/TASK-9100\n")

    def gate_with(self, text):
        self.build_good()
        (self.work / "job" / "tasks" / "calc" / "pr.md").write_text(text)
        return self.job("task", JOB_ID, "calc", "gate")

    def test_create_requires_test_ticket(self):
        (self.work / "plan-be.md").write_text(PLAN.format(task="calc", owned="apps/foo/*").replace("| AC-1 | TASK-9100 |", "| AC-1 | — |"))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("「テストチケット」が空", r.stderr)

    def test_create_refuses_non_ticket_value(self):
        (self.work / "plan-be.md").write_text(with_anken(PLAN.format(task="calc", owned="apps/foo/*"), anken="6650"))
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("「案件」はチケットの番号", r.stderr)

    def test_anken_and_test_ticket_reach_builder(self):
        self.start_with_anken()
        self.assertEqual(self.state()["tasks"]["calc"]["tickets"], {"案件": "TASK-9050", "テストチケット": "TASK-9100"})
        out = self.job("brief", JOB_ID, "calc").stdout
        self.assertIn("案件 TASK-9050（pr.md の「チケット」にリンクを書く）", out)
        self.assertIn("テストチケット TASK-9100（pr.md の「動作確認」にリンクを書く）", out)

    def test_anken_defaults_to_pr_ticket(self):
        self.start()
        self.assertEqual(self.state()["tasks"]["calc"]["tickets"], {"テストチケット": "TASK-9100"})
        self.assertIn("案件 TASK-9002", self.job("brief", JOB_ID, "calc").stdout)

    def test_gate_accepts_pr_ticket_then_anken(self):
        self.start_with_anken()
        r = self.gate_with(self.anken_pr())
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_gate_refuses_missing_anken_link(self):
        self.start_with_anken()
        r = self.gate_with(self.anken_pr(order=("TASK-9002",)))
        self.assertEqual(r.returncode, 1)
        self.assertIn("「チケット」に案件のリンク https://tickets.example.com/browse/TASK-9050 が無い", r.stderr)

    def test_gate_refuses_anken_link_before_pr_ticket(self):
        """リポの Actions が最初のリンクをブランチ名の番号に書き換えるので、案件のリンクが消える。"""
        self.start_with_anken()
        r = self.gate_with(self.anken_pr(order=("TASK-9050", "TASK-9002")))
        self.assertEqual(r.returncode, 1)
        self.assertIn("最初のチケットのリンクが https://tickets.example.com/browse/TASK-9002 ではない", r.stderr)

    def test_gate_refuses_missing_test_ticket_in_check_section(self):
        self.start_with_anken()
        r = self.gate_with(self.anken_pr().replace("## 動作確認\nhttps://tickets.example.com/browse/TASK-9100\n",
                                                   "## 動作確認\n手元で確かめた\n\n## 参考\nhttps://tickets.example.com/browse/TASK-9100\n"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("「動作確認」にテストチケットのリンク https://tickets.example.com/browse/TASK-9100 が無い", r.stderr)

    def test_dashboard_shows_anken(self):
        self.start_with_anken()
        code = ("import importlib.machinery, importlib.util, json, sys\n"
                "l = importlib.machinery.SourceFileLoader('d', sys.argv[1]); s = importlib.util.spec_from_loader('d', l)\n"
                "m = importlib.util.module_from_spec(s); l.exec_module(m)\n"
                "print(json.dumps(m.job_summary(sys.argv[2])['tickets']))")
        r = sh("python3", "-c", code, str(WORKSPACE / "factory" / "bin" / "dashboard"), JOB_ID, env=self.env, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1]),
                         [{"ticket": "TASK-9050", "url": "https://tickets.example.com/browse/TASK-9050"}])

    def test_set_ticket_fills_old_job(self):
        self.start()
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["tasks"]["calc"].pop("tickets")  # 欄を足す前に作った job
        path.write_text(json.dumps(job, ensure_ascii=False))
        self.restamp()
        self.assertEqual(self.job("set-ticket", JOB_ID, "calc", "案件", "TASK-9050").returncode, 0)
        self.assertEqual(self.job("set-ticket", JOB_ID, "calc", "テストチケット", "TASK-9100").returncode, 0)
        self.assertEqual(self.state()["tasks"]["calc"]["tickets"], {"案件": "TASK-9050", "テストチケット": "TASK-9100"})
        self.assertEqual(self.job("set-ticket", JOB_ID, "calc", "サブタスク", "TASK-1").returncode, 1)
        self.assertEqual(self.job("set-ticket", JOB_ID, "calc", "案件", "6650").returncode, 1)
