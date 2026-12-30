#!/usr/bin/env python3
"""job を通さずにアプリのリポへ直接コミットする前に、人に確認を出す hook（#376）。

設計セッションが人の「直して」を受けて自分で直し、設計ゲート・レビュー・受け入れを通らない変更が PR になった。
正規の直接コミット（依存の追加・急ぎの修正）もあるので、拒否ではなく確認（ask）にする。

PreToolUse（Bash）: パックの repos のリポで git commit・cherry-pick・revert を打つときに確認を出す。確認なしで通すもの:
  factory-builder・進行中の job のブランチ（human-review と done のあとは出す）・proto/ のブランチ・パックの e2e.repo・取り込みのマージの確定
PostToolUse（Bash）: 確認を通ってコミットできたブランチを覚え、同じセッションでは出し直さない
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from bash_git import UNKNOWN, git, git_calls


def common_dir(directory):
    """リポの .git（worktree でも同じ値）。リポでなければ空。"""
    out = git(directory, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.realpath(out) if out else ""


def workspace():
    """repos/ と job の記録がある、ワークスペースの元のチェックアウト。"""
    here = Path(__file__).resolve().parents[2]
    return Path(os.environ.get("FACTORY_ROOT") or Path(common_dir(here) or here / ".git").parent)


def app_repos(root):
    """アプリのリポの .git → {remote, keys: {(パック, リポの名前)}}。E2E のリポは除く。"""
    apps, e2e = {}, set()
    for path in sorted((root / "products").glob("*/product.json")):
        pack = json.loads(path.read_text())
        if (pack.get("e2e") or {}).get("repo"):
            e2e.add(common_dir(root / pack["e2e"]["repo"]))
        for name, conf in pack.get("repos", {}).items():
            common = common_dir(root / conf["path"])
            if common:
                app = apps.setdefault(common, {"remote": conf["remote"], "keys": set()})
                app["keys"].add((path.parent.name, name))
    return {c: a for c, a in apps.items() if c not in e2e}


def in_running_job(root, keys, branch):
    """branch が、実装・レビュー中の job のブランチか。"""
    for path in root.glob("notes/*/design-docs/*/works/*/job/job.json"):
        try:
            job = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if job.get("stage") in ("done", "abandoned", "human-review"):
            continue
        names = {repo for product, repo in keys if product == job.get("product")}
        integration = job.get("integration") or {}
        if any(t.get("branch") == branch and t.get("repo") in names for t in job.get("tasks", {}).values()):
            return True
        if integration.get("branch") == branch and names & set(integration.get("worktrees") or {}):
            return True
    return False


def to_confirm(data):
    """確認を出す [(リポ, ブランチ)]。"""
    cmd = data["tool_input"].get("command", "")
    found = git_calls(cmd, data.get("cwd") or ".", "commit|cherry-pick|revert")
    if not found or data.get("agent_type") == "factory-builder":
        return []
    root = workspace()
    apps, out = app_repos(root), []
    for where, op, branch, _ in found:
        if where is None:  # 同じコマンドで切った worktree など。アプリのリポの名前があれば出す
            named = [a["remote"] for a in apps.values() if re.search(rf"[/\s\"']{re.escape(a['remote'].split('/')[1])}(?![\w-])", cmd)]
            out += [(remote, UNKNOWN) for remote in named[:1]]
            continue
        app = apps.get(common_dir(where))
        branch = branch or git(where, "branch", "--show-current")
        if not app or branch.startswith("proto/"):
            continue
        if op == "commit" and git(where, "rev-parse", "-q", "--verify", "MERGE_HEAD"):
            continue
        if not in_running_job(root, app["keys"], branch):
            out.append((app["remote"], branch or "ブランチの無い状態"))
    return sorted(set(out))


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") != "Bash":
        return 0
    path = Path(tempfile.gettempdir()) / "claude-app-commit" / f"{data.get('session_id', 'unknown')}.json"
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):  # 無い・壊れているときは、確認を出す側に倒す
        state = {"asked": {}, "ok": []}
    call = data.get("tool_use_id", "")

    if data.get("hook_event_name") == "PostToolUse":
        if call not in state["asked"]:
            return 0
        state["ok"] += [t for t in state["asked"].pop(call) if t[1] != UNKNOWN]
    else:
        targets = [t for t in map(list, to_confirm(data)) if t not in state["ok"]]
        if not targets:
            return 0
        state["asked"][call] = targets
        where = "、".join(f"{repo}（{branch}）" for repo, branch in targets)
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": (
                f"factory の job を通さずに、{where}へ直接コミットしようとしています。設計ゲート・レビュー・受け入れを通りません。"
                "許可すると、このセッションでは同じブランチの確認は出ません。"
                "factory で直すなら拒否してください（/factory-design <チケット> --kind bugfix で job を作り、別のセッションの /factory run で直す）。"
            ),
        }}, ensure_ascii=False))
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(f".{os.getpid()}")  # 並行して打たれた Bash の hook に、書きかけを読ませない
    part.write_text(json.dumps(state, ensure_ascii=False))
    part.replace(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
