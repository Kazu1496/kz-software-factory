"""plan の「## API 契約」をリポの API の決まりと突き合わせる設計ゲートのテスト。

実行: python3 -m unittest factory/tests/test_api_contract.py
"""

import json
import unittest

from factory.lib import api_contract as AC
from test_factory import JOB_ID
from test_product import SAMPLE_ID, SAMPLE_PLAN, SAMPLE_PRODUCT, ProductCase

SPEC = {"source": "docs/conventions.md", "prefix": "/rpc", "verbs": ["get", "save", "test"], "except": ["POST /rpc/mcp"]}


def table(*rows, head="| メソッド・パス | 入力 | 出力 |"):
    return "\n".join([head, "|---" * (head.count("|") - 1) + "|", *rows])


def check(*rows, **kw):
    return AC.check_plan(f"## API 契約\n\n{table(*rows, **kw)}\n\n## タスク分割\n", SPEC)


class CheckTest(unittest.TestCase):
    def assert_one(self, out, text):
        self.assertEqual(len(out), 1, out)
        self.assertIn(text, out[0])

    def test_plans_that_follow_the_convention_pass(self):
        # 実際の plan の書き方（1 列のメソッド・パス、応答のコードの無い GET、型の名前だけの本文、動詞で始まらない段）
        self.assertEqual(check(
            "| `GET /rpc/teams/:team/days/:date` | パス: チームの ID・日付 | `{ members: [] }`。無いチームは 404 |",
            "| `GET /rpc/admin-candidates?q=<言葉>` | `q` | 200 `{ users: [] }` |",
            "| `PUT /rpc/absences/:from/:to` | パス: 開始日・終了日、本文 `{ absent: boolean }` | 200 `{ changed: 数 }` |",
            "| `PUT /rpc/me/profile` | `Profile` | 200 `Me`。400 `invalid_request` |",
            "| `POST /rpc/teams/:team/slack-test-messages` | 本文 `{}` | 201 `{ code }` |",
            "| `DELETE /rpc/team-slacks/:team` | なし | 204（本文なし） |",
            "| `DELETE /rpc/notes/:note` | 本文は取らない | 204 |",
            "| `DELETE /rpc/absences/:from/:to` | パス: `{ from, to }` | 204 |",
            "| `POST /rpc/mcp` | JSON-RPC | 200 JSON-RPC の応答 |",
        ), [])

    def test_only_api_rows_under_the_prefix_are_read(self):
        self.assertEqual(check("| `GET /auth/logout` | なし | 302 → `/` |", "| `POST https://example.com/token` | なし | 200 |"), [])
        self.assertEqual(check("| `not_editable` | 400 |", head="| code | ステータス |"), [])
        self.assertEqual(AC.check_plan("## API 契約\n\nなし（画面だけ）\n", SPEC), [])
        self.assertEqual(AC.check_plan("## 概要\n\n" + table("| `PATCH /rpc/x` | なし | 200 |"), SPEC), [])

    def test_success_status(self):
        self.assert_one(check("| `POST /rpc/teams/:team/swap` | 本文 `{ email }` | 200 `{ facilitator }`。権限が無い 403 |"), "POST の成功は 201")
        self.assert_one(check("| `DELETE /rpc/teams/:team/swap` | なし | 200 `{ facilitator }` |"), "DELETE の成功は 204")
        self.assert_one(check("| `POST /rpc/notes` | `{ text }` | 200で返す |"), "POST の成功は 201")

    def test_request_body(self):
        self.assert_one(check("| `PUT /rpc/closings/:month` | なし | 200 `{ closed }` |"), "PUT は JSON のオブジェクトを本文に取る")
        self.assert_one(check("| `PUT /rpc/closings/:month` | なし（締めるだけ） | 200 `{ closed }` |"), "PUT は JSON のオブジェクトを本文に取る")
        self.assert_one(check("| `PUT /rpc/closings/:month` | パス: 月 | 200 `{ closed }` |"), "PUT は JSON のオブジェクトを本文に取る")
        self.assert_one(check("| `DELETE /rpc/absences` | 本文 `{ from, to }` | 204 |"), "DELETE は本文を取らない")

    def test_method_and_path(self):
        self.assert_one(check("| `PATCH /rpc/me` | `{ name }` | 200 `Me` |"), "PATCH は使わない")
        self.assert_one(check("| `POST /rpc/team-slacks/:team/test` | 本文 `{}` | 201 `{ code }` |"), "動詞で始めない（test）")

    def test_separate_columns_are_read_by_heading(self):
        head = "| メソッド | パス | 説明 | 入力 | 出力 |"
        self.assertEqual(check("| PUT | `/rpc/me` | 自分 | `{ name }` | 200 `Me` |", head=head), [])
        self.assert_one(check("| POST | `/rpc/me` | 自分 | `{ name }` | 200 `Me` |", head=head), "POST の成功は 201")

    def test_escaped_pipe_stays_in_the_cell(self):
        self.assert_one(check(r"| `POST /rpc/me` | `{ kind: 'a' \| 'b' }` | 200 `Me` |"), "POST の成功は 201")


class JobCreateTest(ProductCase):
    def create(self, contract):
        data = {**SAMPLE_PRODUCT, **({"api_contract": contract} if contract else {})}
        (self.root / "products" / "sample" / "product.json").write_text(json.dumps(data, ensure_ascii=False))
        bad = table("| `DELETE /rpc/absences` | なし | 200 `{ count }` |")
        plan = SAMPLE_PLAN.replace("{branch}", "feature/SMP-1").replace("なし（画面だけ）", bad)
        (self.sample_work / "plan-fe.md").write_text(plan)
        return self.sjob("create", SAMPLE_ID)

    def test_create_refuses_with_the_place_of_the_convention(self):
        r = self.create(SPEC)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("plan-fe.md: DELETE /rpc/absences: DELETE の成功は 204", r.stderr)
        self.assertIn("決まり: docs/conventions.md", r.stderr)
        self.assertFalse((self.sample_work / "job" / "job.json").exists())

    def test_pack_without_api_contract_is_not_checked(self):
        r = self.create(None)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_broken_api_contract_stops_only_its_own_product(self):
        r = self.create({"source": "x"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("api_contract は source", r.stderr)
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
