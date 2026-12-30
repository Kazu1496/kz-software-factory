#!/usr/bin/env python3
"""watch.py が起動した本体の PreToolUse hook。本体と、本体が起動したエージェントのすべてに効く。

メンションの本文に従ってしまっても、決めた相手への書き込みと、決めた場所の読み取りしかできないようにする。

- slack_send_message: 自分の DM と、自動応答モードの間に mention.py が組み立てた返信（宛先と文が一致するものを 1 回だけ）
- slack_send_message_draft: 下書きを記録した質問のスレッドだけ
- slack_add_reaction: 仕分けでスタンプを付けると決めた投稿に、決めた絵文字だけ
- Slack のほかの書き込み: 拒否。読み取り（search・read・get）は通す
- Bash: mention.py と、read-guard.py が通す rg だけ
- Agent: 止めない。確認役（slack-stamp-checker）に渡した文を残し、triage が照合できるようにする
- Read: read-guard.py と同じ場所と、作業フォルダ。Write: 作業フォルダだけ

判定できない入力は拒否する（終了コード 2）。
"""

import importlib.util
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

SCRIPT = ".claude/skills/slack-mention/mention.py"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mention, read_guard = load("mention"), load("read-guard")


def check_local(tool, args, data):
    """手元のコマンドとファイル。通せなければ read_guard.Denied。"""
    if tool == "Bash":
        command = args["command"]
        if command.split()[:2] != ["python3", SCRIPT]:
            return read_guard.check_command(command, data)
        read_guard.reject_shell_syntax(command)
        if shlex.split(command)[:2] != ["python3", SCRIPT]:
            raise read_guard.Denied(f"動かせるのは {SCRIPT} だけ")
        return None
    path = (Path(data["cwd"]) / args["file_path"]).resolve()
    if path.is_relative_to((mention.state_dir() / "work").resolve()):
        return None
    if tool == "Read":
        return read_guard.check_path(args["file_path"], data)
    raise read_guard.Denied("書いてよいのは作業フォルダだけ")


def auto_reply(args, replies):
    """mention.py が組み立てた返信と、宛先も文も一致するもの。"""
    if set(args) - {"channel_id", "thread_ts", "message"}:
        return None
    return next((r for r in replies if (r["channel_id"], r["thread_ts"], r["message"].strip())
                 == (args.get("channel_id"), args.get("thread_ts"), str(args.get("message")).strip())), None)


def send_message(args, me):
    """自動の返信は、通す前に「送った」と残す。送信の結果が分からないまま回が落ちても、二度は送らない。"""
    with mention.locked():
        state, now = mention.load(), int(time.time())
        reply = auto_reply(args, mention.pending_replies(state, now))
        if reply:
            state["items"][reply["id"]].setdefault("auto_sent", {})[reply["kind"]] = now
            mention.save(state)
            return None
    return reason_to_deny("slack_send_message", args, [], me)


def reason_to_deny(tool, args, items, me):
    if re.match(r"slack_(search|read|get)_", tool) and tool != "slack_get_file_upload_url":
        return None
    if tool == "slack_send_message":
        return None if me and args.get("channel_id") == me and not args.get("thread_ts") else "送ってよいのは、自分の DM と、mention.py が返した自動の返信（message を 1 文字も変えない。1 回だけ）"
    if tool == "slack_send_message_draft":
        ok = any(it["channel"] == args.get("channel_id") and it["thread_ts"] == args.get("thread_ts") and it.get("draft_file") and not it.get("external")
                 for it in items)
        return None if ok else "下書きを置けるのは、record で下書きを記録した質問のスレッドだけ"
    if tool == "slack_add_reaction":
        ok = any(it["channel"] == args.get("channel_id") and it["ts"] == args.get("message_ts") and it["sure"] and not it["reacted"]
                 and mention.STAMPS.get(it["kind"]) == str(args.get("emoji")).strip(":") for it in items)
        return None if ok else "スタンプを付けられるのは、triage の stamp にある投稿と絵文字だけ"
    return f"この仕事では使わない操作: {tool}"


def main():
    try:
        data = json.load(sys.stdin)
        tool = data["tool_name"].rsplit("__", 1)[-1]
        if tool in ("Agent", "Task"):
            if data["tool_input"].get("subagent_type") == "slack-stamp-checker":
                with (mention.state_dir() / mention.CHECKED).open("a") as f:
                    f.write(data["tool_input"]["prompt"] + "\n")
            return 0
        if tool in ("Bash", "Read", "Write"):
            check_local(tool, data["tool_input"], data)
            return 0
        if tool == "slack_send_message":
            reason = send_message(data["tool_input"], os.environ.get("SLACK_MENTION_SELF"))
        else:
            reason = reason_to_deny(tool, data["tool_input"], list(mention.load()["items"].values()), os.environ.get("SLACK_MENTION_SELF"))
    except read_guard.Denied as e:
        reason = str(e)
    except Exception as e:  # 壊れた入力を通さない
        reason = f"判定できない: {e!r}"
    if reason:
        print(f"send-guard: {reason}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
