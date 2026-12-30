"""このマシンで動いている Claude Code のセッション（Desktop・CLI）を一覧にする。ダッシュボードの「セッション」の表示が読む。

出どころ:
- ~/.claude/sessions/<pid>.json: 起動中のセッションの登録（名前・状態 busy/idle・cwd・Desktop のセッション id）。
  Claude Code が書く。プロセスが止まっても残ることがあるので、pid が生きているものだけ採る
- ~/.claude/projects/<cwd を - にしたもの>/<sessionId>.jsonl: トランスクリプト。最後のやりとり・ブランチ・モデル・コストを読む

- ~/Library/Application Support/Claude/claude_desktop_config.json: Desktop のサイドバーのセクション（並び・名前）と、
  どのセッション（hostSessionId = local_…）がどのセクションにあるか、ピン留め。読むだけ（書くのは Desktop）
- ~/Library/Application Support/Claude/claude-code-sessions/<…>/<…>/<local_…>.json: Desktop のセッションの記録。
  ターンの終わりに Desktop が書く要約（postTurnSummary: 状態の一言・人に求めること、turnWrapUp: ターンのまとめ）を読む

どれも書式は文書化されていない。読めない項目は空にして、一覧そのものは出す。
factory の job との紐付けは、/factory run <job> で始まったセッション（costs の判定と同じ）か、名前に job の id があるもの。
"""

import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import costs as C

SESSIONS_DIR = Path(os.environ.get("FACTORY_SESSIONS_DIR") or Path.home() / ".claude" / "sessions")
PROJECTS_DIR = Path(os.environ.get("FACTORY_PROJECTS_DIR") or Path.home() / ".claude" / "projects")
DESKTOP_CONFIG = Path(os.environ.get("FACTORY_DESKTOP_CONFIG")
                      or Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json")
DESKTOP_SESSIONS_DIR = Path(os.environ.get("FACTORY_DESKTOP_SESSIONS_DIR")
                            or Path.home() / "Library" / "Application Support" / "Claude" / "claude-code-sessions")
TAIL_BYTES = 256 * 1024  # 最後のやりとりを探すのに読む、トランスクリプトの末尾
MAX_TAIL_BYTES = 16 * 1024 * 1024  # 詳細の会話を集めるのに遡る上限（ツールの出力が多いと、末尾だけでは会話が少ない）
JOB_ID = re.compile(r"\b([A-Z][A-Z0-9]*-\d+/[\w-]+)")
SYSTEMISH = ("<command-", "<local-command", "<system-reminder", "<task-notification", "<side-sessions-event",
             "<ci-monitor-event", "Caveat:", "[Request interrupted")
INJECTED = re.compile(r"<([a-z][\w-]*)\b[^>]*>.*?</\1>", re.S)


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True  # 別ユーザーのプロセスでも、生きてはいる
    except (OSError, ValueError, TypeError):
        return False


def transcript_path(cwd, session_id):
    return PROJECTS_DIR / re.sub(r"[^A-Za-z0-9]", "-", cwd or "") / f"{session_id}.jsonl"


def _text(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def _human_text(d):
    """人が打ったメッセージの本文。ツールの結果・コマンドの出力・システムの差し込みなら None。"""
    if d.get("type") != "user" or d.get("isMeta") or d.get("isSidechain"):
        return None
    content = d.get("message", {}).get("content")
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return None
    raw = _text(content)
    m = re.search(r"<command-name>(/[^<]+)</command-name>.*?<command-args>(.*?)</command-args>", raw, re.S)
    if m:
        return f"{m.group(1)} {m.group(2).strip()}".strip()
    # 差し込み（<system-reminder>…</system-reminder> や <artifact-view-context> など）を除いた、人が打った部分
    text = INJECTED.sub("", raw).strip()
    if not text or text.startswith(SYSTEMISH):
        return None
    return text


def _tail_lines(path, nbytes=TAIL_BYTES):
    """末尾 nbytes の行。(行, ファイルの頭まで読んだか)。"""
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - nbytes))
        data = f.read()
    lines = data.split(b"\n")
    if size > nbytes:
        lines = lines[1:]  # 途中から読んだ最初の行は欠けている
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out, size <= nbytes


def _tool_label(tool):
    name = tool.get("name", "")
    inp = tool.get("input") or {}
    qs = inp.get("questions") if isinstance(inp.get("questions"), list) else None
    if qs:  # AskUserQuestion: 入力待ちのセッションが何を聞いているか
        return f"{name}: " + " / ".join(str(q.get("question", "")) for q in qs if isinstance(q, dict))[:300]
    detail = inp.get("description") or inp.get("file_path") or inp.get("command") or inp.get("pattern") or ""
    return f"{name}: {str(detail).splitlines()[0][:100]}" if str(detail).strip() else name


def epoch(at):
    """トランスクリプトの時刻（ISO 8601）を epoch 秒に。読めなければ 0。"""
    try:
        return datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0


class _Scan:
    """トランスクリプト 1 本を前から読んだ結果。次は増えた分（前に読んだ位置から）だけ読む。"""

    def __init__(self):
        self.offset = 0
        self.info = {"last_human": None, "last_human_at": None, "last_reply": None, "last_tool": None,
                     "last_at": None, "model": None, "branch": None}
        # 最後の返事が API のエラー（利用上限など）なら {at, first_at, kind, limit, resets_at, text}。
        # first_at は、続きが動かないまま重なったエラーの最初の時刻（送り直してまた当たっても変わらない）
        self.error = None
        self.usage = {}  # message id → (出力トークン, model, usage)。同じ id は出力トークンの多い行を採る

    def feed(self, d):
        if d.get("isSidechain"):
            return
        info = self.info
        if d.get("timestamp"):
            info["last_at"] = d["timestamp"]
        if d.get("gitBranch"):
            info["branch"] = d["gitBranch"]
        if d.get("type") == "assistant":
            m = d.get("message", {})
            model = m.get("model") or ""
            if d.get("isApiErrorMessage"):
                quota = d.get("quotaLimits") or {}
                at = epoch(d.get("timestamp"))
                self.error = {"at": at, "first_at": self.error["first_at"] if self.error else at, "kind": d.get("error"), "limit": quota.get("rateLimitType"),
                              "resets_at": quota.get("resetsAt"), "text": _text(m.get("content")).strip()}
            elif model and not model.startswith("<"):
                info["model"] = model
                self.error = None  # エラーのあとに続きが動いた
            mid, u = m.get("id"), m.get("usage") or {}
            out = u.get("output_tokens", 0)
            if mid and model and (mid not in self.usage or out >= self.usage[mid][0]):
                self.usage[mid] = (out, model, u)
            blocks = m.get("content") or []
            tool = next((b for b in reversed(blocks) if isinstance(b, dict) and b.get("type") == "tool_use"), None)
            text = _text(blocks).strip()
            if text:
                info["last_reply"], info["last_tool"] = text, None
            if tool:
                info["last_tool"] = _tool_label(tool)
            return
        text = _human_text(d)
        if text:
            info["last_human"], info["last_human_at"] = text, d.get("timestamp")
            info["last_reply"] = info["last_tool"] = None

    def cost(self, prices):
        return sum(C.usd(model, C.tokens(u), prices) or 0.0 for _, model, u in self.usage.values())


_scans = {}  # path → _Scan
_scan_lock = threading.Lock()  # ダッシュボードでは、画面の要求と通知のスレッドが同じトランスクリプトを読む


def scan(path):
    """path の _Scan。前に読んだ位置から増えた分だけ読む（小さくなっていたら読み直す）。"""
    with _scan_lock:
        return _scan(path)


def _scan(path):
    sc = _scans.get(path)
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if sc is None or size < sc.offset:
        sc = _scans[path] = _Scan()
    if size == sc.offset:
        return sc
    with open(path, "rb") as f:
        f.seek(sc.offset)
        data = f.read(size - sc.offset)
    end = data.rfind(b"\n")
    if end < 0:
        return sc  # 書きかけの 1 行だけ。次に読む
    for line in data[:end].split(b"\n"):
        try:
            sc.feed(json.loads(line))
        except (ValueError, AttributeError):
            continue
    sc.offset += end + 1
    return sc


_job_cache = {}  # path → (job id, 読んだときの大きさ)


def orchestrated_job(path):
    """/factory run <job> で始まったセッションの job の id。見つかれば覚え、無ければファイルが増えるたびに読み直す
    （始まったばかりのセッションには、まだ /factory run が書かれていないことがある）。"""
    try:
        size = path.stat().st_size
        hit = _job_cache.get(path)
        if hit and (hit[0] or hit[1] == size):
            return hit[0]
        with open(path) as f:
            jid = C._orchestrated_job(f)
    except (OSError, ValueError):
        return None
    _job_cache[path] = (jid, size)
    return jid


def subagents_running(path, within_sec=120, now=None):
    """直近に書かれたサブエージェントのトランスクリプトの数（動いている目安）。"""

    now = now or time.time()
    d = path.with_suffix("") / "subagents"
    if not d.is_dir():
        return 0
    n = 0
    for p in d.glob("*.jsonl"):
        try:
            if now - p.stat().st_mtime < within_sec:
                n += 1
        except OSError:
            pass
    return n


def _mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def _last_active(path, sc):
    """セッションが最後に動いた時刻（epoch 秒）。本人の最後の行と、サブエージェントの最後の書き込みの新しいほう。"""
    return max([epoch(sc.info["last_at"]), *(_mtime(p) for p in (path.with_suffix("") / "subagents").glob("*.jsonl"))])


_titles = {}  # セッション id → Desktop の一覧の名前


def _desktop_title(session_id):
    """閉じているセッションの、Desktop の一覧での名前。見つからなければ None。"""
    if session_id not in _titles:
        for p in DESKTOP_SESSIONS_DIR.glob("*/*/local_*.json"):
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(d, dict) and d.get("cliSessionId") and d.get("title"):
                _titles[d["cliSessionId"]] = d["title"]
    return _titles.setdefault(session_id, None)


def job_sessions(jobs):
    """job を動かしているセッション。{job id: {session_id, name, live, status, active_at, error}}（見つからない job は入れない）。

    jobs は {job id: job フォルダ}。/factory run <job> で始まったセッションか、その job の brief を渡したサブエージェントの
    親を探す（閉じたものも含む）。複数あれば、その job のために最後に動いたもの（レビュー画面だけを作った別のセッションが、
    いま別の用件で動いていても選ばない）。"""
    if not jobs:
        return {}
    found = {jid: {} for jid in jobs}  # {トランスクリプト: この job のサブエージェントの最後の書き込み。本人が動かしていれば None}
    root = C.transcripts_dir()
    for path in root.glob("*.jsonl"):
        jid = orchestrated_job(path)
        if jid in found:
            found[jid][path] = None
    markers = {f"Job folder: {jd}/": jid for jid, jd in jobs.items()}
    for path in root.glob("*/subagents/*.jsonl"):
        read = C._cached(path, C._read_subagent)
        for marker, jid in markers.items() if read else ():
            parent = root / f"{path.parents[1].name}.jsonl"
            if marker in read[0] and found[jid].get(parent, 0) is not None:
                found[jid][parent] = max(found[jid].get(parent, 0), _mtime(path))
    out = {}
    for jid, paths in found.items():
        scans = [(p, sc) for p in paths if (sc := scan(p))]
        if not scans:
            continue
        path, sc = max(scans, key=lambda x: _last_active(*x) if paths[x[0]] is None else paths[x[0]])
        reg = find(path.stem) or {}
        out[jid] = {"session_id": path.stem, "name": reg.get("name") or _desktop_title(path.stem), "live": bool(reg),
                    "status": reg.get("status"), "active_at": _last_active(path, sc), "error": sc.error}
    return out


SECTION_NAMES = {"pinned": "ピン留め", "routines": "ルーティン", "sessions": "セッション"}
REST_SECTION = {"id": "sessions", "name": "セッション", "order": 9_999}  # Desktop の設定が読めないときの Desktop のセッション
OTHER_SECTION = {"id": "other", "name": "Desktop の外", "order": 10_000}  # CLI など、Desktop のサイドバーに無いもの
_desktop = {"mtime": None, "value": None}


def desktop_sections():
    """Desktop のサイドバーのセクション。(local_… → {id, name, order}, 割り当ての無い Desktop のセッションの行き先)。

    ピン留めしたものはピン留めに、手で作ったセクションに入れたものはそこに、残りは「セッション」に入る（サイドバーと同じ）。
    設定を読めなければ空で返す（一覧はセクション無しで出す）。
    """
    try:
        mtime = DESKTOP_CONFIG.stat().st_mtime
    except OSError:
        return {}, None
    if _desktop["mtime"] == mtime:
        return _desktop["value"]
    try:
        prefs = json.loads(DESKTOP_CONFIG.read_text()).get("preferences", {}).get("epitaxyPrefs", {})
    except (OSError, ValueError, AttributeError):
        return {}, None
    by_id, rest = {}, None
    for scope in (prefs.get("dframe-code-sections") or {}).values():
        for s in scope.get("sections") or []:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            by_id[s["id"]] = {"id": s["id"], "name": s.get("name") or SECTION_NAMES.get(s.get("kind"), s["id"]),
                              "order": s.get("order", 0)}
            if s.get("kind") == "sessions":
                rest = by_id[s["id"]]
    where = {}
    for scope in (prefs.get("dframe-group-scopes") or {}).values():
        for key, gid in (scope.get("assignments") or {}).items():
            if gid in by_id:
                where[key.split(":", 1)[-1]] = by_id[gid]
    if "pinned" in by_id:
        for sid in prefs.get("starred-local-code-sessions") or []:
            where[sid] = by_id["pinned"]
    _desktop.update(mtime=mtime, value=(where, rest))
    return where, rest


def section_of(host_session_id, where, rest):
    if not host_session_id:
        return OTHER_SECTION
    return where.get(host_session_id) or rest or REST_SECTION


def list_sessions(prices=None, job_ids=()):
    """起動中のセッション。新しく動いた順。"""
    prices = prices or {}
    where, rest = desktop_sections()
    out = []
    for reg in SESSIONS_DIR.glob("*.json"):
        try:
            d = json.loads(reg.read_text())
        except (OSError, ValueError):
            continue
        if not alive(d.get("pid")):
            continue
        sid = d.get("sessionId")
        path = transcript_path(d.get("cwd"), sid)
        sc = scan(path) if path.is_file() else None
        tail = sc.info if sc else {}
        name = d.get("name") or ""
        job = orchestrated_job(path) if path.is_file() else None
        if not job:
            m = JOB_ID.search(name)
            job = m.group(1) if m else None
        if job and job_ids and job not in job_ids:
            job = None
        out.append({
            "pid": d.get("pid"),
            "session_id": sid,
            "host_session_id": d.get("hostSessionId"),
            "section": section_of(d.get("hostSessionId"), where, rest),
            "name": name,
            "status": d.get("status") or "unknown",
            "status_since": d.get("statusUpdatedAt"),
            "started_at": d.get("startedAt"),
            "cwd": d.get("cwd"),
            "entrypoint": d.get("entrypoint"),
            "kind": d.get("kind"),
            "version": d.get("version"),
            "job": job,
            "transcript": str(path) if path.is_file() else None,
            "cost_usd": sc.cost(prices) if sc else None,
            "subagents": subagents_running(path) if path.is_file() else 0,
            **{k: tail.get(k) for k in ("last_human", "last_human_at", "last_reply", "last_tool", "last_at", "model", "branch")},
        })
    out.sort(key=lambda s: -(s.get("status_since") or s.get("started_at") or 0))
    return out


def find(session_id):
    for reg in SESSIONS_DIR.glob("*.json"):
        try:
            d = json.loads(reg.read_text())
        except (OSError, ValueError):
            continue
        if d.get("sessionId") == session_id and alive(d.get("pid")):
            return d
    return None


def recent_messages(session_id, limit=40):
    """セッションの最近の会話（人と Claude の本文だけ。ツールの呼び出しは出さない）。古い順の [{role, at, text}]。"""
    d = find(session_id)
    if not d:
        return None
    path = transcript_path(d.get("cwd"), session_id)
    if not path.is_file():
        return []
    nbytes = TAIL_BYTES
    while True:  # limit 件そろうか、頭に着くか、上限まで、読む幅を倍にして遡る
        rows, whole = _tail_lines(path, nbytes)
        items = []
        for x in rows:
            if x.get("isSidechain"):
                continue
            at = x.get("timestamp")
            human = _human_text(x)
            if human:
                items.append({"role": "human", "at": at, "text": human[:4000]})
            elif x.get("type") == "assistant":
                text = _text(x.get("message", {}).get("content") or []).strip()
                if text:
                    items.append({"role": "claude", "at": at, "text": text[:4000]})
        if len(items) >= limit or whole or nbytes >= MAX_TAIL_BYTES:
            return items[-limit:]
        nbytes *= 2


def desktop_summary(host_session_id):
    """Desktop がターンの終わりに書いた要約。{category, state, needs, recap, stale} か None（Desktop の外・まだ無い）。

    stale: 最後の Claude の返事より前のターンの要約（そのあと動いていて、まだ書き直されていない）。
    """
    if not host_session_id or not re.fullmatch(r"local_[\w-]+", host_session_id):
        return None
    path = next(DESKTOP_SESSIONS_DIR.glob(f"*/*/{host_session_id}.json"), None)
    try:
        d = json.loads(path.read_text()) if path else None
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    pts = d.get("postTurnSummary") if isinstance(d.get("postTurnSummary"), dict) else {}
    wrap = d.get("turnWrapUp") if isinstance(d.get("turnWrapUp"), dict) else {}
    out = {"category": pts.get("status_category") or None, "state": pts.get("status_detail") or None,
           "needs": pts.get("needs_action") or None, "recap": wrap.get("description") or None,
           "stale": bool(pts) and d.get("postTurnSummaryFor") != d.get("lastAssistantUuid")}
    return out if any(out[k] for k in ("state", "needs", "recap")) else None


def detail(session_id, limit=40):
    """詳細のドロワーが読むもの。{summary, messages} か None（動いていない）。"""
    d = find(session_id)
    if not d:
        return None
    return {"summary": desktop_summary(d.get("hostSessionId")), "messages": recent_messages(session_id, limit)}
