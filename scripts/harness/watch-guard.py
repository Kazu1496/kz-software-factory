#!/usr/bin/env python3
"""Stop hook: 設計セッションが張った `job watch <job> --until-event` が死んだまま止まらせない（#249）。

`--until-event` は知らせを 1 つ出すと抜けるので、張り直しはセッションの記憶に頼っていた。要約・長いターン・
アプリの再起動のあとに張り直し忘れると、ダッシュボードの投稿・答えが誰にも届かず job が止まった
（12/02〜12/14 の投稿 30 件のうち 21 件が、見張りが動いていない間に届いた）。

`job watch <job>`（--once 以外）は張るたびに job の questions/.watcher.json（pid・session_id）を書く。
このセッションが最後に張った job のうち、まだ終わっていない（done・abandoned 以外の）job の見張りの pid が
生きていなければ、止まるのを止めて張り直させる。同じ止まりで 2 回は止めない（stop_hook_active）。

入力: Stop hook の JSON（stdin。session_id・stop_hook_active）
出力: 止めるときだけ {"decision": "block", "reason": ...}（stdout）
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
sys.path.insert(0, str(ROOT / "factory" / "lib"))


def watching(pid):
    """pid が生きていて、job watch のプロセスか（pid の使い回しで別のプロセスを生きていると見ない）。"""
    try:
        out = subprocess.run(["ps", "-p", str(int(pid)), "-o", "command="], capture_output=True, text=True).stdout
    except (ValueError, TypeError, OSError):
        return False
    return "job watch" in out


def dead_watches(session_id):
    import product as P
    out = []
    try:
        files = P.all_job_files()
    except Exception:  # パックが読めなければ何もしない（Stop を止めない）
        return out
    for jf in files:
        w = jf.parent / "questions" / ".watcher.json"
        try:
            d = json.loads(w.read_text())
            stage = json.loads(jf.read_text()).get("stage")
        except (OSError, ValueError):
            continue
        if d.get("session_id") != session_id or stage in ("done", "abandoned") or watching(d.get("pid")):
            continue
        out.append(f"{jf.parents[3].name}/{jf.parents[1].name}")
    return sorted(out)


def main():
    data = json.load(sys.stdin)
    if data.get("stop_hook_active") or not data.get("session_id"):
        return 0
    jobs = dead_watches(data["session_id"])
    if not jobs:
        return 0
    cmds = "\n".join(f"- `factory/bin/job watch {j} --until-event`" for j in jobs)
    print(json.dumps({"decision": "block", "reason": (
        "このセッションが張った job watch が止まっている（知らせを出して抜けたか、プロセスが落ちた）。"
        "張り直さないと、ダッシュボードの投稿・答えが誰にも届かない（#249）。\n"
        "届いていた知らせがあれば先に対応し、次を Bash の run_in_background で張り直してから止まる:\n" + cmds
    )}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
