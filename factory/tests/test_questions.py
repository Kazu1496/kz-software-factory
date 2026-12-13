"""問いのループ（ask / watch / answer / inbox / hook）のテスト。

実行: python3 -m unittest factory.tests.test_factory factory.tests.test_questions（ワークスペースのルートで）
"""

import json
import subprocess
import textwrap
import unittest

from factory.tests.test_factory import JOB_ID, WORKSPACE, FactoryCase

HOOK = WORKSPACE / "factory" / "bin" / "hook"

QUESTION = textwrap.dedent("""\
    OPEN {kind}
    TASK: calc
    AC: AC-1
    SPEC: plan-be.md「## 受け入れ条件」

    ## 問い
    負の数を足したとき、結果をそのまま返すか 0 に丸めるか

    ## 選択肢
    - A: そのまま
    - B: 0 に丸める

    ## 仮決定
    A（そのまま返す）

    ## 違ったときの影響
    calc.py の 1 か所
    """)


class QuestionCase(FactoryCase):
    """問いを起票・回答する道具。テストは持たない（ダッシュボードのテストも使う）。"""

    def qdir(self):
        d = self.work / "job" / "questions"
        d.mkdir(exist_ok=True)
        return d

    def hook(self, tool_name, tool_input):
        event = {"hook_event_name": "PostToolUse", "tool_name": tool_name, "tool_input": tool_input}
        r = subprocess.run(["python3", str(HOOK)], input=json.dumps(event), capture_output=True, text=True,
                           env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout.strip() else ""

    def write_question(self, kind="non-blocking", name="new-calc-negative.md"):
        path = self.qdir() / name
        content = QUESTION.format(kind=kind)
        path.write_text(content)
        return path, content

    def ask_via_hook(self, kind="non-blocking"):
        path, content = self.write_question(kind)
        return self.hook("Write", {"file_path": str(path), "content": content})

    def answer(self, *args, text="0 に丸める"):
        return self.job("answer", JOB_ID, *args, input=text)

    def change_plan(self):
        plan = self.work / "plan-be.md"
        plan.write_text(plan.read_text().replace("| AC-1 | 足し算ができる |", "| AC-1 | 足し算ができる（負は 0 に丸める） |"))


class QuestionLoopTest(QuestionCase):
    def test_unregistered_question_blocks_approval_without_hook(self):
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        path, _ = self.write_question()
        result = self.job("approve-and-open")
        self.assertEqual(result.returncode, 1)
        self.assertIn("未起票", result.stderr)
        self.assertEqual(self.state()["stage"], "reviewing")
        result = self.job("ask", JOB_ID, str(path))
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.job("approve-and-open")
        self.assertEqual(result.returncode, 1)
        self.assertIn("答えの無い問い", result.stderr)
        result = self.answer("Q-1", "--matches", text="仮決定どおり")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.job("approve-and-open")
        self.assertEqual(result.returncode, 0, result.stderr)

    # ---- ask ----

    def test_hook_registers_question_and_returns_id(self):
        self.start()
        out = self.ask_via_hook()
        self.assertIn("Q-1: 起票した", out)
        self.assertTrue((self.qdir() / "Q-1.md").exists())
        self.assertFalse((self.qdir() / "new-calc-negative.md").exists())
        ledger = (self.work / "open-questions.md").read_text()
        self.assertIn("| Q-1 | 負の数を足したとき", ledger)
        self.assertIn("| 仮決定 |", ledger)
        self.assertEqual(self.state()["questions"]["Q-1"]["status"], "OPEN")

    def test_ask_refuses_malformed_question_and_sets_it_aside(self):
        self.start()
        path = self.qdir() / "new-calc-bad.md"
        path.write_text("質問です\n")
        r = self.job("ask", JOB_ID, str(path))
        self.assertEqual(r.returncode, 1)
        self.assertIn("OPEN", r.stderr)
        self.assertTrue((self.qdir() / "invalid-calc-bad.md").exists())
        self.assertNotIn("ask ", self.job("next", JOB_ID).stdout)  # 同じ ask を出し続けない

    def test_ask_rerun_after_crash_does_not_duplicate(self):
        self.start()
        path, content = self.write_question()
        self.assertEqual(self.job("ask", JOB_ID, str(path)).returncode, 0)
        path.write_text(content)  # job.json を保存したあと、元を消す前に落ちた
        r = self.job("ask", JOB_ID, str(path))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("もう起票してある", r.stdout)
        self.assertEqual(list(self.state()["questions"]), ["Q-1"])

    def test_hook_ignores_other_task_paths_in_content_and_prefix(self):
        self.start()
        self.ask_via_hook()
        self.change_plan()
        self.answer("Q-1")
        wt = str(self.wt())
        # 中身に worktree のパスが出てくるだけ、名前の前半が同じ別のディレクトリ、では渡さない
        self.assertEqual(self.hook("Write", {"file_path": "/elsewhere/x.md", "content": f"see {wt}/apps/foo"}), "")
        self.assertEqual(self.hook("Bash", {"command": f"cd {wt}-other && ls"}), "")
        self.assertEqual(self.state()["tasks"]["calc"]["pending"], ["A-1"])
        self.assertIn("A-1", self.hook("Edit", {"file_path": f"{wt}/apps/foo/calc.py"}))

    def test_next_lists_question_the_hook_missed(self):
        self.start()
        self.write_question()
        self.assertIn("ask questions/new-calc-negative.md", self.job("next", JOB_ID).stdout)

    def test_hook_is_silent_outside_factory(self):
        self.start()
        self.assertEqual(self.hook("Bash", {"command": "cd /somewhere/else && ls"}), "")

    # ---- watch ----

    def test_watch_reports_each_open_question_once(self):
        self.start()
        self.ask_via_hook("blocking")
        first = self.job("watch", "--once").stdout
        self.assertIn(f"{JOB_ID} Q-1 calc blocking: 負の数を足したとき", first)
        self.assertEqual(self.job("watch", "--once").stdout, "")

    def test_watch_one_job(self):
        # 設計セッションは自分の job だけを見張る（ほかの job の知らせを読んで既読にしない）
        self.start()
        self.ask_via_hook("blocking")
        self.assertEqual(self.job("watch", "TASK-1/other", "--once").returncode, 1)  # 無い job は拒否
        self.assertIn(f"{JOB_ID} Q-1 calc blocking", self.job("watch", JOB_ID, "--until-event").stdout)
        self.assertEqual(self.job("watch", JOB_ID, "--once").stdout, "")
        self.assertEqual(self.job("watch", "--once", "--until-event").returncode, 2)  # 両方は使い方の誤り

    def test_watch_does_not_report_answers_of_design_session(self):
        # 設計セッションが自分で答えたもの（ダッシュボードから以外）は、知らせ返さない
        self.start()
        self.ask_via_hook()
        self.job("watch", "--once")
        self.assertEqual(self.job("answer", JOB_ID, "Q-1", "--matches", input="仮決定どおり").returncode, 0)
        self.assertEqual(self.job("watch", "--once").stdout, "")

    # ---- reply（plan の直し待ちとして設計セッションへ渡す） ----

    def test_reply_keeps_question_open_and_watch_reports_it_once(self):
        self.start()
        self.ask_via_hook()
        self.job("watch", "--once")
        r = self.job("reply", JOB_ID, "Q-1", input="0 に丸める\n負の数は全部 0")
        self.assertEqual(r.returncode, 0, r.stderr)
        q = self.state()["questions"]["Q-1"]
        self.assertEqual(q["status"], "OPEN")
        self.assertEqual(q["reply"]["summary"], "0 に丸める")
        self.assertIn("負の数は全部 0", (self.qdir() / "Q-1.reply.md").read_text())
        first = self.job("watch", "--once").stdout
        self.assertIn(f"{JOB_ID} Q-1 REPLY（plan を直して job answer）: 0 に丸める", first)
        self.assertEqual(self.job("watch", "--once").stdout, "")

    def test_reply_again_is_reported_again(self):
        self.start()
        self.ask_via_hook()
        self.job("reply", JOB_ID, "Q-1", input="0 に丸める")
        self.job("watch", "--once")
        self.job("reply", JOB_ID, "Q-1", input="やはり例外にする")
        self.assertIn("やはり例外にする", self.job("watch", "--once").stdout)

    def test_reply_refuses_empty_unknown_and_answered(self):
        self.start()
        self.ask_via_hook()
        self.assertIn("空", self.job("reply", JOB_ID, "Q-1", input="  ").stderr)
        self.assertIn("問いが無い", self.job("reply", JOB_ID, "Q-9", input="x").stderr)
        self.answer("Q-1", "--matches", text="仮決定どおり")
        r = self.job("reply", JOB_ID, "Q-1", input="x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("もう答えてある", r.stderr)

    # ---- answer ----

    def test_answer_matching_provisional_does_not_rework(self):
        self.start()
        self.ask_via_hook()
        r = self.answer("Q-1", "--matches", text="仮決定どおり")
        self.assertEqual(r.returncode, 0, r.stderr)
        job = self.state()
        self.assertEqual(job["spec_version"], 1)
        self.assertEqual(job["tasks"]["calc"]["pending"], [])
        self.assertIn("| 確定 | A-1: 仮決定どおり |", (self.work / "open-questions.md").read_text())

    def test_answer_that_differs_requires_plan_change(self):
        self.start()
        self.ask_via_hook()
        r = self.answer("Q-1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("plan を直す", r.stderr)

    def test_answer_with_plan_change_freezes_new_spec_and_marks_task(self):
        self.start()
        self.ask_via_hook()
        (self.root / "notes" / "sample-product" / "design-docs" / "TASK-9001" / "spec-changes.md").write_text(
            "# 仕様の変更\n\n## 変更ログ\n\n| 日付 | 変更 | 根拠 | SRS | plan |\n|---|---|---|---|---|\n")
        self.change_plan()
        r = self.answer("Q-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        job = self.state()
        self.assertEqual(job["spec_version"], 2)
        self.assertTrue((self.work / "job" / "spec-v2" / "plan-be.md").exists())
        self.assertEqual(job["tasks"]["calc"]["pending"], ["A-1"])
        changes = (self.root / "notes" / "sample-product" / "design-docs" / "TASK-9001" / "spec-changes.md").read_text()
        self.assertIn("| 0 に丸める | Q-1（factory TASK-9001/sample-work） | 未 | 済 |", changes)

    def test_answer_refuses_task_split_change(self):
        self.start()
        self.ask_via_hook()
        plan = self.work / "plan-be.md"
        saved = plan.read_text()
        plan.write_text(saved.replace("release/TASK-9002", "release/TASK-9003"))  # ブランチが変わる
        r = self.answer("Q-1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("タスク分割", r.stderr)
        # 担当パスの追加だけなら受け付け、job の担当パスにも足す（gate がそれで見る）
        plan.write_text(saved.replace("| apps/foo/* |", "| apps/foo/*, apps/baz/* |"))
        r = self.answer("Q-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["tasks"]["calc"]["owned"], ["apps/foo/*", "apps/baz/*"])

    def test_answer_checks_ledger_before_writing_anything(self):
        self.start()
        self.ask_via_hook()
        ledger = self.work / "open-questions.md"
        saved = ledger.read_text()
        ledger.write_text(saved.replace("| Q-1 |", "| Q-x |"))  # 人が行を書き換えた
        self.change_plan()
        r = self.answer("Q-1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("行が無い", r.stderr)
        self.assertFalse((self.work / "job" / "spec-v2").exists())
        ledger.write_text(saved)
        r = self.answer("Q-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["spec_version"], 2)

    def test_hook_does_not_wait_for_lock(self):
        self.start()
        import fcntl
        with open(self.work / "job" / ".lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertEqual(self.hook("Bash", {"command": f"cd {self.wt()} && ls"}), "")

    def test_answer_twice_is_refused(self):
        self.start()
        self.ask_via_hook()
        self.answer("Q-1", "--matches", text="仮決定どおり")
        r = self.answer("Q-1", "--matches", text="もう一度")
        self.assertEqual(r.returncode, 1)

    # ---- inbox と遷移 ----

    def test_running_builder_gets_answer_through_hook_and_gate_waits_for_it(self):
        self.start()
        self.ask_via_hook()
        self.change_plan()
        self.answer("Q-1")
        self.build_good()
        # まだ読んでいないので gate に進めない
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(r.returncode, 1)
        self.assertIn("まだ見ていない答え", r.stderr)
        # builder が worktree でツールを使うと、hook が答えを渡す
        out = self.hook("Bash", {"command": f"cd {self.wt()} && git status"})
        self.assertIn("A-1", out)
        self.assertIn("仮決定と違うので直す", out)
        self.assertEqual(self.hook("Bash", {"command": f"cd {self.wt()} && git status"}), "")  # 2 度は渡さない
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)

    def test_answer_after_task_done_reopens_it(self):
        self.start()
        self.ask_via_hook()
        self.build_good()
        self.job("task", JOB_ID, "calc", "gate")
        self.assertEqual(self.gate().returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "done").returncode, 0)
        self.change_plan()
        self.answer("Q-1")
        self.assertIn("reopen calc", self.job("next", JOB_ID).stdout)
        self.assertEqual(self.job("advance", JOB_ID, "integrating").returncode, 1)
        self.assertEqual(self.job("task", JOB_ID, "calc", "rework").returncode, 0)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)

    def test_rework_without_answer_is_refused(self):
        self.to_reviewing()
        self.job("advance", JOB_ID, "building")  # レビューが揃っていないので拒否される
        job = self.state()
        self.assertEqual(job["stage"], "reviewing")

    def test_open_question_blocks_human_review(self):
        self.start()
        self.ask_via_hook()
        self.build_good()
        self.job("task", JOB_ID, "calc", "gate")
        self.gate()
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"),
                     ("gate-integration",), ("advance", JOB_ID, "reviewing")):
            self.assertEqual(self.job(*args).returncode, 0)
        self.write_review("VERDICT: PASS")
        self.assertIn("wait answers", self.job("next", JOB_ID).stdout)
        r = self.job("advance", JOB_ID, "approving")
        self.assertEqual(r.returncode, 1)
        self.assertIn("答えの無い問い", r.stderr)
        self.answer("Q-1", "--matches", text="仮決定どおり")
        self.assertEqual(self.job("approve-and-open").returncode, 0)

    def test_answer_during_review_sends_task_back_without_using_review_budget(self):
        self.start()
        self.ask_via_hook()
        self.build_good()
        self.job("task", JOB_ID, "calc", "gate")
        self.gate()
        for args in (("task", JOB_ID, "calc", "done"), ("advance", JOB_ID, "integrating"),
                     ("gate-integration",), ("advance", JOB_ID, "reviewing")):
            self.job(*args)
        self.change_plan()
        self.answer("Q-1")
        # レビュアーが書き終えるまでは戻さない
        self.assertNotIn("advance building", self.job("next", JOB_ID).stdout)
        self.write_review("VERDICT: PASS")
        self.assertIn("advance building", self.job("next", JOB_ID).stdout)
        r = self.job("advance", JOB_ID, "building")
        self.assertEqual(r.returncode, 0, r.stderr)
        job = self.state()
        self.assertEqual((job["tasks"]["calc"]["stage"], job["review_used"]), ("rework", 0))


if __name__ == "__main__":
    unittest.main()
