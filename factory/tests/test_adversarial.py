"""敵役のレビュー（adversarial）: 影響面での振り分け、敵役 → 検証役の順の next、brief・started のテスト。

実行: python3 -m unittest factory.tests.test_adversarial（ワークスペースのルートで）
"""

import json
import shutil
import sys
import unittest

from factory.tests.test_factory import JOB, JOB_ID, WORKSPACE, FactoryCase

CONFIG = json.loads((JOB.parents[1] / "tests/fixtures/routing.json").read_text())
ANGLES = CONFIG["adversarial"]["attackers"]
ATTACKER_MODEL = CONFIG["adversarial"]["attacker_model"]


class AdversarialTest(FactoryCase):
    surfaces = "none"

    def write_plan(self, *args, **kwargs):
        """plan の影響面を self.surfaces にして書く（to_reviewing もこれを通る）。"""
        super().write_plan(*args, **kwargs)
        plan = (self.work / "plan-be.md").read_text().replace("## 影響面\n\nnone", f"## 影響面\n\n{self.surfaces}")
        (self.work / "plan-be.md").write_text(plan)

    def write_build(self, *args, **kwargs):
        """money の job は gate が PBT か書かない理由を求める（確かめは test_pbt_gate.py）。ここでは理由を書いた体にする。"""
        super().write_build(*args, **kwargs)
        build_md = self.work / "job" / "tasks" / "calc" / "build.md"
        build_md.write_text(build_md.read_text() + "\n## PBT\n- 足し算は例のテストで尽くせる\n")

    def write_plan_with(self, surfaces):
        self.surfaces = surfaces
        self.write_plan()

    def to_reviewing_with(self, surfaces="money"):
        self.surfaces = surfaces
        self.to_reviewing()

    def review_dir(self):
        return self.work / "job" / "review" / f"round-{self.state()['review_round']}"

    def write_attacks(self, angles=None):
        d = self.review_dir() / "adversarial"
        d.mkdir(parents=True, exist_ok=True)
        for a in angles or ANGLES:
            (d / f"{a}.md").write_text(f"# 敵役: {a}\n\n## Findings\nなし\n")

    # ---- 振り分け ----

    def created(self, surfaces):
        self.write_plan_with(surfaces)
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.state()

    def test_money_adds_adversarial_and_fixes_attackers(self):
        job = self.created("money")
        self.assertEqual(job["reviewers"].get("adversarial"), "opus")
        self.assertEqual(job["attackers"], ANGLES)

    def test_auth_adds_adversarial(self):
        self.assertIn("adversarial", self.created("auth")["reviewers"])

    def test_no_adversarial_for_pii_or_ui_only(self):
        job = self.created("pii, ui")
        self.assertNotIn("adversarial", job["reviewers"])
        self.assertEqual(job["attackers"], [])

    # ---- next: 敵役 → 検証役 ----

    def test_attackers_run_before_verifier_alongside_other_reviewers(self):
        self.to_reviewing_with("money")
        out = self.job("next", JOB_ID).stdout
        for a in ANGLES:
            self.assertIn(f"attack {a} {ATTACKER_MODEL}", out)
        self.assertNotIn("review adversarial", out)
        self.assertIn("review code", out)  # ほかのレビュアーと並列に出る
        self.assertIn("review security", out)

    def test_wait_attack_after_started_then_verifier_after_all_attacks(self):
        self.to_reviewing_with("money")
        first = ANGLES[0]
        r = self.job("started", JOB_ID, f"attack-{first}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.review_dir() / "adversarial").is_dir())  # 敵役の書き先を用意する
        out = self.job("next", JOB_ID).stdout
        self.assertIn(f"wait attack {first}", out)
        self.assertNotIn(f"attack {first} {ATTACKER_MODEL}", out)
        self.assertNotIn("review adversarial", out)
        # 1 体だけ書いても、検証役はまだ
        self.write_attacks([first])
        out = self.job("next", JOB_ID).stdout
        self.assertNotIn(f"wait attack {first}", out)
        self.assertNotIn("review adversarial", out)
        self.write_attacks()
        out = self.job("next", JOB_ID).stdout
        self.assertNotIn("attack ", out.replace("review adversarial", ""))
        self.assertIn("review adversarial opus", out)

    def test_verifier_changes_sends_owning_task_back(self):
        self.to_reviewing_with("money")
        self.write_attacks()
        self.write_review("VERDICT: PASS")  # code・security・adversarial を PASS で書く
        (self.review_dir() / "review-adversarial.md").write_text(
            "VERDICT: CHANGES\n\n## Summary\n- 二重に足す\n\n## Findings\n"
            "1. apps/foo/calc.py:2 二度呼ぶと二重に足す（見つけた切り口: state）\n"
            "   - コマンド: `cd wt && python repro.py`\n")
        out = self.job("next", JOB_ID).stdout
        self.assertIn("advance building", out)
        r = self.job("advance", JOB_ID, "building")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["tasks"]["calc"]["stage"], "rework")

    def test_attacker_mutation_blocks_advance(self):
        self.to_reviewing_with("money")
        self.assertEqual(self.job("started", JOB_ID, f"attack-{ANGLES[0]}").returncode, 0)
        self.commit({"apps/foo/repro.py": "print(1)\n"}, "敵役の再現")  # 敵役が再現をコミットした
        self.write_attacks()
        self.write_review("VERDICT: PASS")
        self.assertIn("worktree を変えた", self.job("next", JOB_ID).stdout)
        r = self.job("advance", JOB_ID, "approving")
        self.assertEqual(r.returncode, 1)
        self.assertIn("HEAD", r.stderr)

    def test_verifier_pass_goes_on(self):
        self.to_reviewing_with("money")
        self.write_attacks()
        self.write_review("VERDICT: PASS")
        out = self.job("next", JOB_ID).stdout
        self.assertNotIn("attack", out)
        self.assertTrue("advance approving" in out or "advance human-review" in out, out)

    # ---- brief・started ----

    def test_brief_attack_has_angle_output_and_separate_test_db(self):
        self.to_reviewing_with("money")
        a = ANGLES[0]
        r = self.job("brief", JOB_ID, "attack", a)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"Angle: {a}.", r.stdout)
        self.assertIn(str(self.review_dir() / "adversarial" / f"{a}.md"), r.stdout)
        self.assertIn(f"Repro dir: {self.review_dir() / 'adversarial' / a}/", r.stdout)
        self.assertIn("読むだけ", r.stdout)
        self.assertIn("security.md", r.stdout)  # プロダクトの adversarial.md が無ければ security の勘所

    def test_brief_attack_refuses_unknown_angle(self):
        self.to_reviewing_with("money")
        r = self.job("brief", JOB_ID, "attack", "nope")
        self.assertEqual(r.returncode, 1)
        self.assertIn("切り口", r.stderr)

    def test_brief_attack_refused_without_adversarial(self):
        self.to_reviewing()  # 影響面 none
        r = self.job("brief", JOB_ID, "attack", ANGLES[0])
        self.assertEqual(r.returncode, 1)

    def test_brief_verifier_lists_attacks(self):
        self.to_reviewing_with("money")
        r = self.job("brief", JOB_ID, "review", "adversarial")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Attacks: ", r.stdout)
        for a in ANGLES:
            self.assertIn(str(self.review_dir() / "adversarial" / f"{a}.md"), r.stdout)
        self.assertIn("security.md", r.stdout)

    def add_decided_question(self):
        """台帳に確定の行と答えのファイルがある体にする（#447: 書き込みの条件にしないと決めた確かめ）。"""
        job = self.state()
        job["answers"] = {"A-1": {"questions": ["Q-3"]}}
        (self.work / "job" / "answers").mkdir(exist_ok=True)
        (self.work / "job" / "answers" / "A-1.md").write_text("ANSWERED spec-v1\n\n## 答え\n所属の確かめは読んだ時点だけ\n")
        (self.work / "job" / "job.json").write_text(json.dumps(job))
        self.restamp()
        (self.work / "open-questions.md").write_text(
            "# 未確定事項\n\n| ID | 問い | 仮決定 | 根拠 | 状態 | 決定 |\n|---|---|---|---|---|---|\n"
            "| Q-3 | 所属の確かめを書き込みの条件にするか | しない | x | 確定 | A-1: 読んだ時点だけ |\n"
            "| Q-4 | 別の問い | y | x | 仮決定 | |\n")

    def test_briefs_pass_decided_answers_to_attacker_and_verifier(self):
        self.to_reviewing_with("money")
        self.add_decided_question()
        for args in (("attack", ANGLES[0]), ("review", "adversarial")):
            out = self.job("brief", JOB_ID, *args).stdout
            self.assertIn("answers/A-1.md", out)
            self.assertIn("Decided: Q-3 所属の確かめを書き込みの条件にするか → A-1: 読んだ時点だけ", out)
            self.assertNotIn("Q-4", out)  # 仮決定は決定ではない
            self.assertIn("捨てたもの", out)

    def test_briefs_without_answers_have_no_decided_lines(self):
        self.to_reviewing_with("money")
        out = self.job("brief", JOB_ID, "attack", ANGLES[0]).stdout
        self.assertNotIn("Decided", out)
        self.assertNotIn("Answers", out)

    def fake_testdb(self):
        """testdb アダプタを、引数を書き出すだけの偽物にする。呼ばれた引数の行を返す関数を返す。"""
        products = self.root / "products"
        shutil.copytree(WORKSPACE / "products" / "sample-product", products / "sample-product")
        calls = self.root / "testdb-calls"
        (products / "sample-product" / "adapters" / "testdb.sh").write_text(f'echo "$@" >> {calls}\n')
        self.env["FACTORY_PRODUCTS"] = str(products)
        self.env.pop("FACTORY_SKIP_TESTDB")
        return lambda: calls.read_text().splitlines() if calls.exists() else []

    def test_started_attack_prepares_angle_test_db_from_task_worktree(self):
        self.to_reviewing_with("money")
        calls = self.fake_testdb()
        a = ANGLES[0]
        before = len(calls())
        r = self.job("started", JOB_ID, f"attack-{a}")
        self.assertEqual(r.returncode, 0, r.stderr)
        task = self.state()["tasks"]["calc"]
        name = f"{task['test_db']}_atk_{a}"
        self.assertEqual(calls()[before:], [f"--drop {name}", f"{name} {task['worktree']}"])  # 前の round の古い DB を残さない
        brief = self.job("brief", JOB_ID, "attack", a).stdout
        self.assertIn(f"Test DB: {name}（用意済み。--keepdb で使う）.", brief)

    def test_started_attack_goes_on_when_test_db_fails(self):
        self.to_reviewing_with("money")
        self.fake_testdb()
        adapter = self.root / "products" / "sample-product" / "adapters" / "testdb.sh"
        adapter.write_text('[ "$1" = "--drop" ] && exit 0\necho "DB のコンテナが無い" >&2\nexit 1\n')
        a = ANGLES[0]
        r = self.job("started", JOB_ID, f"attack-{a}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("DB のコンテナが無い", r.stderr)
        self.assertIn(f"attack-{a}@{self.state()['review_round']}", self.state()["agents_started"])
        brief = self.job("brief", JOB_ID, "attack", a).stdout
        self.assertIn("Test DB: なし（", brief)
        self.assertIn("DB のコンテナが無い", brief)

    def test_brief_attack_does_not_claim_prepared_without_adapter(self):
        self.to_reviewing_with("money")  # テストは FACTORY_SKIP_TESTDB=1（factory は DB を用意しない）
        brief = self.job("brief", JOB_ID, "attack", ANGLES[0]).stdout
        self.assertNotIn("用意済み", brief)

    def test_started_refuses_unknown_attack_and_twice(self):
        self.to_reviewing_with("money")
        self.assertEqual(self.job("started", JOB_ID, "attack-nope").returncode, 1)
        self.assertEqual(self.job("started", JOB_ID, f"attack-{ANGLES[0]}").returncode, 0)
        self.assertEqual(self.job("started", JOB_ID, f"attack-{ANGLES[0]}").returncode, 1)
        self.assertEqual(self.job("started", JOB_ID, f"attack-{ANGLES[0]}", "--again").returncode, 0)

    def test_attackers_fixed_at_create(self):
        """回っている job の切り口は、作ったときのもの（config を変えても変わらない）。"""
        self.to_reviewing_with("money")
        path = self.work / "job" / "job.json"
        job = json.loads(path.read_text())
        job["attackers"] = ["only"]
        path.write_text(json.dumps(job, ensure_ascii=False))
        self.restamp()
        out = self.job("next", JOB_ID).stdout
        self.assertIn(f"attack only {ATTACKER_MODEL}", out)
        for a in ANGLES:
            self.assertNotIn(f"attack {a} ", out)


class TimelineTest(unittest.TestCase):
    def test_attack_file_time_is_attacker_start(self):
        sys.path.insert(0, str(JOB.parents[1] / "lib"))
        import timeline as T
        when = T.file_times({"history": [], "created": "2026-11-28T09:00:00Z",
                             "agents_started": {"attack-state@2": "2026-11-28T10:00:00Z",
                                                "review-adversarial@2": "2026-11-28T11:00:00Z"}})
        self.assertEqual(when("review/round-2/adversarial/state.md"), "2026-11-28T10:00:00Z")
        self.assertEqual(when("review/round-2/review-adversarial.md"), "2026-11-28T11:00:00Z")
        self.assertIsNone(when("review/round-2/adversarial/state/repro.py"))


if __name__ == "__main__":
    unittest.main()
