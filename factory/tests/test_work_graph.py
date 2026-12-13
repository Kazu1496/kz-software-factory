"""ジョブの関係のグラフ（factory/lib/work_graph.py）と、チケットの親子の記録（job ticket-tree）のテスト。

実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import json
import unittest

from factory.lib import work_graph as WG
from factory.tests.test_dashboard import DashboardServer
from factory.tests.test_factory import JOB_ID, FactoryCase


def task(tid, branch, attach=None, anken=None, **kw):
    return {"id": tid, "repo": kw.get("repo", "backend"), "branch": branch, "stage": kw.get("stage", "build"),
            "pr": kw.get("pr"), "deps": kw.get("deps", []), "base_prs": kw.get("base_prs", []),
            "attach": attach, "anken": anken}


def job(jid, tasks, ticket=None, stage="building", created="2026-12-01T00:00:00Z", jira=None, practice=False):
    return {"id": jid, "slug": jid.split("/")[1], "ticket": ticket or jid.split("/")[0], "stage": stage, "kind": "feature",
            "practice": practice, "created": created, "product": "sample-product", "jira": jira or {}, "tasks": tasks}


class WorkGraphTest(unittest.TestCase):
    def test_infers_epic_case_and_subtask_from_job(self):
        # job のチケットがエピック、案件の欄が案件、PR のチケット（ブランチ）がサブタスク
        g = WG.build([job("TASK-1/auth", [task("be", "release/TASK-3", attach="TASK-3", anken="TASK-2")])])
        t = g["tickets"]
        self.assertEqual((t["TASK-3"]["parent"], t["TASK-2"]["parent"], t["TASK-1"]["parent"]), ("TASK-2", "TASK-1", None))
        self.assertEqual([t[k]["level"] for k in ("TASK-1", "TASK-2", "TASK-3")], [1, 2, 3])
        self.assertTrue(t["TASK-3"]["inferred_parent"])
        self.assertEqual(g["roots"], ["TASK-1"])
        self.assertEqual([w["job"] for w in g["works"]["TASK-3"]], ["TASK-1/auth"])

    def test_recorded_parent_and_sibling_without_work(self):
        jira = {"TASK-10": {"type": "エピック", "summary": "エピック", "parent": None},
                "TASK-11": {"type": "案件", "summary": "課金", "parent": "TASK-10"},
                "TASK-13": {"type": "案件", "summary": "案内", "parent": "TASK-10"}}
        g = WG.build([job("TASK-11/billing", [task("be", "release/TASK-11", attach="TASK-11", anken="TASK-11")], jira=jira)])
        self.assertEqual(g["roots"], ["TASK-10"])
        self.assertEqual(g["children"]["TASK-10"], ["TASK-11", "TASK-13"])
        self.assertFalse(g["tickets"]["TASK-11"]["inferred_parent"])
        self.assertNotIn("TASK-13", g["works"])

    def test_recorded_no_parent_is_not_overridden_by_inference(self):
        jira = {"TASK-2": {"type": "バグ", "summary": "x", "parent": None}}
        g = WG.build([job("TASK-1/fix", [task("be", "release/TASK-2", attach="TASK-2", anken="TASK-2")], jira=jira)])
        self.assertIsNone(g["tickets"]["TASK-2"]["parent"])

    def test_requirement_becomes_parent_of_tree_root(self):
        # 要件（REQ）は Jira の親子ではなく implements のリンク。案件が implements していても、木の根（エピック）の親に置く
        jira = {"TASK-10": {"type": "エピック", "parent": None},
                "TASK-11": {"type": "案件", "parent": "TASK-10", "implements": ["REQ-1"]},
                "TASK-12": {"type": "案件", "parent": "TASK-10", "implements": ["REQ-1"]},
                "REQ-1": {"type": "Idea", "summary": "要件"}}
        g = WG.build([job("TASK-11/a", [task("be", "release/TASK-11", attach="TASK-11")], jira=jira),
                      job("TASK-12/b", [task("be", "release/TASK-12", attach="TASK-12")], jira=jira)])
        t = g["tickets"]
        self.assertEqual(g["roots"], ["REQ-1"])
        self.assertEqual((t["TASK-10"]["parent"], t["TASK-10"]["via_implements"], t["REQ-1"]["level"]), ("REQ-1", True, 0))
        self.assertEqual(t["TASK-11"]["parent"], "TASK-10")
        self.assertEqual(t["REQ-1"]["product"], "sample-product")

    def test_stack_on_open_pr_of_other_work(self):
        url = "https://github.com/example/sample-product-backend/pull/100"
        base = [{"number": 100, "head": "release/TASK-11", "url": url}]
        g = WG.build([
            job("TASK-11/old", [task("be", "release/TASK-11", attach="TASK-11")], stage="abandoned", created="2026-11-01"),
            job("TASK-11/new", [task("be", "release/TASK-11", attach="TASK-11", pr=url)], created="2026-12-01"),
            job("TASK-12/label", [task("be", "release/TASK-12", attach="TASK-12", base_prs=base)], created="2026-12-02"),
            job("TASK-14/ext", [task("be", "release/TASK-14", attach="TASK-14",
                                     base_prs=[{"number": 7, "head": "release/X", "url": "https://github.com/o/r/pull/7"}])]),
        ])
        self.assertIn({"from": "TASK-11/new::be", "to": "TASK-12/label::be", "kind": "stack", "label": "#100 に積む"}, g["edges"])
        self.assertEqual(g["external"], {"TASK-14/ext::be": ["#7"]})

    def test_stack_matches_branch_when_pr_url_differs(self):
        # 積んだ先の PR がまだ job に記録されていない（dry-run 等）ときは、同じリポのブランチで探す（取り下げた job は除く）
        g = WG.build([
            job("TASK-11/a", [task("be", "release/TASK-11", attach="TASK-11")]),
            job("TASK-12/b", [task("be", "release/TASK-12", attach="TASK-12",
                                   base_prs=[{"number": 5, "head": "release/TASK-11", "url": "u"}])]),
        ])
        self.assertEqual([(e["from"], e["to"]) for e in g["edges"]], [("TASK-11/a::be", "TASK-12/b::be")])

    def test_task_deps_in_same_job(self):
        g = WG.build([job("TASK-1/x", [task("api", "release/TASK-2", attach="TASK-2"),
                                       task("screen", "release/TASK-3", attach="TASK-3", deps=["api"], repo="web-console")])])
        self.assertEqual(g["edges"], [{"from": "TASK-1/x::api", "to": "TASK-1/x::screen", "kind": "dep", "label": "依存"}])

    def test_parent_cycle_is_cut(self):
        jira = {"TASK-1": {"type": "案件", "parent": "TASK-2"}, "TASK-2": {"type": "案件", "parent": "TASK-1"}}
        g = WG.build([job("TASK-1/x", [task("be", "release/TASK-1", attach="TASK-1")], jira=jira)])
        self.assertTrue(g["roots"])


class TicketTreeCommandTest(FactoryCase):
    def test_lists_missing_then_records(self):
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.job("ticket-tree", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("未記録", r.stdout)
        self.assertIn("TASK-9002", r.stdout)
        recs = {"TASK-9002": {"type": "サブタスク", "summary": "足し算", "parent": "TASK-9001"},
                "TASK-9001": {"type": "案件", "summary": "計算", "parent": None}}
        r = self.job("ticket-tree", JOB_ID, "--set", json.dumps(recs, ensure_ascii=False))
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads((self.work / "job" / "job.json").read_text())
        self.assertEqual(data["jira"]["TASK-9002"]["parent"], "TASK-9001")
        r = self.job("ticket-tree", JOB_ID)
        self.assertIn("TASK-9001  案件  親 なし  計算", r.stdout)
        self.assertNotIn("未記録", r.stdout)

    def test_refuses_bad_records(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        ok = '{"TASK-9001": {"implements": ["REQ-1"]}, "REQ-1": {"type": "Idea", "summary": "要件"}}'
        self.assertEqual(self.job("ticket-tree", JOB_ID, "--set", ok).returncode, 0)
        for bad in ('{"TASK-9002": {"type": "x", "owner": "y"}}', '{"TASK-9002": {"implements": "REQ-1"}}',
                    '{"TASK-9002": {"implements": ["nope"]}}', '{"nope": {}}', '{"TASK-9002": {"parent": "TASK-9002"}}', "[]", "{"):
            r = self.job("ticket-tree", JOB_ID, "--set", bad)
            self.assertEqual(r.returncode, 1, bad)


class DashboardGraphTest(DashboardServer, FactoryCase):
    def test_api_graph(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        rec = {"TASK-9002": {"type": "サブタスク", "summary": "足し算", "parent": "TASK-9001"}}
        self.assertEqual(self.job("ticket-tree", JOB_ID, "--set", json.dumps(rec, ensure_ascii=False)).returncode, 0)
        g = json.loads(self.get("/api/graph")[1])
        self.assertEqual(g["roots"], ["TASK-9001"])
        self.assertEqual(g["tickets"]["TASK-9002"]["url"], "https://tickets.example.com/browse/TASK-9002")
        self.assertEqual([w["job"] for w in g["works"]["TASK-9002"]], [JOB_ID])


if __name__ == "__main__":
    unittest.main()
