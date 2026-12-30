#!/usr/bin/env python3
"""マージ済みの PR のブランチへ、続きのコミットを push するのを止める hook（PreToolUse の Bash。#183）。

git push はマージ済みでも成功するので、コミットが本線に入らないまま「PR に入れた」と報告する失敗が 3 回起きた。
開いている PR が無く、マージ済みの PR があるブランチへの、マージ後のコミットの push を拒否する。
本線のブランチ（LONG_LIVED）と、開いている PR の向け先になっているブランチは通す。gh で PR を引けないときも通す。
"""

import json
import re
import subprocess
import sys

from bash_git import UNKNOWN, git, git_calls

LONG_LIVED = {"main", "master", "develop", "staging"}
VALUED = ("-o", "--push-option", "--receive-pack", "--exec", "--repo")
CURRENT = re.compile(r"[\"']?(?:\$\(\s*git\s+(?:branch\s+--show-current|rev-parse\s+--abbrev-ref\s+HEAD)\s*\)|`git\s+branch\s+--show-current`)[\"']?")
TEXT = re.compile(r"(?<=[\s=])(?:\"(?:[^\"\\]|\\.)*\"|'[^']*')(?=[\s;&|)]|$)", re.S)  # 引用符で囲んだ引数
LOOP = re.compile(r"\bfor\s+(\w+)\s+in\s+([^;\n$`*]+?)\s*(?:;|\n)\s*do\b(.*?)\bdone\b", re.S)
ADDS = re.compile(r"\bgit\b[^;&|\n]*\s(?:commit|cherry-pick|revert|merge|rebase|pull|am)\b")  # コミットを増やす操作


def unroll(m):
    """値が並んでいる for を、値ごとの繰り返しに書き下す。"""
    return "\n".join(re.sub(rf"\$(?:{m[1]}\b|\{{{m[1]}\}})", lambda _: value.strip("\"'"), m[3]) for value in m[2].split())


def pushed_refs(args, current):
    """git push の引数から (push 先, [(手元の ref, 向こうのブランチ)])。削除とタグだけの push は空。"""
    words = [w.strip("\"'") for w in args.split()]
    names = [w for i, w in enumerate(words) if not re.match(r"-|\d*>", w)
             and (i == 0 or (words[i - 1] not in VALUED and not re.fullmatch(r"\d*>>?", words[i - 1])))]
    remote = names[0] if names else "origin"
    if {"-d", "--delete", "-n", "--dry-run"} & set(words) or ("--tags" in words and not names[1:]):
        return remote, []
    out = []
    for spec in names[1:] or ["HEAD"]:
        src, _, dst = spec.lstrip("+").partition(":")
        dst = (dst or (current if src in ("HEAD", "@") else src)).removeprefix("refs/heads/")
        if src and dst and "$" not in dst and dst != UNKNOWN:
            out.append((current if src in ("HEAD", "@") and current != UNKNOWN else src, dst))
    return remote, out


def prs(repo, *args):
    """gh pr list の結果。引けなければ None。"""
    try:
        res = subprocess.run(["gh", "pr", "list", "-R", repo, *args, "--json", "number,state,mergedAt,headRefOid,baseRefName"],
                             capture_output=True, text=True, timeout=8)
        return json.loads(res.stdout) if res.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def merged_pr(where, repo, src, branch, adds):
    """push を止めるべきときの、マージ済みの PR。止めないなら None。adds は、push の前に同じコマンドでコミットが増えるか。"""
    if branch in LONG_LIVED:
        return None
    found = prs(repo, "--head", branch, "--state", "all") or []
    merged = [p for p in found if p["state"] == "MERGED"]
    if not merged or any(p["state"] == "OPEN" for p in found):
        return None
    last = max(merged, key=lambda p: p["mergedAt"])
    ancestor = ["git", "-C", where, "merge-base", "--is-ancestor", src, last["headRefOid"]]
    if not adds and subprocess.run(ancestor, capture_output=True).returncode == 0:
        return None  # マージされた分より新しいコミットが無い
    return last if prs(repo, "--base", branch, "--state", "open") == [] else None


def main():
    data = json.load(sys.stdin)
    cmd = (data.get("tool_input") or {}).get("command", "")
    if data.get("tool_name") != "Bash" or "push" not in cmd:
        return 0
    cmd = TEXT.sub(lambda m: '""' if "\n" in m[0] else m[0], CURRENT.sub("HEAD", cmd))  # 改行のある引数は、本文とみなす
    cmd = LOOP.sub(unroll, cmd)
    adds = bool(ADDS.search(cmd[:cmd.rfind("push")]))
    for where, _, branch, args in git_calls(cmd, data.get("cwd") or ".", "push"):
        if where is None:
            continue
        remote, refs = pushed_refs(args, branch or git(where, "branch", "--show-current"))
        m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", git(where, "remote", "get-url", remote) or remote)
        if not m:
            continue
        for src, dst in refs:
            pr = merged_pr(where, m[1], src, dst, adds)
            if pr:
                print(json.dumps({"hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        f"{m[1]} の {dst} は、PR #{pr['number']} でマージ済み。ここへ push しても、コミットは {pr['baseRefName']} に入らない（#183）。"
                        f"新しいブランチで続きの PR を出す: git fetch origin && git switch -c <新しいブランチ> origin/{pr['baseRefName']} で切り、"
                        "マージ後に足したコミットだけを cherry-pick して push し、gh pr create する。"
                        "PR の説明の更新や、依頼した人への「PR に入れた」の報告も、新しい PR で行う"
                    ),
                }}, ensure_ascii=False))
                return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
