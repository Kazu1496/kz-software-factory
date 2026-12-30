"""今の道で、コードのレビュアーが挙げた影響面（review-code.md の `SURFACES:`）から専任のレビュアーを足すテスト。

実行: PYTHONPATH=factory/tests python3 -m unittest factory.tests.test_flagged_surfaces（ワークスペースのルートで）
"""

import unittest

from factory.tests.test_adversarial import ANGLES
from factory.tests.test_factory import JOB_ID, FactoryCase


class FlaggedSurfacesTest(FactoryCase):
    def review_dir(self):
        return self.work / "job" / "review" / f"round-{self.state()['review_round']}"

    def write_plan(self, *args, **kwargs):
        super().write_plan(*args, **kwargs)
        path = self.work / "plan-be.md"
        path.write_text(path.read_text().replace("## 影響面\n\nnone", f"## 影響面\n\n{self.surfaces}"))

    def flagged(self, flag, declared="none", verdict="VERDICT: PASS", findings="なし"):
        """全員のレビューを書き、コードのレビューに SURFACES の行を足す。"""
        self.surfaces = declared
        self.to_reviewing()
        self.write_review(verdict, findings)
        path = self.review_dir() / "review-code.md"
        first, rest = path.read_text().split("\n", 1)
        path.write_text(f"{first}\nSURFACES: {flag}\n{rest}")

    def ok(self, *args):
        r = self.job(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def pass_security(self):
        (self.review_dir() / "review-security.md").write_text("VERDICT: PASS\n\n## Summary\n- 見た\n\n## Findings\nなし\n")

    def test_undeclared_pii_adds_security_in_the_same_round(self):
        self.flagged("pii")
        out = self.ok("next", JOB_ID)
        self.assertIn("review security opus", out)
        self.assertNotIn("advance", out)
        r = self.job("advance", JOB_ID, "approving")
        self.assertEqual(r.returncode, 1)
        self.assertIn("レビューが揃っていない: security", r.stderr)
        self.assertIn("Viewpoints", self.ok("brief", JOB_ID, "review", "security"))
        self.ok("started", JOB_ID, "review-security")
        self.assertIn("wait review security", self.ok("next", JOB_ID))
        self.pass_security()
        self.assertIn("advance approving", self.ok("next", JOB_ID))
        self.ok("advance", JOB_ID, "approving")
        job = self.state()
        self.assertEqual((job["surfaces"], job["review_round"]), (["pii"], 1))
        self.assertEqual(len([h for h in job["history"] if "足したレビュアー: security" in h["event"]]), 1)

    def test_added_reviewer_stays_after_rework(self):
        self.flagged("pii", verdict="VERDICT: CHANGES", findings="1. apps/foo/calc.py:1 直す（確度 3）")
        self.pass_security()
        self.ok("advance", JOB_ID, "building")
        self.assertIn("security", self.state()["reviewers"])

    def test_undeclared_money_raises_code_model_for_next_round(self):
        self.flagged("money", verdict="VERDICT: CHANGES", findings="1. apps/foo/calc.py:1 直す（確度 3）")
        self.assertEqual(self.state()["reviewers"]["code"], "sonnet")
        out = self.ok("next", JOB_ID)
        self.assertNotIn("review code", out)  # 書き終えたレビューは流し直さない
        self.ok("started", JOB_ID, "review-security")
        reviewers = self.state()["reviewers"]
        self.assertEqual((reviewers["code"], reviewers["comments"]), ("opus", "sonnet"))

    def test_undeclared_auth_adds_attackers(self):
        self.flagged("auth")
        out = self.ok("next", JOB_ID)
        self.assertIn("review security opus", out)
        for a in ANGLES:
            self.assertIn(f"attack {a} ", out)

    def test_declared_surface_changes_nothing(self):
        self.flagged("pii", declared="pii")
        before = self.state()["reviewers"]
        self.assertIn("advance approving", self.ok("next", JOB_ID))
        self.ok("advance", JOB_ID, "approving")
        self.assertEqual(self.state()["reviewers"], before)

    def test_brief_tells_declared_surfaces(self):
        self.surfaces = "pii"
        self.to_reviewing()
        out = self.ok("brief", JOB_ID, "review", "code")
        self.assertIn("Surfaces（plan の影響面）: pii", out)
        self.assertIn("SURFACES:", out)


if __name__ == "__main__":
    unittest.main()
