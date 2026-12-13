"""Claude のプランの使用量の上限（5 時間・週）。ダッシュボードのサイドバーが読む。

出どころ: `claude -p` を画面なしで 1 回呼ぶと、stream-json の出力に rate_limit_event が出る
（rate_limit_info.unifiedWindows の five_hour・seven_day に utilization（0〜1）と resetsAt（epoch 秒））。
Desktop のセッションはステータスラインを動かさず、トランスクリプトにも残らないので、ほかに外から読める出どころが無い。

呼び出しは小さいモデルに一言返させるだけで、ツール・MCP・設定（hook）を読まず、セッションも残さない。
ブラウザが /api/usage を取りに来たときに、前の取得から INTERVAL_SEC 過ぎていれば裏で取り直す（閉じていれば呼ばない）。
FACTORY_NO_USAGE=1 で呼ばない（テスト・確認用のサーバ）。
"""

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

INTERVAL_SEC = int(os.environ.get("FACTORY_USAGE_INTERVAL") or 600)
TIMEOUT_SEC = 90
MODEL = os.environ.get("FACTORY_USAGE_MODEL") or "claude-haiku-5-5"
WORKDIR = Path.home() / ".claude" / "factory-usage"  # プロジェクトの設定・hook を読まないよう、空のフォルダで呼ぶ
WINDOWS = ("five_hour", "seven_day")

_lock = threading.Lock()
_state = {"windows": None, "fetched_at": None, "error": None, "tried_at": None, "running": False}


def command(claude):
    return [claude, "-p", "ok とだけ返す", "--output-format", "stream-json", "--verbose", "--model", MODEL,
            "--max-turns", "1", "--no-session-persistence", "--strict-mcp-config", "--tools", "", "--setting-sources", ""]


def parse(lines):
    """stream-json の行から {five_hour: {percent, resets_at}, seven_day: {...}}。上限の行が無ければ None。"""
    windows = None
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("type") != "rate_limit_event":
            continue
        uw = (d.get("rate_limit_info") or {}).get("unifiedWindows") or {}
        got = {}
        for k in WINDOWS:
            w = uw.get(k)
            if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)):
                got[k] = {"percent": round(w["utilization"] * 100), "resets_at": w.get("resetsAt")}
        if got:
            windows = got
    return windows


def fetch(run=subprocess.run, now=time.time):
    """1 回取りに行き、結果（または失敗の理由）を _state に入れる。"""
    claude = os.environ.get("FACTORY_CLAUDE_BIN") or shutil.which("claude")
    windows, error = None, None
    if not claude:
        error = "claude コマンドが見つからない"
    else:
        try:
            WORKDIR.mkdir(parents=True, exist_ok=True)
            p = run(command(claude), cwd=str(WORKDIR), capture_output=True, text=True, timeout=TIMEOUT_SEC,
                    stdin=subprocess.DEVNULL)
            windows = parse(p.stdout.splitlines())
            if windows is None:
                error = "上限の情報が出力に無い（プランの上限が無いアカウントかもしれない）"
        except (OSError, subprocess.SubprocessError) as e:
            error = f"claude を呼べない: {e}"
    with _lock:
        _state["tried_at"] = now()
        _state["running"] = False
        if windows:
            _state.update(windows=windows, fetched_at=now(), error=None)
        else:
            _state["error"] = error


def snapshot():
    with _lock:
        return {k: _state[k] for k in ("windows", "fetched_at", "error")} | {"interval_sec": INTERVAL_SEC}


def refresh_if_due(now=None, start=None):
    """前の取得から INTERVAL_SEC 過ぎていれば、裏で取り直す。取り直しを始めたら True。"""
    if os.environ.get("FACTORY_NO_USAGE") == "1":
        return False
    now = now if now is not None else time.time()
    with _lock:
        if _state["running"] or (_state["tried_at"] is not None and now - _state["tried_at"] < INTERVAL_SEC):
            return False
        _state["running"] = True
    (start or (lambda: threading.Thread(target=fetch, daemon=True).start()))()
    return True
