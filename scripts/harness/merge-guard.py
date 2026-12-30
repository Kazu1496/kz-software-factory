#!/usr/bin/env python3
"""古い起点のままの PR のマージを止める hook（PreToolUse の Bash。#322）。

パックの repos.<リポ>.merge_needs_latest が true のリポで、直前に merge-ready.py をつないでいない gh pr merge を拒否する。
PR の状態は、ループや待ちのあとで変わるのでここでは見ない（マージの瞬間に merge-ready.py が見る）。
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from bash_git import CD, START, expand

ROOT = Path(__file__).resolve().parents[2]
READY = ROOT / "scripts/harness/merge-ready.py"
REPO = r"(?:\s+(?:-R|--repo)[\s=]*[^\s;&|)]+)?"
MERGE = re.compile(rf"{START}(gh({REPO})\s+pr({REPO})\s+merge\b([^;&|\n)]*))")
CHECKED = re.compile(r"merge-ready\.py[\"']?\s+([^;&|\n]*)&&\s*$")
VALUED = ("-R", "--repo", "-t", "--subject", "-b", "--body", "-F", "--body-file", "-A", "--author-email", "--match-head-commit")


def guarded():
    """マージの前に最新の向き先の取り込みが要るリポ（owner/repo）。"""
    return {conf["remote"].lower() for path in (ROOT / "products").glob("*/product.json")
            for conf in json.loads(path.read_text()).get("repos", {}).values() if conf.get("merge_needs_latest")}


def pr_and_repo(args):
    """gh pr merge・merge-ready.py の引数から、PR の指定と -R のリポ（無ければ None）。"""
    words = [w.strip("\"'") for w in args.split()]
    pr = next((w for i, w in enumerate(words) if not w.startswith("-") and (i == 0 or words[i - 1] not in VALUED)), None)
    m = re.search(r"(?:-R|--repo)[\s=]*[\"']?([^\s\"']+)", args)
    url = re.search(r"github\.com/([^/\s]+/[^/\s]+)/pull/", args)
    return pr, m.group(1).lower() if m else url.group(1).lower() if url else None


def origin(directory):
    """フォルダの origin（owner/repo）。分からなければ None。"""
    res = subprocess.run(["git", "-C", directory, "remote", "get-url", "origin"], capture_output=True, text=True)
    m = re.search(r"([^/:]+/[^/]+?)(?:\.git)?/?$", res.stdout.strip())
    return m.group(1).lower() if m else None


def refused(cmd, cwd):
    """拒否するマージがあれば True。"""
    repos = guarded()
    cmd = re.sub(r"<<-?\s*[\"']?(\w+)[\"']?.*?\n\s*\1\b", "", cmd, flags=re.S)
    cmd = expand(re.sub(r"\\\n|\d?>&\d", " ", cmd))  # 行の継続と 2>&1 は、つなぎ方の判定に関わらない
    if any(re.search(rf"gh\s+api\b(?=[^;|\n]*\bPUT\b)[^;|\n]*repos/{re.escape(r)}/pulls/[^/\s]+/merge\b", cmd, re.I) for r in repos):
        return True
    for m in MERGE.finditer(cmd):
        before = cmd[:m.start(1)]
        args = " ".join(m.group(2, 3, 4))
        if re.search(r"--(help|disable-auto)\b", args):
            continue
        pr, named = pr_and_repo(args)
        env_repo = re.findall(r"\bGH_REPO=[\"']?([^\s\"';&|)]+)", before)
        repo = named or (env_repo[-1].lower() if env_repo else None)
        if repo is None:
            outer = before
            while (inner := re.sub(r"\([^()]*\)", "", outer)) != outer:  # 閉じた括弧の中の cd は、外に効かない
                outer = inner
            cds = CD.findall(outer)
            where = os.path.join(cwd, os.path.expandvars(os.path.expanduser(cds[-1].strip("\"'")))) if cds else cwd
            repo = origin(where)
        if repo is None or "$" in repo:  # 決まらないときは、対象のリポの名前がコマンドにあれば対象とみなす
            repo = next((r for r in repos if r.split("/")[1] in cmd.lower()), None)
        if repo not in repos:
            continue
        ready = CHECKED.search(before)
        ready_pr, ready_repo = pr_and_repo(ready.group(1)) if ready else (None, None)
        if not ready or ready_pr != pr or (ready_repo or named or repo) != repo or (named and not ready_repo):
            return True
    return False


def main():
    data = json.load(sys.stdin)
    cmd = (data.get("tool_input") or {}).get("command", "")
    if data.get("tool_name") != "Bash" or "merge" not in cmd or not refused(cmd, data.get("cwd") or "."):
        return 0
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": (
            "このリポは、最新の向き先を取り込んで CI が通った PR だけをマージする（並行の PR と中身が食い違い、マージのあとに本線が落ちた。#322）。"
            f"マージの直前に確かめるコマンドをつなぐ: {READY} <番号> -R <owner/repo> && gh pr merge <番号> -R <owner/repo> …"
            "（続けてマージするときも 1 件ごとに付ける。遅れていれば、取り込みのコマンドが出る）"
        ),
    }}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
