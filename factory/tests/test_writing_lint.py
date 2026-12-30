"""文章の検査（scripts/harness/writing-lint.py）のテスト。

ガイドを読ませるだけでは決まり文句や表記の揺れが PR・Jira に出ていくので、hook で書き込む前か直後に突き返す。
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
SCRIPT = WORKSPACE / "scripts" / "harness" / "writing-lint.py"
_spec = importlib.util.spec_from_file_location("writing_lint", SCRIPT)
WL = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(WL)


def ids(text):
    return [v.split("[", 1)[1].split("]", 1)[0] for v in WL.lint(text)]


class LintTest(unittest.TestCase):
    def test_clean_text_passes(self):
        self.assertEqual(WL.lint("## 概要\n\n`job create` が plan を検査する。\n\n- 1 つ目の手順を流す\n"), [])

    def test_guide_habits_are_caught(self):
        self.assertIn("癖4 冗長な述語", ids("設定を変えることができます。"))
        self.assertIn("癖3 決まり文句", ids("シームレスに動く。"))
        self.assertIn("癖22 副詞", ids("非常に速い。"))
        self.assertIn("否定 二重否定", ids("使えないわけではない。"))
        self.assertIn("時点 時点を指す語", ids("現在は止めている。"))

    def test_notation(self):
        self.assertIn("表記 和文と英数字の間の空白", ids("PRの本文を書く。"))
        self.assertIn("表記 全角の英数字", ids("１つ書く。"))
        self.assertIn("表記 半角の括弧", ids("値を足す (任意)。"))
        self.assertIn("表記 日付の形", ids("2026/12/15 に決めた。"))
        self.assertIn("表記 ひらがなで書く語", ids("書く事ができる。"))

    def test_own_voice_keeps_the_habits_but_not_the_cliches(self):
        own = "現状だとSAMPLE側の画面では確認することができないです！"
        self.assertTrue(WL.lint(own))
        self.assertEqual(WL.lint(own, voice=True), [])
        self.assertTrue(WL.lint("シームレスに動きます。", voice=True))

    def test_confluence_db_envelope_header_is_skipped(self):
        envelope = (
            "<data>\n"
            "operation_type,entry_index,リリース日,対象者(必須),記入日\n"
            "add_entry,1,2026-12-15,CS,値を足す (任意)。\n"
        )
        self.assertEqual(ids(envelope), ["表記 半角の括弧"])

    def test_compound_words_with_to_are_not_lists(self):
        for word in ("冪等", "同等", "均等", "特等", "等間隔", "等倍"):
            self.assertNotIn("構造 列挙を「など」で終える", ids(f"書き込みは{word}にする。"), word)
        self.assertIn("構造 列挙を「など」で終える", ids("申込・契約等を見る。"))
        self.assertIn("構造 列挙を「など」で終える", ids("申込・契約等間の整合を見る。"))

    def test_quotes_code_and_urls_are_not_checked(self):
        self.assertEqual(WL.lint("「シームレスに動く」は消す。\n\n```bash\necho 非常に\n```\n"), [])
        self.assertEqual(WL.lint("見本は https://example.com/a(b) にある。\n"), [])
        self.assertEqual(WL.lint("> 非常に重要です\n"), [])

    def test_inline_code_still_needs_spacing(self):
        self.assertIn("表記 和文と英数字の間の空白", ids("`job create`を流す。"))

    def test_ignore_needs_a_reason_and_is_capped(self):
        self.assertEqual(WL.lint("非常に速い。 <!-- writing-lint: ignore 画面の文言 -->\n"), [])
        self.assertIn("癖22 副詞", ids("非常に速い。 <!-- writing-lint: ignore -->\n"))
        many = "".join(f"非常に速い{i}。 <!-- writing-lint: ignore 引用 -->\n" for i in range(4))
        self.assertIn("検査 ignore の多用", ids(many))

    def test_marker_mentioned_in_code_does_not_skip(self):
        self.assertIn("癖22 副詞", ids("`<!-- writing-lint: ignore 理由 -->` を書く。非常に速い。\n"))

    def test_off_only_for_workspace_markdown(self):
        text = "<!-- writing-lint: off -->\n非常に速い。\n"
        self.assertEqual(WL.lint(text, allow_off=True), [])
        self.assertNotEqual(WL.lint(text), [])
        self.assertNotEqual(WL.lint("本文で writing-lint: off に触れる。非常に速い。\n", allow_off=True), [])

    def test_known_lines_are_not_reported(self):
        self.assertEqual(WL.lint_new("非常に速い。\n\n足した行。\n", {WL.norm("非常に速い。")}), [])
        self.assertNotEqual(WL.lint_new("非常に速い。\n", set()), [])

    def test_signature_lines_are_skipped(self):
        self.assertEqual(WL.lint("🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"
                                 "Co-Authored-By: Claude <noreply@anthropic.com>\n"), [])

    def test_arrow_is_allowed_in_tables_only(self):
        self.assertIn("癖25 矢印での述語の代用", ids("A → B にする。"))
        self.assertNotIn("癖25 矢印での述語の代用", ids("| 前 | 後 |\n|---|---|\n| A → B | C |\n"))

    def test_markdown_structure(self):
        self.assertIn("例 言語の無いコードブロック", ids("```\nls\n```\n"))
        self.assertIn("例 コードのプロンプト", ids("```bash\n$ ls\n```\n"))
        self.assertIn("構造 見出しの階層の飛び", ids("# 題\n\n### 節\n"))
        self.assertIn("構造 行き先の分からないリンク", ids("[こちら](https://example.com) を読む。\n"))

    def test_sentence_length_and_commas(self):
        self.assertIn("癖20 長い文", ids("あ" * 101 + "。"))
        self.assertIn("読み違い 読点の多い文", ids("あ、い、う、え、お。"))

    def test_mixed_style(self):
        self.assertIn("癖26 文体の混在", ids("値を足します。\n\n値を消す。\n"))
        self.assertNotIn("癖26 文体の混在", ids("値を足します。\n\n値を消します。\n"))

    def test_meaningful_marks_are_allowed(self):
        self.assertEqual(WL.lint("🔴 直接起動しない。\n"), [])
        self.assertIn("癖12 飾りの絵文字", ids("🎉 出した。\n"))


class HookTest(unittest.TestCase):
    def run_hook(self, payload, env=None):
        p = subprocess.run([sys.executable, str(SCRIPT), "--hook"], input=json.dumps(payload),
                           capture_output=True, text=True, env={**os.environ, **(env or {})})
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip() else None

    def bash(self, command, cwd="."):
        return self.run_hook({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                              "tool_input": {"command": command}, "cwd": cwd})

    def assertDenied(self, out):
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_own_voice_only_for_slack_replies(self):
        def denied(tool, env=None, head=""):
            payload = {"hook_event_name": "PreToolUse", "tool_name": f"mcp__x__{tool}", "tool_input": {"message": f"{head}SAMPLE側の設定です！"}}
            return "deny" in str(self.run_hook(payload, env))

        self.assertFalse(denied("slack_send_message_draft"))
        self.assertTrue(denied("slack_send_message"))
        self.assertFalse(denied("slack_send_message", head="文案: `a` `#dev`\n\n"))
        self.assertFalse(denied("slack_send_message", {"SLACK_MENTION_SELF": "U1"}))
        self.assertTrue(denied("addOrEditJiraIssueComment", {"SLACK_MENTION_SELF": "U1"}))

    def test_pr_body_heredoc_is_denied(self):
        out = self.bash("gh pr create --title t --body \"$(cat <<'EOF'\n## 概要\n\n非常に速くなった。\nEOF\n)\"")
        self.assertDenied(out)
        self.assertIn("癖22", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_clean_pr_body_passes(self):
        self.assertIsNone(self.bash("gh pr create --title \"検査を足す\" --body \"$(cat <<'EOF'\n## 概要\n\n検査を足す。\n\n"
                                    "🤖 Generated with [Claude Code](https://claude.com/claude-code)\nEOF\n)\""))

    def test_commit_message_is_checked(self):
        self.assertDenied(self.bash("git commit -m \"設定を変更することができるようにする\""))
        self.assertDenied(self.bash("git add a && git commit -q -F - <<'EOF'\n非常に速い\nEOF"))

    def test_body_file_is_read(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "body.md").write_text("シームレスに動く。\n")
            self.assertDenied(self.bash("gh pr comment 1 --body-file body.md", cwd=d))

    def test_heredoc_before_the_target_is_not_the_message(self):
        self.assertIsNone(self.bash("python3 - <<'EOF'\n# 非常に\nEOF\ngit add a && git commit -m \"検査を足す\""))

    def test_other_commands_are_ignored(self):
        self.assertIsNone(self.bash("echo 非常に重要です"))
        self.assertIsNone(self.bash("git commit --amend --no-edit"))

    def test_jira_comment_is_denied(self):
        out = self.run_hook({"hook_event_name": "PreToolUse",
                             "tool_name": "mcp__x__addOrEditJiraIssueComment",
                             "tool_input": {"cloudId": "abc", "issueIdOrKey": "TASK-1", "commentBody": "お気軽にどうぞ。"}})
        self.assertDenied(out)

    def confluence_update(self, transcript, body):
        return self.run_hook({"hook_event_name": "PreToolUse", "tool_name": "mcp__x__updateConfluenceContent",
                              "transcript_path": transcript, "tool_input": {"contentId": "1", "body": body}})

    def write_transcript(self, d, read_text):
        path = Path(d, "t.jsonl")
        path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in [
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "r1", "name": "mcp__x__getConfluenceContent", "input": {"contentId": "1"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "r1", "content": read_text}]}},
        ]) + "\n")
        return str(path)

    def test_update_checks_only_lines_not_in_the_read_version(self):
        with tempfile.TemporaryDirectory() as d:
            t = self.write_transcript(d, "<p>非常に古い文。</p>\n")
            self.assertIsNone(self.confluence_update(t, "<p>非常に古い文。</p>\n<p>足した文。</p>"))
            self.assertDenied(self.confluence_update(t, "<p>非常に古い文。</p>\n<p>非常に新しい文。</p>"))

    def test_update_without_a_read_is_left_to_fresh_read_gate(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "t.jsonl").write_text("")
            self.assertIsNone(self.confluence_update(str(Path(d, "t.jsonl")), "非常に速い。"))

    def test_id_keys_are_exact(self):
        self.assertEqual(WL.strings_in({"comments": "非常に", "thread_ts": "あ", "cloudId": "い"}), ["非常に"])

    def test_unrelated_mcp_is_ignored(self):
        self.assertIsNone(self.run_hook({"hook_event_name": "PreToolUse", "tool_name": "mcp__x__getJiraIssue",
                                         "tool_input": {"issueIdOrKey": "非常に"}}))

    def edit(self, old, new):
        path = WORKSPACE / "notes" / "harness" / "x.md"
        return self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "Edit",
                              "tool_input": {"file_path": str(path), "old_string": old, "new_string": new}},
                             env={"CLAUDE_PROJECT_DIR": str(WORKSPACE)})

    def test_written_markdown_is_sent_back(self):
        self.assertEqual(self.edit("a", "非常に速い。")["decision"], "block")

    def test_context_lines_of_an_edit_are_not_checked(self):
        self.assertIsNone(self.edit("非常に古い文。", "非常に古い文。\n\n足した文。"))

    def test_excluded_markdown_is_not_checked(self):
        for rel in ("notes/sample-product/design-docs/x/plan.md", "notes/harness/_archive/x.md", "prototype/x/README.md",
                    "rules/references/writing-guide.md", ".claude/skills/x/SKILL.md"):
            self.assertTrue(WL.MD_EXCLUDE.search(rel), rel)
        self.assertFalse(WL.MD_EXCLUDE.search("notes/harness/x.md"))
        out = self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "Write",
                             "tool_input": {"file_path": str(WORKSPACE / "rules/references/writing-guide.md"),
                                            "content": "非常に速い。"}},
                            env={"CLAUDE_PROJECT_DIR": str(WORKSPACE)})
        self.assertIsNone(out)


if __name__ == "__main__":
    unittest.main()
