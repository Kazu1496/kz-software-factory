import json
from factory.tests.test_factory import FactoryCase, JOB_ID


class LocalReview(FactoryCase):
    def setUp(self):
        super().setUp()
        self.to_reviewing()
        self.write_review("VERDICT: PASS")
        r = self.job("approve-and-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        path = self.work / "job/job.json"
        state = self.state()
        state["practice"] = True
        path.write_text(json.dumps(state))
        self.restamp()
        r = self.job("practice-diff", JOB_ID, "calc")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.data = json.loads(r.stdout)
        self.assertIn("diff --git", self.data["diff"])

    def send(self, **changes):
        return self.job("practice-review", JOB_ID, "calc", input=json.dumps({**self.data, **changes}))

    def test_approve_only_current_revision(self):
        self.assertNotEqual(self.send(event="APPROVE", head="old").returncode, 0)
        r = self.send(event="APPROVE")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["review_posts"]["calc"][-1]["verdict"], "ok")
        self.assertEqual(self.state()["stage"], "human-review")
        self.assertNotEqual(self.send(event="APPROVE").returncode, 0)

    def test_request_changes_enters_rework(self):
        self.assertNotEqual(self.send(event="REQUEST_CHANGES", body=" ").returncode, 0)
        r = self.send(event="REQUEST_CHANGES", body="直してください")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["tasks"]["calc"]["stage"], "rework")
        self.assertIn("直してください", (self.work/"job/feedback-1.md").read_text())
