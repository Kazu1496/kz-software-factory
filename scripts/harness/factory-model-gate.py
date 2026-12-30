#!/usr/bin/env python3
"""Claude の start_session で専用オーケストレーターを迂回する起動を止める。"""
import json
import re
import sys

RUN = re.compile(r"/factory run\s+`?[A-Z][A-Z0-9]*-\d+/[\w-]+")
DESIGN = re.compile(r"\s*`?/factory-design\b")


def is_orchestrator(prompt):
    """設計セッション（/factory-design で始まる依頼）は、文中で /factory run に触れていても対象にしない"""
    return bool(RUN.search(prompt)) and not DESIGN.match(prompt)


def main():
    inp = json.load(sys.stdin).get("tool_input") or {}
    if not is_orchestrator(inp.get("prompt") or ""):
        return
    given = inp.get("model") or "指定なし（起動元のモデルを引き継ぐ）"
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"factory のオーケストレーターは GPT-6 Sol で起動します（いまの model: {given}）。"
                "`python3 -m factory.orchestrate <job>` を実行してください。"
                "job を回す依頼でなければ（factory の調査・修正など）、モデルは変えずに、"
                "prompt の `/factory run <job>` を job の id だけに書き換えて呼び直してください。"
            ),
        }
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
