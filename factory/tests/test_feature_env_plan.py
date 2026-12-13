"""Regression tests using fictional integration fixtures."""

import importlib.util
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "scripts" / "feature-env" / "plan.py"
spec = importlib.util.spec_from_file_location("feature_env_plan", SRC)
fp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fp)

SAMPLE = fp.PRODUCTS["sample-product"]
BE, MEMBER, CS = SAMPLE["backend"], SAMPLE["console"], SAMPLE["customer"]
CRM = SAMPLE["crm"]
SECONDARY = fp.PRODUCTS["sample-secondary"]


def pr(number, head, base, dirty=False, labels=(), author="dev1"):
    return {"number": number, "title": "", "headRefName": head, "baseRefName": base,
            "mergeStateStatus": "DIRTY" if dirty else "CLEAN", "author": {"login": author},
            "labels": [{"name": n} for n in labels], "url": ""}


class FakeGh:
    def __init__(self, prs, parents=(), branches=(), migrations=()):
        self.prs = prs                    # {repo: [pr]}（キーで見つかる PR）
        self.parents = {p["headRefName"]: p for p in parents}  # backend の積んだ先の PR
        self.branches = set(branches)     # {(repo, branch)}
        self.migrations = list(migrations)

    def find_prs(self, repo, key):
        return [p for p in self.prs.get(repo, []) if key.lower() in p["headRefName"].lower()]

    def pr_by_head(self, repo, head):
        return self.parents.get(head)

    def branch_exists(self, repo, branch):
        return (repo, branch) in self.branches

    def added_migrations(self, repo, base, head):
        return self.migrations


def labels(result):
    return {(repo, p["number"], lb) for repo, p, lb in result["labels"]}


class FeatureEnvPlanTest(unittest.TestCase):
    def test_task_key_6798_shape(self):
        """Fictional feature-environment regression fixture.
        web-console は PR もブランチも無い。in stg・web-app は FE の PR・Console も立てる・手動起動、が出ること。"""
        gh = FakeGh(
            prs={BE: [pr(201, "release/TASK-218", "release/TASK-207")],
                 CS: [pr(203, "release/TASK-218", "release/TASK-207", dirty=True)]},
            parents=[pr(202, "release/TASK-207", "master")],
        )
        r = fp.plan(gh, ["TASK-218"])
        self.assertEqual(labels(r), {
            (BE, 201, "[feature] backend in stg"),
            (CS, 203, "[feature] web-app"),
            (BE, 201, "[feature] console"),
        })
        self.assertEqual(r["urls"], {"Console": "https://task-218-mgt.feat.example.com",
                                     "web-app": "https://task-218-cus.feat.example.com",
                                     "API": "https://task-218-api.feat.example.com"})
        manual = " ".join(r["manual"])
        self.assertIn(f"-R example/{CS} --ref release/TASK-218", manual)
        self.assertIn(f"-R example/{MEMBER} --ref master", manual)
        self.assertTrue(any("コンフリクト" in w for w in r["warnings"]))
        self.assertTrue(any("422" in w for w in r["warnings"]))

    def test_develop_with_migrations_uses_autostart_db(self):
        """Fictional feature-environment regression fixture."""
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1", "develop")]},
                    branches=[(MEMBER, "develop"), (CS, "develop")],
                    migrations=["apps/foo/migrations/0002_x.py"])
        r = fp.plan(gh, ["TASK-1"])
        self.assertEqual(labels(r), {
            (BE, 1, "[feature] backend"),
            (BE, 1, "[feature] db from dev autoStart"),
            (BE, 1, "[feature] console"),
            (BE, 1, "[feature] web-app"),
        })
        self.assertEqual(r["manual"], [])

    def test_master_with_migrations_asks_db_source(self):
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1", "master")]},
                    branches=[(MEMBER, "master"), (CS, "master")],
                    migrations=["apps/foo/migrations/0002_x.py"])
        r = fp.plan(gh, ["TASK-1"])
        self.assertNotIn("[feature] db from dev autoStart", {lb for _, _, lb in r["labels"]})
        self.assertTrue(any("dev と prod" in w for w in r["warnings"]))

    def test_fe_pr_gets_label_and_warns_to_move_existing(self):
        """FE の PR があればそちらに付ける。backend の PR に付いていれば、削除を待ってから付け替える。"""
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1", "develop", labels=["[feature] console"])],
                         MEMBER: [pr(2, "release/TASK-1", "develop")]},
                    branches=[(CS, "develop")])
        r = fp.plan(gh, ["TASK-1"])
        self.assertIn((MEMBER, 2, "[feature] console"), labels(r))
        self.assertNotIn((BE, 1, "[feature] console"), labels(r))
        self.assertEqual([(repo, p["number"], lb) for repo, p, lb in r["remove"]], [(BE, 1, "[feature] console")])
        self.assertIn("| 外す（先に） |", fp.render(r))

    def test_fe_only_uses_to_dev(self):
        gh = FakeGh(prs={MEMBER: [pr(2, "release/TASK-1", "develop")]})
        r = fp.plan(gh, ["TASK-1"])
        self.assertEqual(labels(r), {(MEMBER, 2, "[feature] console to dev")})

    def test_prefers_own_branch_over_pr_that_mentions_key(self):
        """本文でキーに触れた親の案件の PR より、ブランチ名がキーの PR で立てる。"""
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1", "master"), pr(2, "release/TASK-2", "master")]},
                    branches=[(MEMBER, "master"), (CS, "master")])
        gh.find_prs = lambda repo, key: gh.prs.get(repo, [])
        r = fp.plan(gh, ["TASK-2"])
        self.assertEqual({n for _, n, _ in labels(r)}, {2})
        self.assertFalse(any("PR が" in w and "つある" in w for w in r["warnings"]))

    def test_fe_only_dirty_has_no_manual_command(self):
        gh = FakeGh(prs={MEMBER: [pr(2, "release/TASK-1", "develop", dirty=True)]})
        r = fp.plan(gh, ["TASK-1"])
        self.assertEqual(r["manual"], [])
        self.assertTrue(any("先にコンフリクトを解く" in w for w in r["warnings"]))

    def test_child_branch_is_not_usable(self):
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1-flag", "release/TASK-1")]})
        r = fp.plan(gh, ["TASK-1"])
        self.assertEqual(r["labels"], [])
        self.assertTrue(any("親の PR" in w for w in r["warnings"]))

    def test_dirty_backend_warns(self):
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1", "develop", dirty=True)]},
                    branches=[(MEMBER, "develop"), (CS, "develop")])
        r = fp.plan(gh, ["TASK-1"])
        self.assertTrue(any("先にコンフリクトを解く" in w for w in r["warnings"]))

    def test_base_chain_not_reaching_root_asks(self):
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1", "release/TASK-0")]},
                    branches=[(MEMBER, "release/TASK-0"), (CS, "release/TASK-0")])
        r = fp.plan(gh, ["TASK-1"])
        self.assertFalse(any(lb.startswith("[feature] backend") for _, _, lb in r["labels"]))
        self.assertTrue(any("人に聞く" in w for w in r["warnings"]))

    def test_render_counts_ha_variant_as_present(self):
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1", "master", labels=["[feature] backend-ha in stg"])]},
                    branches=[(MEMBER, "master"), (CS, "master")])
        out = fp.render(fp.plan(gh, ["TASK-1"]))
        self.assertIn("`[feature] backend in stg` | 付いている（`[feature] backend-ha in stg`）", out)

    def test_crm_only_uses_to_dev(self):
        """Fictional feature-environment regression fixture."""
        gh = FakeGh(prs={CRM: [pr(9, "release/TASK-216", "master")]})
        r = fp.plan(gh, ["TASK-216"])
        self.assertEqual(labels(r), {(CRM, 9, "[feature] crm to dev")})
        self.assertEqual(r["urls"], {"Console": "https://task-216-mgt.feat.example.com",
                                     "web-app": "https://task-216-cus.feat.example.com",
                                     "CRM": "https://task-216-crm.feat.example.com"})
        self.assertFalse(any("見つからない" in w for w in r["warnings"]))

    def test_crm_with_backend_uses_feature_api_label(self):
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1", "master")], CRM: [pr(9, "release/TASK-1", "master")]},
                    branches=[(MEMBER, "master"), (CS, "master")])
        r = fp.plan(gh, ["TASK-1"])
        self.assertIn((CRM, 9, "[feature] crm"), labels(r))
        self.assertNotIn((CRM, 9, "[feature] crm to dev"), labels(r))
        self.assertEqual(r["urls"]["CRM"], "https://task-1-crm.feat.example.com")

    def test_no_crm_pr_adds_no_crm_label(self):
        gh = FakeGh(prs={BE: [pr(1, "release/TASK-1", "master")]}, branches=[(MEMBER, "master"), (CS, "master")])
        r = fp.plan(gh, ["TASK-1"])
        self.assertFalse(any("crm" in lb for _, _, lb in r["labels"]))
        self.assertNotIn("CRM", r["urls"])

    def test_sample_secondary_uses_its_repos_and_domain(self):
        gh = FakeGh(prs={SECONDARY["backend"]: [pr(1, "feature/DEMO-1000", "develop")]},
                    branches=[(SECONDARY["console"], "develop")])
        r = fp.plan(gh, ["DEMO-1000"], "sample-secondary")
        self.assertEqual(labels(r), {(SECONDARY["backend"], 1, "[feature] backend"), (SECONDARY["backend"], 1, "[feature] console"),
                                     (SECONDARY["backend"], 1, "[feature] web-app")})
        self.assertEqual(r["urls"]["API"], "https://demo-1000-api.dev-feat.sample-secondary.example.com")
        # web-app のリポに develop も PR のブランチも無いので、既定のブランチ（develop）で手動起動
        self.assertEqual(len(r["manual"]), 1)
        self.assertIn(f"-R example/{SECONDARY['customer']} --ref develop", r["manual"][0])

    def test_sample_secondary_migrations_ask_since_no_dedicated_db(self):
        gh = FakeGh(prs={SECONDARY["backend"]: [pr(1, "feature/DEMO-1000", "develop")]},
                    branches=[(SECONDARY["console"], "develop"), (SECONDARY["customer"], "develop")],
                    migrations=["apps/foo/migrations/0002_x.py"])
        r = fp.plan(gh, ["DEMO-1000"], "sample-secondary")
        self.assertFalse(any("db" in lb for _, _, lb in r["labels"]))
        self.assertTrue(any("専用 DB の仕組みが無く" in w for w in r["warnings"]))

    def test_sample_secondary_main_base_asks(self):
        gh = FakeGh(prs={SECONDARY["backend"]: [pr(1, "hotfix/DEMO-1000", "main")]},
                    branches=[(SECONDARY["console"], "main"), (SECONDARY["customer"], "main")])
        r = fp.plan(gh, ["DEMO-1000"], "sample-secondary")
        self.assertFalse(any(lb.startswith("[feature] backend") for _, _, lb in r["labels"]))
        self.assertTrue(any("人に聞く" in w for w in r["warnings"]))


if __name__ == "__main__":
    unittest.main()
