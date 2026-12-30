"""job のサブエージェントの動き（いつ動いたか・いつ書き始めたか・何を打ったか）を、トランスクリプトから読む。

- digests(): 全サブエージェントの要点。job フォルダ・役・タスク・切り口・動いた時刻・書き始め・コミット・報告の時刻
- lines():   1 体のコマンド・発言・出力を、画面に出す行にしたもの

トランスクリプトは Claude Code が古いものから消す（既定 30 日）。要点は `.dev/factory-agents.json` に残し、消えたあとも
計画と実績を出せるようにする。ログの行は残さない（消えたら出せない）。
トランスクリプトの書式は文書化されていない。読めない行は飛ばす。
"""

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

import costs as C

JOB_FOLDER = re.compile(r"Job folder: (\S+?)/?\.?(?=\s|$)")
ANGLE = re.compile(r"(?:^|\n)Angle: ([\w-]+)\.")
EDIT_TOOLS = ("Edit", "Write", "NotebookEdit")
SHELL_WRITE = re.compile(r"cat\s*>|write_text|open\([^)]*['\"]w")
REPORT_WRITE = re.compile(SHELL_WRITE.pattern + r"|sed -i|>>|STATUS")
COMMIT = re.compile(r"\bgit\b[^\n;&|]*\bcommit\b")
VERSION = 1
MAX_TEXT = 400
OUT_LINES = 6

_lock = threading.Lock()
_digests = None  # トランスクリプトのパス → {sig, d}
_saved_to = None


def cache_path():
    return Path(os.environ.get("FACTORY_ROOT") or C.WORKSPACE) / ".dev" / "factory-agents.json"


def epoch(at):
    try:
        return round(datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def _load():
    try:
        data = json.loads(cache_path().read_text())
        return data["files"] if data.get("version") == VERSION else {}
    except (OSError, ValueError, KeyError, AttributeError):
        return {}


def _save(files):
    path = cache_path()
    tmp = path.with_name(f"{path.name}.{os.getpid()}")
    try:
        path.parent.mkdir(exist_ok=True)
        tmp.write_text(json.dumps({"version": VERSION, "files": files}, ensure_ascii=False))
        tmp.replace(path)
    except OSError:
        pass  # 残せなくても、今あるトランスクリプトの分は出せる


def digests():
    """[{path, job_dir, agent, task, angle, times, edits, commits, reports}]。時刻は epoch 秒。job のものだけ。"""
    global _digests, _saved_to
    with _lock:
        if _digests is None or _saved_to != cache_path():
            _digests, _saved_to = _load(), cache_path()
        changed = False
        for path in C.transcripts_dir().glob("*/subagents/*.jsonl"):
            try:
                st = path.stat()
            except OSError:
                continue
            sig = [st.st_mtime_ns, st.st_size]
            hit = _digests.get(str(path))
            if hit and hit["sig"] == sig:
                continue
            try:
                d = _digest(path)
            except (OSError, ValueError):
                continue
            _digests[str(path)] = {"sig": sig, "d": d}
            changed = True
        if changed:
            _save(_digests)
        return [{"path": p, **v["d"]} for p, v in _digests.items() if v["d"]]


def _digest(path):
    with open(path) as f:
        prompt, _ = C._first_prompt(f)
        if "Job folder: " not in prompt:
            prompt += C._briefs_named(prompt)
        m = JOB_FOLDER.search(prompt)
        if not m:
            return None
        meta_path = path.with_suffix(".meta.json")
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        task, angle = C.TASK.search(prompt), ANGLE.search(prompt)
        out = {"job_dir": m.group(1), "agent": meta.get("agentType") or "unknown", "angle": angle.group(1) if angle else None,
               "task": task.group(1) if task else None, "times": [], "edits": [], "commits": [], "reports": []}
        f.seek(0)
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            at = epoch(d.get("timestamp"))
            if at is None or d.get("type") not in ("user", "assistant"):
                continue
            if not out["times"] or out["times"][-1] != at:
                out["times"].append(at)
            for b in _blocks(d):
                if b.get("type") == "tool_use":
                    _mark(out, at, b.get("name"), b.get("input") or {})
    return out


def _blocks(d):
    content = (d.get("message") or {}).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def _mark(out, at, name, args):
    cmd = str(args.get("command") or "")
    target = str(args.get("file_path") or args.get("notebook_path") or "")
    if name in EDIT_TOOLS and target.endswith("/build.md") or name == "Bash" and "build.md" in cmd and REPORT_WRITE.search(cmd):
        out["reports"].append(at)
    elif name in EDIT_TOOLS or name == "Bash" and SHELL_WRITE.search(cmd):
        out["edits"].append(at)
    if name == "Bash" and COMMIT.search(cmd):
        out["commits"].append(at)


# ---- 画面に出す行 ------------------------------------------------------------

SECRET = re.compile(r"(?i)((?:password|passwd|secret|token|api[_-]?key|authorization|cookie)[\"']?\s*[:=]\s*[\"']?(?:bearer\s+|basic\s+)?)[^\s\"'&,;]+")
URL_QUERY = re.compile(r"(https?://[^\s?\"'<>]+)\?[^\s\"'<>]+")
URL_USER = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@\"'<>]*:)[^\s/\"'<>]+(?=@)", re.I)
TOKEN = re.compile(r"\b(?:gh[pousr]_|github_pat_|xox[a-z]-|xapp-|sk-|glpat-|AKIA|ASIA|AIza|ATATT|eyJ)[\w.=-]{12,}")
LOGIN_FILE = "login-url"


def masked(text):
    """ログイン URL・トークンなどを画面に出さない（/api/file が login-url.txt を返さないのと同じ理由）。"""
    text = URL_USER.sub(r"\1…", URL_QUERY.sub(r"\1?…", text))
    text = TOKEN.sub("…", text)
    return SECRET.sub(r"\1…", text)


def _short(text, limit=MAX_TEXT):
    text = masked(text.strip())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _result_text(b):
    c = b.get("content")
    if isinstance(c, str):
        return c
    return "\n".join(x.get("text", "") for x in c or [] if isinstance(x, dict))


def lines(path, start=None, end=None, limit=200):
    """[{at, kind, text}]。kind は cmd（コマンド）・out（出力）・say（発言）・file（書いたファイル）・read（読んだ・探した）。"""
    out, hidden, first = [], set(), True
    try:
        f = open(path)
    except OSError:
        return []
    with f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            at = epoch(d.get("timestamp"))
            if at is None or d.get("type") not in ("user", "assistant"):
                continue
            is_prompt, first = first and d["type"] == "user", False if d["type"] == "user" else first
            if is_prompt or start and at < start - 1 or end and at > end + 1:
                continue
            for b in _blocks(d):
                kind = b.get("type")
                if kind == "text" and d["type"] == "assistant" and b.get("text", "").strip():
                    out.append({"at": at, "kind": "say", "text": _short(b["text"])})
                elif kind == "tool_use":
                    row = _tool_line(b.get("name"), b.get("input") or {})
                    if LOGIN_FILE in json.dumps(b.get("input") or {}):
                        hidden.add(b.get("id"))
                    out.append({"at": at, **row})
                elif kind == "tool_result":
                    if b.get("tool_use_id") in hidden:
                        out.append({"at": at, "kind": "out", "text": "（ログイン URL を含むので出さない）"})
                        continue
                    body = [x for x in _result_text(b).splitlines() if x.strip()]
                    if body:
                        more = f"\n… ほか {len(body) - OUT_LINES} 行" if len(body) > OUT_LINES else ""
                        out.append({"at": at, "kind": "out", "text": _short("\n".join(body[-OUT_LINES:])) + more})
    return out[-limit:]


def _tool_line(name, args):
    if name == "Bash":
        return {"kind": "cmd", "text": _short(str(args.get("command") or ""))}
    target = str(args.get("file_path") or args.get("notebook_path") or args.get("path") or args.get("pattern") or "")
    if name in EDIT_TOOLS:
        return {"kind": "file", "text": _short(target)}
    return {"kind": "read", "text": _short(f"{name} {target}")}


def last_command(path):
    """いちばん新しいコマンド（ボードのカードに 1 行で出す）。"""
    for row in reversed(lines(path, limit=80)):
        if row["kind"] in ("cmd", "file"):
            return row
    return None
