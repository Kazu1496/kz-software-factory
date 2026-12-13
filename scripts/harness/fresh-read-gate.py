#!/usr/bin/env python3
"""PreToolUse hook: Confluence のページと Jira の課題は、最新版を読んでから編集させる。

会話の記録（transcript）を見て、編集の直前に同じページ・課題を読み直していなければ編集を止める。
「直前」とは、同じ対象への前回の編集より後で、かつ READ_TTL 以内であること。
自分の前回の編集の結果を使い回すのも止める（その間に人が直していることがあるため）。

- Confluence: updateConfluenceContent の前に、同じ ID を getConfluenceContent（detail=full）で読む
- Jira: editJiraIssue の前に、同じキーを getJiraIssue で読む

入力: PreToolUse hook の JSON（stdin）。tool_name・tool_input・transcript_path・tool_use_id を使う
出力: 止めるときだけ permissionDecision=deny の JSON（stdout）。それ以外は何も出さず終了コード 0
"""
import json
import re
import sys
from datetime import datetime, timedelta

READ_TTL = timedelta(minutes=10)

CONFLUENCE_READ = "getConfluenceContent"
CONFLUENCE_UPDATE = "updateConfluenceContent"
JIRA_READ = "getJiraIssue"
JIRA_UPDATE = "editJiraIssue"


def short_name(tool_name):
    return tool_name.rsplit("__", 1)[-1]


def confluence_id(inp):
    for key in ("contentId", "content_id"):
        if inp.get(key):
            return str(inp[key])
    for key in ("contentUrl", "content_url"):
        m = re.search(r"/(?:pages|blog|whiteboard|database|folder)/(\d+)", inp.get(key) or "")
        if m:
            return m.group(1)
    return None


def target(name, inp):
    """(種類, 対象 ID) を返す。対象外なら None"""
    if name in (CONFLUENCE_READ, CONFLUENCE_UPDATE):
        cid = confluence_id(inp)
        return ("confluence", cid) if cid else None
    if name in (JIRA_READ, JIRA_UPDATE):
        key = inp.get("issueIdOrKey")
        return ("jira", str(key).upper()) if key else None
    return None


def parse_ts(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def history(transcript, kind_id, current_id):
    """対象への (時刻, read|update) を古い順に返す。いま止めようとしている呼び出しは除く"""
    out = []
    with open(transcript, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("type") != "assistant" or d.get("isSidechain"):
                continue
            ts = parse_ts(d.get("timestamp"))
            for c in d.get("message", {}).get("content", []) or []:
                if not isinstance(c, dict) or c.get("type") != "tool_use" or c.get("id") == current_id:
                    continue
                name, inp = short_name(c.get("name", "")), c.get("input") or {}
                if target(name, inp) != kind_id:
                    continue
                if name == CONFLUENCE_READ and inp.get("detail") != "full":
                    continue  # 要約・見出しだけの読みは、編集の元にならない
                kind = "read" if name in (CONFLUENCE_READ, JIRA_READ) else "update"
                out.append((ts, kind))
    return out


def deny(reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=False))
    sys.exit(0)


def main():
    data = json.load(sys.stdin)
    name, inp = short_name(data.get("tool_name", "")), data.get("tool_input") or {}
    if name not in (CONFLUENCE_UPDATE, JIRA_UPDATE):
        return
    kind_id = target(name, inp)
    if kind_id is None:
        return
    transcript = data.get("transcript_path")
    if not transcript:
        return

    events = history(transcript, kind_id, data.get("tool_use_id"))
    kind, tid = kind_id
    how = (f"getConfluenceContent（content_id={tid}, detail=full）" if kind == "confluence"
           else f"getJiraIssue（issueIdOrKey={tid}）")
    advice = (f"編集の直前に {how} で最新版を読み直し、その内容に修正を加えてから編集してください。"
              "前回の読み・自分の前回の編集の結果を元にしないでください（その間に人が直していることがあります）。")

    last_read = max((i for i, (_, k) in enumerate(events) if k == "read"), default=None)
    if last_read is None:
        deny(f"{tid} をこのセッションでまだ読んでいません。{advice}")
    if any(k == "update" for _, k in events[last_read + 1:]):
        deny(f"{tid} は最後に読んだあとに編集しています。{advice}")
    read_at = events[last_read][0]
    if read_at is not None and datetime.now(read_at.tzinfo) - read_at > READ_TTL:
        deny(f"{tid} を最後に読んでから {int(READ_TTL.total_seconds() // 60)} 分を超えています。{advice}")


if __name__ == "__main__":
    main()
