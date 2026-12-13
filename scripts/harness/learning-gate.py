#!/usr/bin/env python3
"""Stop hook: 作業の区切り（コミット・PR・worktree の片付け）のあとに、学びを記録しないまま止まらせない。

会話の記録（transcript）を読み、区切りの操作のあとに知識の置き場所（notes の domain / architecture /
investigations / glossary、notes/harness、メモリ）への書き込みが無ければ、止まるのを 1 回だけ止めて
記録を促す。記録すべきことが無ければ、その旨を言って止まればよい（同じ区切りで 2 回は止めない）。

入力: Stop hook の JSON（stdin）。session_id・transcript_path・stop_hook_active を使う
出力: 止めるときだけ {"decision": "block", "reason": ...}（stdout）。それ以外は何も出さず終了コード 0
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

# 作業の区切りとみなす操作
TRIGGER = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?commit\b|\bgh\s+pr\s+(?:create|merge)\b|\bgit\s+wt\s+-D\b")
# 知識の置き場所（notes。worktree の中への書き込みだけを「記録した」とみなす）
NOTES = re.compile(
    r"notes/(?:sample-product|sample-secondary)/(?:domain|architecture|investigations)/"
    r"|notes/(?:sample-product|sample-secondary)/glossary(?:-backlog)?\.md"
    r"|notes/harness/"
)
# メモリ（どこから書いても「記録した」とみなす）
MEMORY = re.compile(r"/\.claude/projects/[^/]+/memory/")
# worktree の中のパス。メインのチェックアウトへの notes の書き込みは、どのブランチにも入らず残る
WORKTREE = re.compile(r"(?:^|[\s/\"'])(?:\.wt|\.claude/worktrees)/")
# factory の課題を GitHub Issues に書く操作（失敗の記録。旧 incidents.md）
ISSUE_WRITE = re.compile(r"scripts/harness/factory-issue\.py\s+upsert")
# Bash でファイルに書く操作（sed -i・ファイルへのリダイレクト・tee・標準入力から読む python のスクリプト）
BASH_WRITE = re.compile(r"sed\s+-i|\btee\b|python3?\s+-\s|(?<![0-9&])>>?\s*(?!/dev/null)[\w./~\"']")

REASON = """作業の区切り（コミット・PR・worktree の片付け）がありましたが、このセッションの学びがまだ記録されていません。止まる前に、次の置き場所に記録してください。

- コードで裏を取った業務ルール・既存機能の仕様と背景 → notes/<sample-product|sample-secondary>/domain/ か architecture/（状態マーカーと最終確認日を付ける）
- 推測・要確認を含むもの、調査の経緯・ハマりどころ → notes/<sample-product|sample-secondary>/investigations/
- 用語 → notes/<sample-product|sample-secondary>/glossary.md（確度マーカー付き）か glossary-backlog.md
- エージェントの逸脱・手戻り・ユーザーの訂正（ハーネスの改善につながるもの） → GitHub Issues（`scripts/harness/factory-issue.py upsert`。手順は .claude/skills/factory-improve/SKILL.md。同じ種類の 2 回目ならセンサーで塞ぐ案を書く）
- ユーザーの好み・働き方への指示 → メモリ（~/.claude/projects/<このワークスペース>/memory/）
- チームで共有すべきもの → 1g-dotagent への昇格候補として報告に挙げるだけ（ここでは書かない）

notes は `git wt` で切った worktree（.wt/ 配下）で書き、同じテーマのオープン中の PR のブランチにコミットする（無ければ docs/ のブランチを切る）。メインのチェックアウトの notes への書き込みは記録とみなさない（どのブランチにも入らず残る）。書いてしまった場合は、worktree に移してから消す。

書かないもの: 作業中のドキュメント（notes/*/design-docs/ はコミットされない）、plan や台帳の写し、コードや git の履歴を見れば分かること。既にある記録と重なるなら、新しく作らず更新する。

記録したら、何をどこに書いたかをユーザーに短く伝えてください。このセッションで記録すべき学びが無い場合は、その理由を一言添えて止まってください（この確認は同じ区切りで 1 回だけ出ます）。"""


def is_learning(text):
    return bool(MEMORY.search(text) or (NOTES.search(text) and WORKTREE.search(text)))


def events(transcript):
    """(行番号, 種類) を返す。種類は trigger / learn / edit（知識以外への Write・Edit）"""
    out = []
    with open(transcript, encoding="utf-8") as f:
        for i, line in enumerate(f):
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("type") != "assistant" or d.get("isSidechain"):
                continue
            for c in d.get("message", {}).get("content", []) or []:
                if not isinstance(c, dict) or c.get("type") != "tool_use":
                    continue
                name, inp = c.get("name"), c.get("input") or {}
                if name == "Bash":
                    cmd = inp.get("command", "")
                    if ISSUE_WRITE.search(cmd):
                        out.append((i, "learn"))
                    elif BASH_WRITE.search(cmd):
                        out.append((i, "learn" if is_learning(cmd) else "edit"))
                    if TRIGGER.search(cmd):
                        out.append((i, "trigger"))
                elif name in ("Write", "Edit", "NotebookEdit"):
                    path = inp.get("file_path", "") or inp.get("notebook_path", "")
                    out.append((i, "learn" if is_learning(path) else "edit"))
    return out


def main():
    data = json.load(sys.stdin)
    # 自分が止めたあとの再停止は通す（無限に止めない）
    if data.get("stop_hook_active"):
        return
    transcript = data.get("transcript_path")
    if not transcript or not os.path.exists(transcript):
        return
    state = Path(tempfile.gettempdir()) / "claude-learning-gate" / f"{data.get('session_id', 'unknown')}.json"
    handled = json.loads(state.read_text())["handled"] if state.exists() else -1

    evs = events(transcript)
    # 学びだけを書いてコミットした区切りは数えない（記録のコミットで再び止めないため）
    pending = []
    since = []
    for idx, kind in evs:
        if kind == "trigger":
            learning_only = bool(since) and all(k == "learn" for k in since)
            if idx > handled and not learning_only:
                pending.append(idx)
            since = []
        else:
            since.append(kind)
    if not pending:
        return
    if any(kind == "learn" and idx > pending[-1] for idx, kind in evs):
        return

    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"handled": evs[-1][0]}))
    print(json.dumps({"decision": "block", "reason": REASON}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # hook の不具合で作業を止めない
        print(f"learning-gate: {e}", file=sys.stderr)
