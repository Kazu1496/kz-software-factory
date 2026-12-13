#!/usr/bin/env python3
"""Generic regression contract; fixtures are fictional."""

import json
import re
import sys

COMMIT = re.compile(r"\bgit(\s+-C\s+\S+)?\s+commit(?![-\w])")  # commit-tree（配管のコマンド）は対象外
# commit のあとにつないではいけない操作（commit が止まっても走ってしまうもの）
AFTER = re.compile(r"(&&|\|\||;|\n)\s*(git(\s+-C\s+\S+)?\s+(push|checkout|switch|wt|merge|rebase|pull|cherry-pick|tag)\b|gh\s+pr\b)")


def strip_message(cmd):
    """コミットメッセージ（heredoc と引用符の中）を消して、つないだ操作だけを見る"""
    cmd = re.sub(r"<<-?\s*'?(\w+)'?.*?\n\1\b", "", cmd, flags=re.S)
    cmd = re.sub(r'"(?:\\.|[^"\\])*"', '""', cmd, flags=re.S)
    cmd = re.sub(r"'[^']*'", "''", cmd, flags=re.S)
    return cmd


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") != "Bash":
        return 0
    cmd = (data.get("tool_input") or {}).get("command", "")
    if not COMMIT.search(cmd):
        return 0
    event = data.get("hook_event_name")

    if event == "PreToolUse":
        rest = strip_message(cmd)
        m = COMMIT.search(rest)
        if m and AFTER.search(rest[m.end():]):
            print(json.dumps({
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        "git commit のあとに push・ブランチの操作・gh pr をつながない（commit が pre-commit で止まっても後ろが走るため。"
                        "incidents.md 2026-11-12・11-17）。commit だけを実行し、git log -1 で成立を確かめてから次のコマンドを打つ"
                    ),
                }
            }, ensure_ascii=False))
        return 0

    if event == "PostToolUseFailure":
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PostToolUseFailure",
                "additionalContext": (
                    "🔴 git commit を含むコマンドが失敗した。コミットは成立していない可能性が高い（pre-commit・型チェック・gitleaks 等）。"
                    "push・ブランチの作成・PR の作成・次の段へのマージに進まず、エラーを読んで直し、再度 commit して "
                    "git log -1 と git status で成立を確かめてから次へ進む。pre-commit が直したファイル（baseline 等）があれば add し直す"
                ),
            }
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
