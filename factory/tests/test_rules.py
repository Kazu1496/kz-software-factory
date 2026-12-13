"""ルールの層（共通・プロダクト・playbook・対象リポ）と job brief のテスト。

実行: PYTHONPATH=factory/tests python3 -m unittest factory.tests.test_rules（ワークスペースのルートで）
"""

import json
import shutil
import textwrap
import unittest

from factory.tests.test_factory import JOB_ID, WORKSPACE, FactoryCase, sh


def rule(scope="", disabled=False, body="中身"):
    head = f"applies_to: {scope}\n" if scope else ""
    head += "disabled: true\n" if disabled else ""
    return f"---\n{head}---\n# ルール\n{body}\n" if head else f"# ルール\n{body}\n"


class RulesCase(FactoryCase):
    """共通ルールとパックを一時ディレクトリに置く。SAMPLE のパックを写し、ルールだけ差し替える。"""

    def setUp(self):
        super().setUp()
        self.common = self.root / "rules"
        self.common.mkdir()
        self.env["FACTORY_RULES"] = str(self.common)
        products = self.root / "products"
        shutil.copytree(WORKSPACE / "products" / "sample-product", products / "sample-product")
        self.env["FACTORY_PRODUCTS"] = str(products)
        self.pack = products / "sample-product"
        shutil.rmtree(self.pack / "rules")
        (self.pack / "rules").mkdir()

    def put(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def brief(self, *args):
        return self.job("brief", JOB_ID, *args)

    def started(self):
        self.start()  # calc（backend）の worktree ができる
        return self.brief("calc")


class RulesTest(RulesCase):
    def test_builder_gets_layers_in_order_filtered_by_role_and_stage(self):
        self.put(self.common / "all.md", rule())
        self.put(self.common / "be-build.md", rule("{role: [be], stage: [build]}"))
        self.put(self.common / "fe-only.md", rule("{role: [fe]}"))
        self.put(self.common / "review-only.md", rule("{stage: [review]}"))
        self.put(self.common / "README.md", "説明")
        self.put(self.pack / "rules" / "product.md", rule("{role: [be]}"))
        r = self.started()
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("Task: calc. Repo: backend. Role: be.", out)
        self.assertIn("Red first: yes. Trace AC: yes.", out)
        names = [line.split("] ", 1)[1].rsplit("/", 1)[1] for line in out.splitlines() if line.startswith("- [")]
        self.assertEqual(names[:3], ["all.md", "be-build.md", "product.md"])
        self.assertEqual(names[3], "backend.md")  # playbook
        self.assertNotIn("fe-only.md", names)
        self.assertNotIn("review-only.md", names)
        self.assertNotIn("README.md", names)

    def test_repo_rules_are_read_from_the_task_worktree(self):
        self.put(self.backend / "CLAUDE.md", "# BE\n")
        sh("git", "add", "CLAUDE.md", cwd=self.backend)
        sh("git", "commit", "-q", "-m", "規約", cwd=self.backend)
        sh("git", "push", "-q", "origin", "master", cwd=self.backend)
        r = self.started()
        self.assertEqual(r.returncode, 0, r.stderr)
        wt = self.state()["tasks"]["calc"]["worktree"]
        self.assertIn(f"- [リポ:backend] {wt}/CLAUDE.md", r.stdout)

    def test_reviewer_gets_review_rules_and_viewpoints_without_playbook(self):
        self.put(self.common / "build-only.md", rule("{stage: [build]}"))
        self.put(self.common / "both.md", rule("{stage: [build, review]}"))
        self.to_reviewing()
        r = self.brief("review", "code")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Review round: 1.", r.stdout)
        self.assertIn("Task: calc. Repo: backend.", r.stdout)
        self.assertIn(f"Viewpoints（プロダクトの観点）: {self.pack}/review/code.md", r.stdout)
        self.assertIn("both.md", r.stdout)
        self.assertNotIn("build-only.md", r.stdout)
        self.assertNotIn("playbook", r.stdout)
        self.assertEqual(self.brief("review", "approve").returncode, 0)
        r = self.brief("review", "comments")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("both.md", r.stdout)
        r = self.brief("review", "ux")
        self.assertEqual(r.returncode, 1)  # この job に ux のレビュアーはいない

    def test_brief_tells_where_to_log_decisions(self):
        self.to_reviewing()
        r = self.brief("calc")
        self.assertEqual(r.returncode, 0, r.stderr)
        decide = WORKSPACE / "factory" / "bin" / "decide"
        line = next(x for x in r.stdout.splitlines() if x.startswith("Decisions: "))
        self.assertIn("/tasks/calc/decisions.tsv", line)
        self.assertIn(str(decide), line)
        approve = self.brief("review", "approve").stdout
        self.assertIn("/approve/round-1/decisions.tsv", approve)
        self.assertNotIn("Decisions: ", self.brief("review", "code").stdout)

    def test_brief_refuses_before_worktree_and_on_broken_rule(self):
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        r = self.brief("calc")
        self.assertEqual(r.returncode, 1)
        self.assertIn("worktree がまだ無い", r.stderr)
        self.assertEqual(self.job("task", JOB_ID, "calc", "build").returncode, 0)
        self.put(self.common / "broken.md", "---\napplies_to: role be\n---\n# 壊れた\n")  # build のあとに壊れた
        r = self.brief("calc")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ルールを並べられない", r.stderr)

    def test_malformed_front_matter_is_refused_not_widened(self):
        """書式の誤りで、範囲が黙って広がったり消えたりしない。"""
        bad = {
            "no-brackets.md": "---\napplies_to: {role: be, stage: [build]}\n---\n# x\n",
            "typo-stage.md": "---\napplies_to: {stage: [biuld]}\n---\n# x\n",
            "no-close.md": "---\napplies_to: {role: [be]}\n# x\n",
            "blank-first.md": "\n---\napplies_to: {role: [be]}\n---\n# x\n",
            "disabled-yes.md": "---\ndisabled: yes\n---\n",
            "dup-role.md": "---\napplies_to: {role: [fe], role: [be]}\n---\n# x\n",
            "unknown-key.md": "---\nscope: all\n---\n# x\n",
        }
        self.write_plan()
        self.assertEqual(self.job("create", JOB_ID).returncode, 0)
        for name, text in bad.items():
            path = self.common / name
            self.put(path, text)
            r = self.job("task", JOB_ID, "calc", "build")
            self.assertEqual(r.returncode, 1, name)
            self.assertIn("ルールを並べられない", r.stderr, name)
            path.unlink()
        self.assertEqual(self.state()["tasks"]["calc"]["stage"], "queued")  # 拒否でタスクは動かない

    def test_good_edge_cases_parse(self):
        self.put(self.common / "no-newline.md", "---\ndisabled: false\n---")
        self.put(self.common / "comment.md", "---\napplies_to: {role: [be, fe], stage: [build]}  # 説明\n---\n# x\n")
        r = self.started()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("comment.md", r.stdout)

    def test_create_refuses_broken_rules(self):
        self.put(self.common / "broken.md", "---\napplies_to: {stage: [biuld]}\n---\n# x\n")
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ルールを並べられない", r.stderr)

    def test_child_pack_inherits_overrides_and_disables(self):
        self.put(self.pack / "rules" / "keep.md", rule(body="親"))
        self.put(self.pack / "rules" / "override.md", rule(body="親"))
        self.put(self.pack / "rules" / "drop.md", rule(body="親"))
        child = self.pack.parent / "child"
        self.put(child / "product.json", json.dumps({
            "name": "child", "extends": "sample-product",
            "ticket": {"pattern": "CHD-\\d+", "design_docs": "notes/child/design-docs"},
            "branch": {"pattern": "feature/{ticket}", "bases": ["origin/master"]},
            "repos": {"backend": {"path": "repos/backend", "remote": "example/sample-product-backend", "role": "be"}},
        }))
        self.put(child / "rules" / "override.md", rule(body="子"))
        self.put(child / "rules" / "drop.md", rule(disabled=True))
        code = textwrap.dedent(f"""\
            import sys
            sys.path.insert(0, {str(WORKSPACE / 'factory' / 'lib')!r})
            import product as P, rule_layers as R
            prod = P.by_name("child")
            for layer, path in R.resolve(prod, {{"backend": None}}, "build"):
                print(layer, path)
            """)
        r = sh("python3", "-c", code, env=self.env, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertIn(f"sample-product（継承） {self.pack}/rules/keep.md", lines)
        self.assertIn(f"child {child}/rules/override.md", lines)
        self.assertFalse(any("drop.md" in line for line in lines))
        self.assertIn(f"playbook:backend {self.pack}/playbooks/backend.md", lines)  # playbook も継承する


class ForbidTest(RulesCase):
    """ルールの forbid を gate・task gate が検査する（本物の comments.md・commit-subject.md で）。"""

    def setUp(self):
        super().setUp()
        self.put(self.common / "comments.md", (WORKSPACE / "rules" / "comments.md").read_text())
        self.put(self.pack / "rules" / "commit-subject.md",
                 (WORKSPACE / "products" / "sample-product" / "rules" / "commit-subject.md").read_text())

    def checks_md(self):
        return (self.work / "job" / "tasks" / "calc" / "round-1" / "checks.md").read_text()

    def gate_after(self, extra_files, msg="足す", raw=False):
        self.start()
        self.build_good()
        self.commit(extra_files, msg, raw=raw)
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        return self.gate()

    def test_ac_in_added_line_fails_with_file_and_line(self):
        r = self.gate_after({"apps/foo/calc.py": "def add(a, b):\n    # AC-3 の確認\n    return a + b\n"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("apps/foo/calc.py:2", self.checks_md())
        self.assertIn("## 禁止パターン", self.checks_md())

    def test_ac_followed_by_japanese_fails(self):
        r = self.gate_after({"apps/foo/calc.py": "x = 1  # AC-3の確認\n"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("apps/foo/calc.py:1", self.checks_md())

    def test_ticket_key_in_todo_comment_passes(self):
        r = self.gate_after({"apps/foo/calc.py": "# TODO TASK-1234 解除後に消す\nx = 1\n"})
        self.assertEqual(r.returncode, 0, r.stdout + self.checks_md())

    def test_ticket_key_in_comment_fails(self):
        r = self.gate_after({"apps/foo/calc.py": "x = 1\n# TASK-1234で追加\n"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("apps/foo/calc.py:2", self.checks_md())

    def test_ticket_key_outside_comment_passes(self):
        r = self.gate_after({"apps/foo/calc.py": "LOG = '[TASK-1234] backfill'\nADR = 'https://x/TASK-1143+ADR'  # ADR\n"})
        self.assertEqual(r.returncode, 0, r.stdout + self.checks_md())

    def test_commit_subject_without_ticket_fails(self):
        r = self.gate_after({"apps/foo/more.py": "y = 1\n"}, "fix: 直す", raw=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("fix: 直す", self.checks_md())

    def test_commit_subject_with_ticket_passes(self):
        r = self.gate_after({"apps/foo/more.py": "y = 1\n"}, "TASK-9002 fix: 直す", raw=True)
        self.assertEqual(r.returncode, 0, r.stdout + self.checks_md())

    def test_commit_subject_with_other_ticket_fails(self):
        r = self.gate_after({"apps/foo/more.py": "y = 1\n"}, "TASK-9012 fix: 直す", raw=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("TASK-9012 fix: 直す", self.checks_md())
        self.assertNotIn("rebase -i <", self.checks_md())

    def test_pushed_commit_subject_is_not_counted(self):
        self.start()
        self.build_good()
        self.commit({"apps/foo/more.py": "y = 1\n"}, "fix: push 済み", raw=True)
        wt = self.wt()
        branch = sh("git", "branch", "--show-current", cwd=wt).stdout.strip()
        sh("git", "update-ref", f"refs/remotes/origin/{branch}", "HEAD", cwd=wt)
        self.assertEqual(self.job("task", JOB_ID, "calc", "gate").returncode, 0)
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + self.checks_md())

    def test_task_gate_refuses_ids_in_pr_md(self):
        self.start()
        self.build_good()
        pr = self.work / "job" / "tasks" / "calc" / "pr.md"
        pr.write_text(pr.read_text().replace("## 概要\n", "## 概要\nAC-2 を満たす\n"))
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pr.md", r.stderr)
        self.assertIn("AC-2", r.stderr)

    def test_task_gate_refuses_ids_in_replies(self):
        self.start()
        self.build_good()
        build = self.work / "job" / "tasks" / "calc" / "build.md"
        build.write_text(build.read_text() + "\n## 指摘への対応\n\n- Q-4 の答えどおりに対応\n")
        r = self.job("task", JOB_ID, "calc", "gate")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("指摘への対応", r.stderr)
        self.assertIn("Q-4", r.stderr)

    def test_added_lines_ignores_removed_and_context_lines(self):
        import sys
        sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
        import rule_layers as R
        diff = ("--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n # AC-1 文脈\n-# AC-2 削った\n+# 足した\n"
                "@@ -9 +9 @@\n+# AC-3 足した\n--- a/y.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-# AC-4\n")
        self.assertEqual(R.added_lines(diff), [("x.py", 1, "# 足した"), ("x.py", 9, "# AC-3 足した")])
        self.assertEqual(R.added_lines("--- a/a b.py\t\n+++ b/a b.py\t\n@@ -0,0 +1 @@\n+x\n"), [("a b.py", 1, "x")])

    def test_broken_forbid_regex_is_refused_at_create(self):
        self.put(self.common / "bad.md", "---\nforbid:\n  - pattern: '(unclosed'\n    message: 直す\n---\n# 壊れた\n")
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("正規表現", r.stderr)

    def test_unknown_forbid_key_is_refused(self):
        self.put(self.common / "bad.md", "---\nforbid:\n  - pattern: 'x'\n    mesage: 直す\n---\n# 壊れた\n")
        self.write_plan()
        r = self.job("create", JOB_ID)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mesage", r.stderr)


class RealPackTest(unittest.TestCase):
    """ワークスペースの本物のルールとパックが読めるか（書式の誤りを PR で止める）。"""

    def test_all_rules_parse_and_playbooks_exist(self):
        import sys
        sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
        import product as P
        import rule_layers as R
        for path in list((WORKSPACE / "rules").glob("*.md")) + list(WORKSPACE.glob("products/*/rules/*.md")):
            if path.name != "README.md":
                R.front_matter(path)
        for prod in P.all_products():
            for repo in prod.repos:
                pb = R.playbook(prod, repo)
                self.assertTrue(pb is None or pb.is_file(), f"{prod.name}/{repo}: {pb}")
            for kind in ("code", "security", "ux", "comments", "approve"):
                R.review_viewpoints(prod, kind)

    def test_board_native_dialog_rule_blocks_calls_that_escaped_before(self):
        """sample-board: iframe で出ない alert・confirm・prompt を、素の呼び出しも修飾・添字の呼び出しも止める。"""
        import sys
        sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
        import product as P
        import rule_layers as R
        items = [i for i in R.forbids(P.by_name("sample-board"), "be") if i["rule"] == "no-native-dialog.md"]
        self.assertEqual(len(items), 1)

        def hits(text, path="src/index.html"):
            return R.violations_in_lines(items, [(path, 1, text)])

        blocked = [
            "if (!confirm('削除しますか?')) return;",
            "  if (!confirm ('x')) return;",
            "alert('保存した');",
            "const name = prompt('名前');",
            "if (!window.confirm('x')) return;",
            "self.alert('x');",
            "top.confirm('x');",
            "parent.prompt('x');",
            "globalThis.confirm('x');",
            "window['confirm']('x');",
            'window["alert"]("x");',
            "window[`prompt`]('x');",
            "window . confirm('x')",
        ]
        for text in blocked:
            self.assertEqual(len(hits(text)), 1, text)
        self.assertEqual(len(hits("confirm('x')", "src/code.js")), 1)
        self.assertEqual(len(hits("confirm('x')", "src/ui/dialog.js")), 1)
        allowed = [
            "dialog.showModal();",
            "if (!await dialog.confirm('x')) return;",
            "this.confirm('x');",
            "const confirmed = true;",
            "function onConfirm(e) {}",
            "el.alert('x');",
        ]
        for text in allowed:
            self.assertEqual(hits(text), [], text)
        self.assertEqual(hits("confirm('x')", "test/ui.test.js"), [])  # 画面のコードだけが対象

    def test_every_repo_has_checks_and_chain_dirs_cover_parents(self):
        """パックのリポごとに checks/<リポ>.sh があり、宣言した setup もある。継承するパックの改変チェックは継承元も見る。"""
        import sys
        sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
        import product as P
        for prod in P.all_products():
            for repo in prod.repos:
                self.assertTrue((prod.checks_dir / f"{repo}.sh").is_file(), f"{prod.name}: checks/{repo}.sh が無い")
                setup = prod.setup_script(repo)
                self.assertTrue(setup is None or setup.is_file(), f"{prod.name}: repos.{repo}.setup の {setup} が無い")
            if prod.data.get("extends"):
                self.assertIn(P.by_name(prod.data["extends"]).dir, prod.chain_dirs())

    def test_repo_rule_patterns_match_something(self):
        """パックの repo_rules の glob が、手元のリポで 1 件以上に合う（リポの構成が変わって黙って消えないように）。"""
        import sys
        sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
        import product as P
        for prod in P.all_products():
            for repo, conf in prod.repos.items():
                root = WORKSPACE / conf["path"]
                if not root.is_dir():
                    continue  # リポを置いていない環境（CI）
                for pattern in conf.get("repo_rules", []):
                    self.assertTrue(list(root.glob(pattern)), f"{prod.name}/{repo}: {pattern} がどれにも合わない")


if __name__ == "__main__":
    unittest.main()
