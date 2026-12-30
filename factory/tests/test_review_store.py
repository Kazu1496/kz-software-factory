"""pr-review のレビューページの保存と投稿（.claude/skills/pr-review/review_store.py）と、ビルドが書く画面用のデータ
（build-review-page.py の data.json）のテスト。serve-review-page.py と factory のダッシュボードが同じものを使う。

gh は偽物を PATH の先頭に置く。
実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from factory.tests.test_factory import WORKSPACE

PR_REVIEW = WORKSPACE / ".claude" / "skills" / "pr-review"
sys.path.insert(0, str(PR_REVIEW))
import review_store as RS  # noqa: E402

MUST = RS.BADGE_MD["must"]
IMO = RS.BADGE_MD["imo"]

# 投稿の偽物: pr view は calls/head と " OPEN"、api --input は payload を写して URL を返す
FAKE_GH_POST = """#!/bin/sh
calls={calls}
if [ "$1" = pr ]; then cat "$calls/head"; echo " $(cat "$calls/pr_state" 2>/dev/null || echo OPEN)"; exit 0; fi
while [ $# -gt 0 ]; do if [ "$1" = --input ]; then n=$(ls "$calls" | grep -c payload); cp "$2" "$calls/payload$n.json"; fi; shift; done
echo https://github.com/o/r/pull/7#pullrequestreview-1
"""


class FakeGh:
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        old = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{self.bin}:{old}"
        self.addCleanup(os.environ.__setitem__, "PATH", old)

    def gh(self, script):
        path = self.bin / "gh"
        path.write_text(script)
        path.chmod(0o755)


class BuildReviewTest(unittest.TestCase):
    META = {"repo": "o/r", "pr": 7, "head": "h1",
            "findings": [{"id": "a01", "path": "a.py", "line": 2, "side": "R", "badge": "must", "body": "AI の本文"},
                         {"id": "a02", "path": None, "line": None, "badge": "imo", "body": "全体への指摘"},
                         {"id": "a03", "path": "a.py", "line": 3, "side": "R", "badge": "ask", "body": "不採用"}]}

    def test_only_accepted_findings_and_line_comments_with_badges(self):
        state = {"ai": {"a01": {"decision": "accept", "text": "直した本文", "badge": "must"},
                        "a02": {"decision": "accept"}, "a03": {"decision": "reject"}},
                 "lines": {"s01_4": {"file": "b.py", "line": 9, "side": "L", "badge": "imo", "text": " 行のコメント \n"},
                           "s01_5": {"file": "b.py", "line": 10, "text": "   "}},
                 "submit": {"main": {"event": "REQUEST_CHANGES", "body": "全体"}}}
        built = RS.build_review(self.META, state)
        p = built["payload"]
        self.assertEqual(p["event"], "REQUEST_CHANGES")
        self.assertEqual(p["body"], f"全体\n\n{IMO}\n\n全体への指摘")
        self.assertEqual(p["comments"], [
            {"path": "a.py", "line": 2, "side": "RIGHT", "body": f"{MUST}\n\n直した本文"},
            {"path": "b.py", "line": 9, "side": "LEFT", "body": f"{IMO}\n\n行のコメント"}])
        self.assertEqual((built["general"], built["undecided"], built["intent"]), (1, 0, "fix"))
        self.assertEqual(built["badges"], {"must": 1, "imo": 2})

    def test_self_pr_is_always_comment(self):
        built = RS.build_review({**self.META, "self_pr": True}, {"submit": {"main": {"event": "APPROVE"}}})
        self.assertEqual(built["payload"]["event"], "COMMENT")
        self.assertEqual(built["undecided"], 3)


class PostBase(FakeGh):
    """投稿のテストの土台（偽の gh・ページの作業フォルダ・state と、書き込みの手助け）"""

    def setUp(self):
        super().setUp()
        self.calls = self.dir / "calls"
        self.calls.mkdir()
        (self.calls / "head").write_text("h1")
        self.gh(FAKE_GH_POST.format(calls=self.calls))
        self.html = self.dir / "page" / "review.html"  # 無くてよい（factory は html を書かない）
        self.html.parent.mkdir()
        self.state = RS.State(self.html.with_suffix(".state.json"))
        self.meta = {"repo": "o/r", "pr": 7, "head": "h1", "factory_job": "TASK-1/x", "self_pr": False,
                     "files": ["a.py"], "diff_lines": {"a.py": {"R": [1, 2], "L": []}}, "findings": []}

    def line(self, key, line, text="直す", file="a.py", badge="must"):
        self.state.put("lines", key, {"step": "s01", "idx": 1, "file": file, "line": line, "side": "R", "badge": badge, "text": text})

    def submit(self, event="COMMENT", intent="fix", body="全体"):
        self.state.put("submit", "main", {"event": event, "intent": intent, "body": body})

    def post(self, **req):
        return RS.post(self.meta, self.state, {"event": "COMMENT", "intent": "fix", "comments": 1, "body": True, **req}, self.html)

    def payloads(self):
        return [json.loads(p.read_text()) for p in sorted(self.calls.glob("payload*.json"))]

    def refused(self, code, pattern, **req):
        with self.assertRaises(RS.PostError) as cm:
            self.post(**req)
        self.assertEqual(cm.exception.code, code)
        self.assertRegex(str(cm.exception), pattern)
        self.assertEqual(self.payloads(), [])  # GitHub には送っていない
        return cm.exception


class PostTest(PostBase, unittest.TestCase):
    def test_posts_records_and_archives(self):
        self.line("s01_1", 2)
        self.submit()
        self.state.put("notes", "s01", {"text": "自分用"})
        rec = self.post()
        self.assertEqual((rec["event"], rec["intent"], rec["comments"], rec["factory_job"]), ("COMMENT", "fix", 1, "TASK-1/x"))
        self.assertEqual(rec["review"]["comments"][0]["body"], f"{MUST}\n\n直す")
        [payload] = self.payloads()
        self.assertEqual((payload["commit_id"], payload["body"]), ("h1", "全体"))
        posts = json.loads(self.html.with_suffix(".posted.json").read_text())["posts"]
        self.assertEqual([p["url"] for p in posts], ["https://github.com/o/r/pull/7#pullrequestreview-1"])
        snap = RS.State(self.state.path).snapshot()
        self.assertEqual((snap["lines"], snap["submit"]), ({}, {}))
        self.assertEqual(list(snap["notes"]), ["s01"])  # 自分用メモは残す
        self.assertEqual(snap["archived"][0]["lines"]["s01_1"]["text"], "直す")
        # 同じ head には 2 回目を投稿しない（force なら投稿する）
        self.line("s01_2", 1)
        self.submit()
        with self.assertRaises(RS.PostError) as cm:
            self.post()
        self.assertIn("もう投稿しています", str(cm.exception))
        self.post(force=True)
        self.assertEqual(len(self.payloads()), 2)

    def test_count_mismatch_is_refused(self):
        self.line("s01_1", 2)
        self.submit()
        self.refused(409, "表示と保存済みの内容が合いません", comments=2)
        self.refused(409, "表示と保存済みの内容が合いません", body=False)
        self.refused(409, "表示と保存済みの内容が合いません", event="APPROVE")

    def test_head_changed_or_closed_is_refused(self):
        self.line("s01_1", 2)
        self.submit()
        (self.calls / "head").write_text("h2")
        self.refused(409, "PR が更新されました")
        (self.calls / "head").write_text("h1")
        (self.calls / "pr_state").write_text("MERGED")
        self.refused(409, "open ではありません")

    def test_stale_line_is_listed(self):
        self.line("s01_1", 2)
        self.line("s02_1", 5, file="gone.py")
        self.line("s01_2", 9)
        self.submit()
        e = self.refused(409, "差分に無い行への行コメントが 2 件", comments=3)
        self.assertEqual(sorted(x["id"] for x in e.extra["stale"]), ["s01_2", "s02_1"])

    def test_factory_comment_needs_intent(self):
        self.line("s01_1", 2)
        self.submit(intent=None)
        self.refused(400, "「このあと」", intent=None)

    def test_next_only_fix_needs_next_choice(self):
        """next だけを「直してもらう」で投稿させない。「next も直してもらう」か「OK」を選ばせる。"""
        self.line("s01_1", 2, badge="next")
        self.submit(body="")
        self.refused(400, "next だけ", body=False)
        self.submit(intent="fix_next", body="")
        rec = self.post(intent="fix_next", body=False)
        self.assertEqual((rec["intent"], rec["badges"]), ("fix_next", {"next": 1}))

    def test_self_pr_posts_comment_only(self):
        self.meta["self_pr"] = True
        self.line("s01_1", 2)
        self.submit(event="APPROVE", intent="ok")
        self.refused(409, "表示と保存済みの内容が合いません", event="APPROVE")
        rec = self.post(intent="ok")
        self.assertEqual((rec["event"], rec["intent"]), ("COMMENT", "ok"))

    def test_nothing_to_post_and_no_meta(self):
        self.refused(400, "投稿する内容がありません", comments=0, body=False)
        with self.assertRaises(RS.PostError) as cm:
            RS.post({}, self.state, {}, self.html)
        self.assertIn("meta.json", str(cm.exception))


class ParseSaveTest(unittest.TestCase):
    def test_accepts_kinds_and_rejects_bad_ids(self):
        self.assertEqual(RS.parse_save({"kind": "notes", "id": "s01", "value": None}), ("notes", "s01", None))
        for bad in ({"kind": "x", "id": "s01"}, {"kind": "lines", "id": "../a"}, {"kind": "ai", "id": "a01", "value": []}, []):
            with self.assertRaises(RS.PostError):
                RS.parse_save(bad)

    def test_loopback_host(self):
        self.assertTrue(RS.loopback_host("127.0.0.1:18900"))
        self.assertTrue(RS.loopback_host("localhost"))
        self.assertFalse(RS.loopback_host("evil.example:18900"))
        self.assertFalse(RS.loopback_host(None))


DIFF = textwrap.dedent("""\
    diff --git a/a.py b/a.py
    index 1..2 100644
    --- a/a.py
    +++ b/a.py
    @@ -1,2 +1,3 @@
     x = 1
    -y = 2
    +y = 3
    +z = "</script>"
    diff --git a/docs/b.md b/docs/b.md
    new file mode 100644
    --- /dev/null
    +++ b/docs/b.md
    @@ -0,0 +1,2 @@
    +# 見出し
    +本文
    """)

FAKE_GH_BUILD = """#!/usr/bin/env python3
import json, sys
a = sys.argv[1:]
if a[:2] == ["pr", "view"]:
    print(json.dumps({"title": "[1/2] feat(x): 足し算", "author": {"login": "me"}, "baseRefName": "master", "additions": 3,
                      "deletions": 1, "url": "https://github.com/o/r/pull/7", "headRefOid": "h1",
                      "files": [{"path": "a.py", "additions": 2, "deletions": 1}, {"path": "docs/b.md", "additions": 2, "deletions": 0}]}))
elif a[:2] == ["pr", "diff"]:
    sys.stdout.write(open(%r).read())
elif a[0] == "api" and "contents/docs/b.md" in a[-1]:
    sys.stdout.write("# 見出し\\n本文\\n")
else:
    sys.exit("unexpected gh " + " ".join(a))
"""

CONTENT = {
    "pr": 7, "repo": "o/r", "title": "足し算", "ticket": "TASK-1",
    "requirements": {"goal": "足す", "done": [{"text": "足せる"}], "not_doing": []},
    "overview": {"request": {"text": "要求"}, "agreement": {"text": "合意"}, "approach": [{"text": "方針", "steps": [1]}],
                 "diagrams": [], "data": [], "interfaces": []},
    "ai_findings": [{"path": "a.py", "line": 3, "badge": "must", "confidence": 2, "uncertainty": "intent",
                     "category": "bug", "title": "引用符", "body": "本文"}],
    "factory_job": "TASK-1/x",
    "steps": [{"label": "calc", "files": ["a.py"]}, {"label": "docs", "files": ["docs/b.md"]}],
}


class BuildDataTest(FakeGh, unittest.TestCase):
    def build(self, *flags):
        out = self.dir / "page" / "review.html"
        out.parent.mkdir(exist_ok=True)
        content = self.dir / "content.json"
        content.write_text(json.dumps(CONTENT, ensure_ascii=False))
        env = {**os.environ, "PR_REVIEW_METRICS_DB": str(self.dir / "metrics.sqlite")}
        r = subprocess.run([sys.executable, str(PR_REVIEW / "build-review-page.py"), *flags, str(content), str(out)],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return out

    def setUp(self):
        super().setUp()
        diff = self.dir / "diff.txt"
        diff.write_text(DIFF)
        self.gh(FAKE_GH_BUILD % str(diff))

    def test_factory_json_overlays_content(self):
        """factory が組み立てるページ: 隣の factory.json の欄（pr・requirements など）が content.json の上に重なる。"""
        (self.dir / "factory.json").write_text(json.dumps({"requirements": {**CONTENT["requirements"], "goal": "factory の要件"}},
                                                          ensure_ascii=False))
        data = json.loads(self.build().with_suffix(".data.json").read_text())
        self.assertIn('<p class="goal">factory の要件</p>', data["requirements_html"])

    def test_data_matches_what_the_page_embeds(self):
        out = self.build()
        html = out.read_text()
        data = json.loads(out.with_suffix(".data.json").read_text())

        def embedded(name):
            m = re.search(rf'<script type="application/json" id="{name}">(.*?)</script>', html, re.S)
            return json.loads(m.group(1))

        for name in ("page", "steps", "findings", "rereview"):
            self.assertEqual(data[name], embedded(name), name)
        self.assertEqual((data["h1"], data["eyebrow"], data["author"]), ("足し算", "PR #7 · [1/2] · TASK-1", "me"))
        self.assertIn('<p class="goal">足す</p>', data["requirements_html"])
        self.assertIn("ファイルを読み始める", data["overview_html"])
        # 差分・.md の原文は逃がさずに持つ（html は </script を逃がす）
        self.assertIn('+z = "</script>"', data["texts"]["d01"])
        self.assertIn('+z = "<\\/script>"', html)
        self.assertEqual(data["texts"]["m02_1"], "# 見出し\n本文\n")
        self.assertEqual(data["steps"][1]["md"], [{"id": "m02_1", "file": "docs/b.md", "isNew": True}])
        self.assertTrue(out.with_suffix(".meta.json").exists())

    def test_data_only_does_not_write_the_page(self):
        out = self.build("--data-only")
        self.assertFalse(out.exists())
        self.assertTrue(out.with_suffix(".data.json").exists())
        meta = json.loads(out.with_suffix(".meta.json").read_text())
        self.assertEqual((meta["head"], meta["factory_job"]), ("h1", "TASK-1/x"))
        self.assertEqual(meta["diff_lines"]["a.py"]["R"], [1, 2, 3])


class RoundTest(PostBase, unittest.TestCase):
    """投稿に成功したらそのページのラウンドを rounds.json に確定する（再レビューの起点になる）"""

    def rounds(self):
        return json.loads(self.html.with_suffix(".rounds.json").read_text())["rounds"]

    def test_post_finalizes_the_round_of_the_page(self):
        self.line("s01_1", 2)
        self.submit()
        rec = self.post()
        self.assertEqual(rec["round"], 1)
        [r] = self.rounds()
        self.assertEqual((r["round"], r["head"], r["previous_head"], r["event"], r["url"]),
                         (1, "h1", None, "COMMENT", "https://github.com/o/r/pull/7#pullrequestreview-1"))
        self.assertEqual(RS.finalized_round(self.meta, self.html)["round"], 1)
        # 同じ head にもう一度（force で）投稿しても、ラウンドは増えない
        self.line("s01_2", 1)
        self.submit()
        with self.assertRaises(RS.PostError) as cm:
            self.post()
        self.assertEqual(cm.exception.extra["finalized"]["round"], 1)
        self.post(force=True)
        self.assertEqual(len(self.rounds()), 1)

    def test_next_round_starts_from_the_finalized_head(self):
        self.line("s01_1", 2)
        self.submit()
        self.post()
        # 作者が直して PR が h2 に。再レビューのページは previous_head = h1 で作られる
        (self.calls / "head").write_text("h2")
        self.meta = {**self.meta, "head": "h2", "previous_head": "h1"}
        self.assertIsNone(RS.finalized_round(self.meta, self.html))
        self.line("s01_1", 2)
        self.submit()
        self.assertEqual(self.post()["round"], 2)
        self.assertEqual([(r["round"], r["head"], r["previous_head"]) for r in self.rounds()],
                         [(1, "h1", None), (2, "h2", "h1")])

    def test_rounds_are_derived_from_posts_for_older_pages(self):
        posted = self.html.with_suffix(".posted.json")
        posted.write_text(json.dumps({"posts": [{"head": "h0", "event": "COMMENT", "url": "u0"},
                                                {"head": "h0", "event": "COMMENT", "url": "u0b"},
                                                {"head": "h1", "event": "APPROVE", "url": "u1"}]}))
        self.assertEqual([(r["round"], r["head"], r["previous_head"], r["url"]) for r in RS.read_rounds(self.html)],
                         [(1, "h0", None, "u0"), (2, "h1", "h0", "u1")])
        self.assertEqual(RS.finalized_round(self.meta, self.html)["round"], 2)

    def test_manual_post_is_recorded_like_the_button(self):
        self.line("s01_1", 2)
        self.submit()
        rec = RS.record_manual_post(self.meta, self.state, "COMMENT", "https://github.com/o/r/pull/7#r2", self.html)
        self.assertEqual((rec["round"], rec["via"], rec["comments"]), (1, "manual", 1))
        self.assertEqual(RS.read_posts(self.html.with_suffix(".posted.json"))[0]["url"], "https://github.com/o/r/pull/7#r2")
        self.assertEqual(RS.State(self.state.path).snapshot()["lines"], {})

    def test_manual_post_counts_badges_from_the_sent_payload(self):
        self.line("s01_1", 2)
        self.submit()
        sent = {"commit_id": "h1", "body": "全体", "comments": [{"path": "a.py", "line": 2, "side": "RIGHT", "body": f"{IMO}\n\n直す"}]}
        rec = RS.record_manual_post(self.meta, self.state, "COMMENT", "u", self.html, sent)
        self.assertEqual((rec["comments"], rec["badges"]), (1, {"imo": 1}))

    def test_posts_missing_from_rounds_json_are_added(self):
        # rounds.json を書かない古いサーバが、確定のあとに次の head へ投稿した
        self.html.with_suffix(".rounds.json").write_text(json.dumps({"rounds": [{"round": 1, "head": "h0", "previous_head": None}]}))
        self.html.with_suffix(".posted.json").write_text(json.dumps({"posts": [{"head": "h0"}, {"head": "h1", "url": "u1"}]}))
        self.assertEqual([(r["round"], r["head"], r["previous_head"]) for r in RS.read_rounds(self.html)],
                         [(1, "h0", None), (2, "h1", "h0")])
        self.assertEqual(RS.finalized_round(self.meta, self.html)["round"], 2)


class FinalizedPageServerTest(FakeGh, unittest.TestCase):
    """確定したページは、サーバが自分用メモ以外の保存を断り、/head で確定を知らせる"""

    def setUp(self):
        super().setUp()
        self.gh("#!/bin/sh\necho h1\n")
        page = self.dir / "page"
        page.mkdir()
        self.html = page / "review.html"
        self.html.write_text("<html></html>")
        self.html.with_suffix(".meta.json").write_text(json.dumps({"repo": "o/r", "pr": 7, "head": "h1"}))
        self.html.with_suffix(".rounds.json").write_text(json.dumps({"rounds": [{"round": 1, "head": "h1", "event": "COMMENT"}]}))
        # 起動中のページの登録（~/.claude/pr-review/pages）を汚さないよう HOME も一時フォルダにする
        env = {**os.environ, "PR_REVIEW_METRICS_DB": str(self.dir / "m.sqlite"), "HOME": str(self.dir)}
        self.proc = subprocess.Popen([sys.executable, str(PR_REVIEW / "serve-review-page.py"), str(self.html)],
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
        self.addCleanup(self.proc.wait)
        self.addCleanup(self.proc.terminate)
        self.url = re.match(r"READY (\S+)", self.proc.stdout.readline()).group(1).rstrip("/")

    def req(self, path, body=None):
        import urllib.error
        import urllib.request
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=10) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_finalized_page_refuses_edits_but_keeps_notes(self):
        code, head = self.req("/head")
        self.assertEqual((code, head["finalized"]["round"], head["changed"]), (200, 1, False))
        code, body = self.req("/save", {"kind": "lines", "id": "s01_1", "value": {"text": "x"}})
        self.assertEqual(code, 409)
        self.assertIn("ラウンド 1", body["error"])
        self.assertEqual(self.req("/save", {"kind": "notes", "id": "s01", "value": {"text": "メモ"}})[0], 200)
        self.assertEqual(json.loads(self.html.with_suffix(".state.json").read_text())["lines"], {})


if __name__ == "__main__":
    unittest.main()
