"""PR に載せる前後のスクリーンショット（factory/lib/pr_shots.py と job の撮影・掲載・env アダプタ）のテスト。

実行: python3 -m unittest factory.tests.test_pr_shots（ワークスペースのルートで）
"""

import importlib.machinery
import importlib.util
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zlib
from pathlib import Path

from factory.tests.test_factory import JOB_ID, WORKSPACE, sh
from factory.tests.test_parallel import PLAN_FE, ParallelTest

sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import pr_shots as PS  # noqa: E402
import product as P  # noqa: E402

BEFORE = "factory/before-TASK-9001-sample-work"


def png(path, width=8, shade=0):
    """1 色の PNG を書く。"""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + bytes([shade]) * width for _ in range(4))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, 4, 8, 0, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class ManifestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        png(self.d / "a-before.png", shade=1)
        png(self.d / "a-after.png", shade=2)

    def status(self, data, tasks=("screen",)):
        (self.d / PS.MANIFEST).write_text(json.dumps(data))
        return PS.status(self.d, list(tasks))

    def rows(self, *rows):
        return self.status({"tasks": {"screen": {"rows": list(rows)}}})

    ROW = {"screen": "一覧（1440px）", "before": "a-before.png", "after": "a-after.png"}

    def test_states(self):
        self.assertEqual(PS.status(self.d, ["screen"]), ("missing", []))
        self.assertEqual(self.rows(self.ROW), ("ok", []))
        self.assertEqual(self.rows({**self.ROW, "before": None}), ("ok", []))  # 新しい画面
        self.assertEqual(self.status({"tasks": {"screen": {"none": "型だけの変更"}}}), ("ok", []))
        self.assertEqual(self.status({"blocked": "開けない"}), ("blocked", ["開けない"]))
        self.assertEqual(self.status({"blocked": ""})[0], "invalid")
        (self.d / PS.MANIFEST).write_text("{")
        self.assertEqual(PS.status(self.d, ["screen"])[0], "invalid")

    def test_rejects_what_the_reviewer_could_not_compare(self):
        png(self.d / "wide.png", width=9)
        (self.d / "same.png").write_bytes((self.d / "a-before.png").read_bytes())
        (self.d / "text.png").write_text("x")
        cases = [
            ({**self.ROW, "after": "wide.png"}, "幅が違う"),
            ({**self.ROW, "after": "same.png"}, "同じ画像"),
            ({**self.ROW, "after": "text.png"}, "PNG ではない"),
            ({**self.ROW, "after": "none.png"}, "画像が無い"),
            ({**self.ROW, "after": "../a.png"}, "同じフォルダ"),
            ({**self.ROW, "before": None, "after": None}, "前も後も無い"),
            ({"screen": "一覧", "after": "a-after.png"}, "before が無い"),
            ({**self.ROW, "screen": "一覧 | 詳細"}, "表を壊す文字"),
        ]
        for row, message in cases:
            with self.subTest(message):
                state, why = self.rows(row)
                self.assertEqual(state, "invalid")
                self.assertIn(message, "\n".join(why))
        self.assertIn("重なっている", "\n".join(self.rows(self.ROW, self.ROW)[1]))
        self.assertIn("空", "\n".join(self.rows()[1]))
        self.assertIn("other: 記録が無い", "\n".join(self.status({"tasks": {"screen": {"none": "x"}}}, ("screen", "other"))[1]))

    def test_uploaded_images_are_referenced_by_url(self):
        entry = {"rows": [self.ROW]}
        self.assertEqual(PS.pending(entry, self.d, {}), ["a-before.png", "a-after.png"])
        body = PS.table(entry, self.d, {}).replace("./a-before.png", "https://x/1")
        found = PS.harvest(entry, self.d, body)
        self.assertEqual(list(found.values()), ["https://x/1"])
        self.assertEqual(PS.pending(entry, self.d, found), ["a-after.png"])
        self.assertEqual(PS.harvest(entry, self.d, body, known=["https://x/1"]), {})  # 前の round の画像
        self.assertIn("| 一覧（1440px） | ![前: 一覧（1440px）](https://x/1) | ![後: 一覧（1440px）](./a-after.png) |",
                      PS.table(entry, self.d, found))


class InsertTest(unittest.TestCase):
    def test_replaces_only_an_empty_section(self):
        for empty in ("なし", "", "特になし。", "| 画面 | 前 | 後 |\n|---|---|---|\n|  |  |  |"):
            with self.subTest(empty):
                self.assertEqual(PS.insert(f"## 概要\nx\n\n## 画面の変更\n\n{empty}\n\n## 判断\ny\n", "画面の変更", "T"),
                                 "## 概要\nx\n\n## 画面の変更\n\nT\n\n## 判断\ny\n")
        self.assertEqual(PS.insert("## 画面の変更\n文言を変えた\n", "画面の変更", "T"), "## 画面の変更\n\n文言を変えた\n\nT\n")

    def test_goes_before_the_subheading_or_to_the_end(self):
        self.assertEqual(PS.insert("## エビデンス　※任意\n\n### 関連\nz\n", "エビデンス", "T"), "## エビデンス　※任意\n\nT\n\n### 関連\nz\n")
        self.assertEqual(PS.insert("## 概要\nx\n", "画面の変更", "T"), "## 概要\nx\n\n## 画面の変更\n\nT\n")
        fenced = "```\n## 画面の変更\n```\n"
        self.assertTrue(PS.insert(fenced, "画面の変更", "T").startswith(fenced))

    def test_image_lines_pasted_by_hand(self):
        body = "## 画面の変更\r\n\r\n| 画面 | 前 |\r\n|---|---|\r\n| 一覧 | <img src=\"https://x\"> |\r\n\r\n## 次\r\n![x](https://y)\r\n"
        self.assertEqual(PS.image_lines(body, "画面の変更").splitlines()[-1], '| 一覧 | <img src="https://x"> |')
        self.assertEqual(PS.image_lines("## 画面の変更\nなし\n", "画面の変更"), "")
        self.assertEqual(PS.image_lines(body, "画面の変更", ignore=["https://x"]), "")


class PackTest(unittest.TestCase):
    def test_every_product_can_shoot_its_screens(self):
        """画面のあるリポは、env アダプタで撮れるか、撮れない印（env: false）がある。"""
        want = {"sample-product": ["web-app", "web-console"], "sample-secondary": ["web-console", "web-secondary"],
                "sample-board": ["sample-board"]}
        for prod in P.all_products():
            shot = sorted(r for r in prod.repos if prod.screen_globs(r) and prod.can_shoot(r))
            self.assertEqual(shot, want.get(prod.name, shot), prod.name)
            for r in prod.repos:
                if prod.screen_globs(r) and prod.repos[r].get("env") is not False:
                    self.assertTrue(prod.can_shoot(r), f"{prod.name} {r}: env アダプタを足すか、repos.{r}.env を false にする")

    def test_screen_files_leaves_out_tests(self):
        dsb = P.by_name("sample-board")
        files = ["packages/web/src/routes/a.tsx", "packages/web/src/routes/a.test.tsx", "packages/api/src/x.ts"]
        self.assertEqual(dsb.screen_files("sample-board", files), files[:1])

    def test_sample_secondary_shoots_but_does_not_run_acceptance(self):
        self.assertFalse(P.by_name("sample-secondary").accept_enabled)
        self.assertTrue(P.by_name("sample-product").accept_enabled)


FAKE_WT = """#!/bin/sh
echo "$*" >> "$FACTORY_WT_SLOTS.log"
[ "$1" != up ] || printf '%s\\t%s\\n' "$(($(wc -l < "$FACTORY_WT_SLOTS" 2>/dev/null || echo 0) + 3))" "$2" >> "$FACTORY_WT_SLOTS"
"""
# gh の代わり: PR の本文を持ち、--attach の画像を URL に置き換える（FAIL_ATTACH に名前のある画像は失敗する）
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
a, d = sys.argv[1:], Path(os.environ["FAKE_GH_DIR"])
with (d / "calls.jsonl").open("a") as f:
    f.write(json.dumps(a) + "\\n")
opt = lambda n: a[a.index(n) + 1]
name = lambda url: d / (url.rsplit("/", 1)[-1] + ".md")
if a[:2] == ["pr", "create"]:
    n = str(len(list(d.glob("*.md"))) + 1)
    (d / f"{n}.md").write_text(opt("--body"))
    print(f"https://github.com/x/y/pull/{n}")
elif a[:2] == ["pr", "edit"]:
    body, bad = opt("--body"), []
    for i, v in enumerate(a):
        if v == "--attach":
            img = a[i + 1]
            if not Path(img).is_file() or img[2:] == os.environ.get("FAIL_ATTACH"):
                bad.append(img)
            else:
                k = len((d / "calls.jsonl").read_text().splitlines())
                body = body.replace(f"]({img})", f"](https://assets/{k}/{img[2:]})")
    name(a[2]).write_text(body)
    if bad:
        sys.exit(f"failed to upload {bad}")
elif a[:2] == ["pr", "view"] and "body" in a:
    print(name(a[2]).read_text())
"""


class ShotsJobTest(ParallelTest):
    """画面を変えたタスクのある job が、撮影を通って、PR に表が載るまで。"""

    def setUp(self):
        super().setUp()
        (self.work / "plan-fe-console.md").write_text(PLAN_FE.replace("src/app/calc", "Management/src/app/calc"))
        (self.root / "fakebin" / "wt.sh").write_text(FAKE_WT)
        gh = self.root / "ghbin" / "gh"
        gh.parent.mkdir()
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.gh_dir = self.root / "gh"
        self.gh_dir.mkdir()
        self.env.update({"FAKE_GH_DIR": str(self.gh_dir), "PATH": f"{gh.parent}:{self.env.get('PATH', os.environ['PATH'])}"})

    def build_screen(self, body="export const sum = 1;\n"):
        self.commit_in("screen", {"Management/src/app/calc/calc.component.ts": body}, "画面")
        self.build_md("screen")

    def ok(self, *args, **kw):
        r = self.job(*args, **kw)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def next(self):
        return self.ok("next", JOB_ID)

    def shots(self):
        return self.work / "job" / "shots" / f"round-{self.state()['shots_round']}"

    def accepted(self):
        self.to_accepting()
        self.ok("env", JOB_ID, "up")
        self.write_result("ACCEPT: PASS", ["| A1 | AC-1 | OK | 合計が出た |"])

    def shoot(self, shade=2):
        png(self.shots() / "list-before.png", shade=1)
        png(self.shots() / "list-after.png", shade=shade)
        (self.shots() / "shots.json").write_text(json.dumps({"tasks": {"screen": {"rows": [
            {"screen": "合計（1440px）", "before": "list-before.png", "after": "list-after.png"}]}}}))

    def to_reviewing(self):
        self.accepted()
        self.ok("env", JOB_ID, "before")
        self.shoot()
        self.ok("env", JOB_ID, "down")
        self.ok("advance", JOB_ID, "reviewing")

    def open_prs(self):
        del self.env["FACTORY_DRY_REMOTE"]
        self.write_review("VERDICT: PASS")
        return self.job("approve-and-open")

    def pr_text(self, tid="screen"):
        return (self.gh_dir / (self.state()["tasks"][tid]["pr"].rsplit("/", 1)[-1] + ".md")).read_text()

    def attached(self):
        calls = [json.loads(ln) for ln in (self.gh_dir / "calls.jsonl").read_text().splitlines()]
        return [c[i + 1] for c in calls for i, v in enumerate(c) if v == "--attach"]

    def test_next_walks_through_both_screens_and_the_shooting(self):
        self.accepted()
        self.assertEqual(self.state()["shot_tasks"], ["screen"])
        r = self.job("advance", JOB_ID, "reviewing")
        self.assertIn("画面が起動したまま", r.stderr)
        self.assertIn("env before", self.next())
        self.ok("env", JOB_ID, "before")
        env = (self.shots() / "env.md").read_text()
        self.assertIn(BEFORE, env)
        self.assertIn("http://localhost:14203", env)
        self.assertIn("http://localhost:14204", env)
        before_fe = Path(sh("git", "worktree", "list", "--porcelain", cwd=self.fe).stdout.split(f"\nbranch refs/heads/{BEFORE}")[0]
                         .rsplit("worktree ", 1)[1].splitlines()[0])
        self.assertFalse((before_fe / "Management").exists())  # 変更の前の中身
        self.assertIn("shots sonnet", self.next())
        prompt = self.ok("shots-start", JOB_ID)
        self.assertIn("Management/src/app/calc/calc.component.ts", prompt)
        self.assertIn("rules/pr-screenshots.md", prompt)
        self.assertIn("wait shots", self.next())
        self.assertEqual(self.job("shots-start", JOB_ID).returncode, 1)
        self.assertEqual(self.job("shots-check", JOB_ID).returncode, 1)
        self.shoot(shade=1)  # 前と後が同じ画像
        self.assertIn("resume shots", self.next())
        self.assertIn("同じ画像", self.job("shots-check", JOB_ID).stderr)
        self.shoot()
        self.ok("shots-check", JOB_ID)
        self.assertIn("env down", self.next())
        self.ok("env", JOB_ID, "down")
        self.assertIn(f"destroy {BEFORE}", Path(f"{self.slots}.log").read_text())
        self.assertEqual(list(self.shots().glob("login-url*")), [])
        self.assertIn("advance reviewing", self.next())
        self.ok("advance", JOB_ID, "reviewing")

    def test_reviewing_is_refused_without_the_shots(self):
        self.accepted()
        self.ok("env", JOB_ID, "down")
        r = self.job("advance", JOB_ID, "reviewing")
        self.assertEqual(r.returncode, 1)
        self.assertIn("まだ撮っていない", r.stderr)

    def test_table_and_images_go_to_the_pr_and_are_not_uploaded_twice(self):
        self.to_reviewing()
        self.assertIn("Screenshots:", self.ok("brief", JOB_ID, "review", "code"))
        r = self.open_prs()
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.pr_text()
        self.assertRegex(text, r"## エビデンス\n\n\| 画面 \| 前 \| 後 \|\n.*\n\| 合計（1440px） \| !\[前: 合計（1440px）\]\(https://assets/\d+/list-before.png\)")
        self.assertNotIn("画面 | 前", self.pr_text("calc"))
        self.assertEqual(self.attached(), ["./list-before.png", "./list-after.png"])
        self.assertNotIn("](./", (self.work / "job" / "tasks" / "screen" / "pr-body.md").read_text())
        # BE だけの作り直し: 撮り直さず、画像も上げ直さずに、表は残る
        self.ok("feedback", JOB_ID, "calc", input="直して")
        self.rebuild_reworked(1)
        self.assertIn("advance reviewing", self.next())
        self.ok("advance", JOB_ID, "reviewing")
        self.write_review("VERDICT: PASS")
        self.ok("advance", JOB_ID, "human-review")  # APPROVE は引き継ぐ
        self.assertEqual(self.pr_text(), text)
        self.assertEqual(len(self.attached()), 2)

    def test_failed_upload_stops_and_the_rerun_uploads_only_the_rest(self):
        self.to_reviewing()
        self.env["FAIL_ATTACH"] = "list-after.png"
        r = self.open_prs()
        self.assertEqual(r.returncode, 1)
        self.assertIn("list-after.png", r.stderr)
        self.assertNotEqual(self.state()["stage"], "human-review")
        del self.env["FAIL_ATTACH"]
        self.ok("advance", JOB_ID, "human-review")
        self.assertEqual(self.attached(), ["./list-before.png", "./list-after.png", "./list-after.png"])
        self.assertNotIn("](./", self.pr_text())

    def test_blocked_goes_to_human_and_skip_writes_the_reason(self):
        self.accepted()
        self.ok("env", JOB_ID, "before")
        (self.shots() / "shots.json").write_text('{"blocked": "地図が出ない"}')
        self.ok("env", JOB_ID, "down")
        self.assertIn("advance needs-human", self.next())
        self.ok("advance", JOB_ID, "needs-human", input="")
        self.assertIn("地図が出ない", self.state()["needs_human"]["reason"])
        self.assertEqual(self.job("shots-skip", JOB_ID, input=" ").returncode, 1)
        self.ok("shots-skip", JOB_ID, input="手元では地図の鍵が無い")
        self.ok("advance", JOB_ID, "integrating")
        self.ok("gate-integration")
        self.ok("advance", JOB_ID, "reviewing")  # 受け入れテストの PASS も引き継ぐ
        r = self.open_prs()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("前後のスクリーンショットは撮れなかった: 手元では地図の鍵が無い", self.pr_text())

    def test_skipping_a_reshoot_does_not_leave_the_old_table(self):
        self.to_reviewing()
        self.assertEqual(self.open_prs().returncode, 0)
        self.assertIn("https://assets/", self.pr_text())
        self.ok("feedback", JOB_ID, "screen", input="直して")
        self.ok("task", JOB_ID, "screen", "build")
        self.commit_in("screen", {"Management/src/app/calc/calc.component.ts": "export const sum = 2;\n"}, "直す")
        self.build_md("screen")
        self.finish("screen")
        self.ok("advance", JOB_ID, "integrating")
        self.ok("gate-integration")
        self.ok("advance", JOB_ID, "accepting")
        self.ok("env", JOB_ID, "up")
        self.write_result("ACCEPT: PASS", ["| A1 | AC-1 | OK | 合計が出た |"])
        self.ok("env", JOB_ID, "down")
        self.ok("shots-skip", JOB_ID, input="地図が出ない")
        self.ok("advance", JOB_ID, "reviewing")
        self.write_review("VERDICT: PASS")
        self.ok("advance", JOB_ID, "human-review")
        self.assertNotIn("https://assets/", self.pr_text())
        self.assertIn("撮れなかった: 地図が出ない", self.pr_text())

    def test_infra_repo_is_not_started(self):
        loader = importlib.machinery.SourceFileLoader("factory_job", str(WORKSPACE / "factory" / "bin" / "job"))
        J = importlib.util.module_from_spec(importlib.util.spec_from_loader("factory_job", loader))
        loader.exec_module(J)
        job = {"id": JOB_ID, "product": "sample-product", "tasks": {"a": {"repo": "web-console"}, "b": {"repo": "aws-terraform"}}}
        self.assertEqual(J.env_repos(job), ["web-console"])

    def test_reshoot_does_not_rerun_acceptance(self):
        self.accepted()
        self.ok("env", JOB_ID, "down")
        self.ok("advance", JOB_ID, "needs-human", input="撮れない")
        self.ok("advance", JOB_ID, "integrating")
        self.ok("gate-integration")
        self.ok("advance", JOB_ID, "accepting")
        s = self.state()
        self.assertEqual((s["accept_round"], s["shots_round"]), (1, 2))
        self.assertIn("前後のスクリーンショットの画面を起動", self.next())

    def test_cleanup_removes_the_before_branch(self):
        self.to_reviewing()
        before = sh("git", "branch", "--list", BEFORE, cwd=self.fe).stdout
        self.assertTrue(before.strip())
        self.ok("abandon", JOB_ID, input="やめる")
        self.ok("cleanup", JOB_ID)
        self.assertEqual(sh("git", "branch", "--list", BEFORE, cwd=self.fe).stdout, "")


for _name in [n for n in dir(ParallelTest) if n.startswith("test_")]:  # 道具だけを借りて、親のテストは流し直さない
    setattr(ShotsJobTest, _name, None)


class AdapterTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()

    def run_env(self, product, *args, **env):
        return subprocess.run(["sh", str(WORKSPACE / "products" / product / "adapters" / "env.sh"), *args],
                              capture_output=True, text=True, env={**os.environ, **env})

    def test_sample_secondary_uses_its_own_ports_and_product(self):
        wt = self.d / "wt.sh"
        wt.write_text(FAKE_WT)
        wt.chmod(0o755)
        slots = self.d / "slots.tsv"
        slots.touch()
        env = {"FACTORY_WT": str(wt), "FACTORY_WT_SLOTS": str(slots)}
        r = self.run_env("sample-secondary", "up", "factory/x", "backend", "web-console", "web-secondary", **env)
        self.assertEqual(r.stdout.splitlines(), ["slot=3", "backend=http://localhost:18103", "web-console=http://localhost:14303",
                                                 "web-secondary=http://localhost:14503"], r.stderr)
        self.run_env("sample-secondary", "destroy", "factory/x", **env)
        self.assertEqual(Path(f"{slots}.log").read_text().splitlines(),
                         ["up factory/x --product sample-secondary", "destroy factory/x --product sample-secondary"])

    def dsb(self, server):
        repo = self.d / "repos" / "sample-board"
        (repo / "packages" / "web").mkdir(parents=True)
        sh("git", "init", "-q", "-b", "factory/x", cwd=repo)
        sh("git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x", cwd=repo)
        node = self.d / "node"
        node.write_text(f"#!{sys.executable}\n" + textwrap.dedent(server))
        node.chmod(0o755)
        return {"FACTORY_ROOT": str(self.d), "FACTORY_NODE": str(node), "FACTORY_BOARD_READY_SEC": "20"}

    def test_sample_board_starts_and_stops_api_and_web(self):
        env = self.dsb("""
            import http.server, os, sys
            port = int(os.environ.get("PORT") or sys.argv[sys.argv.index("--port") + 1])
            http.server.HTTPServer(("127.0.0.1", port), http.server.SimpleHTTPRequestHandler).serve_forever()
            """)
        self.addCleanup(self.run_env, "sample-board", "down", "factory/x", **env)
        r = self.run_env("sample-board", "up", "factory/x", "sample-board", **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "slot=factory/x")
        port = int(r.stdout.strip().rsplit(":", 1)[1])
        socket.create_connection(("127.0.0.1", port), timeout=5).close()
        self.assertEqual(self.run_env("sample-board", "destroy", "factory/x", **env).returncode, 0)
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
            except OSError:
                break
            subprocess.run(["sleep", "0.1"])
        else:
            self.fail("画面が止まっていない")
        self.assertEqual(self.run_env("sample-board", "destroy", "factory/x", **env).returncode, 0)  # 何度でも

    def test_sample_board_reports_a_server_that_died(self):
        env = self.dsb("import sys\nsys.exit('vite が壊れた')\n")
        r = self.run_env("sample-board", "up", "factory/x", "sample-board", **env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("vite が壊れた", r.stderr)
        self.assertEqual(list((self.d / ".dev" / "dsb").glob("*.json")), [])


if __name__ == "__main__":
    unittest.main()
