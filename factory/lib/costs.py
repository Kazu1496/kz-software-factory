"""job のサブエージェントのトークンとコスト（API 相当の目安）を、メッセージ単位で読む。

job の brief は必ず `Job folder: <job フォルダ>/` を含むので、最初のプロンプトにそれがあるサブエージェントのトランスクリプトを
job のものとみなす。作り直しでは同じ builder を再開する（同じトランスクリプトに続きが書かれる）ので、ステップへの振り分けは
トランスクリプト単位ではなく、メッセージの時刻で行う（timeline.py）。

オーケストレーター（/factory run のセッション）自身の分は、最初のほうのユーザーのメッセージに `/factory run <job>` がある
メインのセッション（トランスクリプトの直下の *.jsonl）を、その job のものとして数える（agent は orchestrator）。

同じ job フォルダで job を作り直す（前の job を abandon して job.abandoned-* に退く）と、前の試行のエージェントも同じ
`Job folder:` を名指ししている。job の created より前のメッセージは前の試行の分として分ける（split_prior）。
トランスクリプトの書式は文書化されていない。読めない行は飛ばす。
"""

import itertools
import json
import os
import re
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
TASK = re.compile(r"Task: ([^\s.]+)\.")
TOKEN_KINDS = ("input", "output", "cache_write", "cache_read")
ORCHESTRATOR = "orchestrator"
ORCHESTRATOR_RUN = re.compile(r"(?:^|\n)\s*/factory run ([A-Z][A-Z0-9]*-\d+/[\w-]+)"
                              r"|<command-name>/factory</command-name>\s*<command-args>\s*run\s+([A-Z][A-Z0-9]*-\d+/[\w-]+)")
ORCHESTRATOR_SCAN_USERS = 10  # /factory run を探す、セッションの最初のユーザーのメッセージの数


def transcripts_dir():
    override = os.environ.get("FACTORY_TRANSCRIPTS")
    if override:
        return Path(override)
    root = Path(os.environ.get("FACTORY_ROOT") or WORKSPACE)
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root))


def price_of(model, prices):
    if model in prices:
        return prices[model]
    for name, price in prices.items():  # 日付の付いた ID（claude-opus-5-5-2026xxxx など）
        if not name.startswith("_") and model.startswith(name):
            return price
    return None


def tokens(u):
    """usage → {input, output, cache_write, cache_read, cache_write_1h}。"""
    cc = u.get("cache_creation") or {}
    w1h = cc.get("ephemeral_1h_input_tokens", 0)
    write = u.get("cache_creation_input_tokens", 0) or (cc.get("ephemeral_5m_input_tokens", 0) + w1h)
    return {"input": u.get("input_tokens", 0), "output": u.get("output_tokens", 0),
            "cache_write": write, "cache_write_1h": w1h, "cache_read": u.get("cache_read_input_tokens", 0)}


def usd(model, tk, prices):
    price = price_of(model, prices)
    if price is None:
        return None
    w1h = tk["cache_write_1h"]
    return (tk["input"] * price["input"] + tk["output"] * price["output"]
            + (tk["cache_write"] - w1h) * price["cache_write_5m"] + w1h * price["cache_write_1h"]
            + tk["cache_read"] * price["cache_read"]) / 1_000_000


def _prompt(first):
    content = first.get("message", {}).get("content")
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict))


def messages(job_dir, prices):
    """job のサブエージェントの assistant メッセージ。[{at, agent, task, model, tokens, usd}]（時刻の順）。"""
    return messages_all([job_dir], prices)[str(job_dir)]


def messages_all(job_dirs, prices):
    """複数の job をトランスクリプト 1 回の走査で読む。{str(job_dir): [メッセージ]}。

    同じメッセージが複数行に分かれて書かれ、出力トークンは行によって違う（最後ほど多い）ので最大を採る。
    セッションの再開・fork で同じトランスクリプトが写っても、message id で 1 回にする。
    読んだ結果はファイルの更新時刻と大きさで使い回す（変わったファイルだけ読み直す）。"""
    markers = {f"Job folder: {jd}/": str(jd) for jd in job_dirs}
    found = {str(jd): {} for jd in job_dirs}
    ids = _job_ids(job_dirs)
    for path in transcripts_dir().glob("*/subagents/*.jsonl"):
        read = _cached(path, _read_subagent)
        if read is None:
            continue
        prompt, agent, task, bucket = read
        key = next((k for marker, k in markers.items() if marker in prompt), None)
        if key is not None:
            _merge(found[key], bucket, agent, task)
    if ids:
        for path in transcripts_dir().glob("*.jsonl"):
            read = _cached(path, _read_main)
            key = ids.get(read[0]) if read else None
            if key is not None:
                _merge(found[key], read[1], ORCHESTRATOR, None)
    for jd in job_dirs:
        found[str(jd)].update(_gemini_usage(Path(jd)))
    out = {}
    for key, bucket in found.items():
        msgs = []
        for m in bucket.values():
            tk = tokens(m.pop("_u"))
            m.pop("_out")
            m["tokens"] = tk
            m["usd"] = usd(m["model"], tk, prices)
            msgs.append(m)
        out[key] = sorted(msgs, key=lambda m: m["at"])
    return out


_file_cache = {}  # path → ((mtime_ns, size), 読んだ結果)


def _cached(path, read):
    """read(path) の結果。前に読んだときから更新時刻も大きさも変わっていなければ、読み直さない。"""
    try:
        st = path.stat()
    except OSError:
        return None
    sig = (st.st_mtime_ns, st.st_size)
    hit = _file_cache.get(path)
    if hit and hit[0] == sig:
        return hit[1]
    try:
        value = read(path)
    except (OSError, ValueError):
        value = None
    _file_cache[path] = (sig, value)
    return value


def _read_subagent(path):
    """(最初のプロンプト, agent, task, {message id: メッセージ})。job の brief でなければメッセージは読まない。"""
    with open(path) as f:
        prompt, skipped = _first_prompt(f)
        if "Job folder: " not in prompt:
            prompt += _briefs_named(prompt)
        if "Job folder: " not in prompt:
            return prompt, None, None, {}
        meta_path = path.with_suffix(".meta.json")
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        task = TASK.search(prompt)
        bucket = {}
        _collect(itertools.chain(skipped, f), bucket)
    return prompt, meta.get("agentType") or "unknown", task.group(1) if task else None, bucket


PROMPT_SCAN_LINES = 50


def _first_prompt(f):
    """(最初の user メッセージのテキスト, それまでに読み飛ばした行)。1 行目が attachment（queued_command）の
    トランスクリプトがあるので、テキストのプロンプトを持つ user の行まで飛ばす（#453）。飛ばした行も集計に回す。"""
    skipped = []
    for line in f:
        skipped.append(line)
        try:
            d = json.loads(line)
        except ValueError:
            d = {}
        if d.get("type") == "user":
            prompt = _prompt(d)
            if prompt.strip():
                return prompt, skipped
        if len(skipped) >= PROMPT_SCAN_LINES:
            break
    return "", skipped


BRIEF_PATH = re.compile(r"(/[^\s`'\"（）()]+\.(?:txt|md))")


def _briefs_named(prompt):
    """プロンプトが brief を貼らずにファイルで渡しているとき（「全文は <パス> にある」）、そのファイルの中身。
    job の見分けは brief の `Job folder:` の行で行うので、ファイルの側にあれば同じに数える。"""
    out = []
    for p in BRIEF_PATH.findall(prompt)[:5]:
        try:
            text = Path(p).read_text()[:20000]
        except (OSError, ValueError):
            continue
        if "Job folder: " in text:
            out.append("\n" + text)
    return "".join(out)


def _read_main(path):
    """(/factory run の job の id, {message id: メッセージ})。/factory run のセッションでなければ (None, {})。"""
    with open(path) as f:
        jid = _orchestrated_job(f)
        bucket = {}
        if jid is not None:
            _collect(f, bucket)
    return jid, bucket


def _gemini_usage(job_dir):
    """Gemini で動かしたレビュアー（factory/lib/gemini_review.py）の使用量。トランスクリプトに無いので job フォルダから読む。"""
    bucket = {}
    for path in sorted(job_dir.glob("review/round-*/gemini-*.usage.json")):
        try:
            d = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        u = d.get("usage") or {}
        bucket[f"gemini:{path.parent.name}/{path.name}"] = {
            "at": d.get("at", ""), "model": d.get("model", ""), "_out": u.get("output_tokens", 0), "_u": u,
            "agent": d.get("agent") or "unknown", "task": None}
    return bucket


def _merge(dst, src, agent, task):
    """読んだメッセージ src を、agent・task を付けて dst に足す（同じ id は出力トークンの多いほう）。"""
    for mid, m in src.items():
        if mid in dst and m["_out"] < dst[mid]["_out"]:
            continue
        dst[mid] = {**m, "agent": agent, "task": task}


def _collect(f, bucket):
    """f の残りの行の assistant メッセージを bucket（message id → メッセージ）に足す。"""
    for line in f:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") != "assistant":
            continue
        m = d.get("message", {})
        if (m.get("model") or "").startswith("<"):  # <synthetic>: API を呼ばずに Claude Code が書いた応答
            continue
        mid, u = m.get("id"), m.get("usage") or {}
        if mid in bucket and u.get("output_tokens", 0) < bucket[mid]["_out"]:
            continue
        bucket[mid] = {"at": (d.get("timestamp") or "")[:19] + "Z",
                       "model": m.get("model", ""), "_out": u.get("output_tokens", 0), "_u": u}


def _job_ids(job_dirs):
    """{job の id: str(job_dir)}。job.json が読めないフォルダは、オーケストレーターの分を数えない。"""
    out = {}
    for jd in job_dirs:
        try:
            out[json.loads((Path(jd) / "job.json").read_text())["id"]] = str(jd)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def _orchestrated_job(f):
    """メインのセッションのトランスクリプト f の最初のほうのユーザーのメッセージから、/factory run の job の id を探す。
    読んだ行は戻さない（続きの assistant メッセージは f から読む。/factory run より前の分は数えない）。"""
    users = 0
    for line in f:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") != "user":
            continue
        m = ORCHESTRATOR_RUN.search(_prompt(d))
        if m:
            return m.group(1) or m.group(2)
        users += 1
        if users >= ORCHESTRATOR_SCAN_USERS:
            return None
    return None


def split_prior(msgs, created):
    """(今の試行のメッセージ, created より前＝同じフォルダで作り直す前の試行のメッセージ)。時刻の無いメッセージは今の試行。"""
    if not created:
        return list(msgs), []
    now, prior = [], []
    for m in msgs:
        (prior if m["at"] != "Z" and m["at"] < created else now).append(m)
    return now, prior


def add(acc, m):
    """集計の器 acc に、メッセージ m を足す（usd が None のモデルは unknown に数える）。"""
    acc["messages"] = acc.get("messages", 0) + 1
    for k in TOKEN_KINDS:
        acc[k] = acc.get(k, 0) + m["tokens"][k]
    if m["usd"] is None:
        acc.setdefault("unknown_models", [])
        if m["model"] not in acc["unknown_models"]:
            acc["unknown_models"].append(m["model"])
    else:
        acc["usd"] = acc.get("usd", 0.0) + m["usd"]
    by = acc.setdefault("models", {}).setdefault(m["model"] or "?", {"messages": 0, "usd": 0.0, "output": 0})
    by["messages"] += 1
    by["usd"] += m["usd"] or 0.0
    by["output"] += m["tokens"]["output"]
    return acc


def empty():
    return {"messages": 0, "usd": 0.0, **{k: 0 for k in TOKEN_KINDS}}


def merge(acc, other):
    """集計 other を acc に足す。"""
    acc["messages"] = acc.get("messages", 0) + other.get("messages", 0)
    acc["usd"] = acc.get("usd", 0.0) + other.get("usd", 0.0)
    for k in TOKEN_KINDS:
        acc[k] = acc.get(k, 0) + other.get(k, 0)
    for model in other.get("unknown_models", []):
        acc.setdefault("unknown_models", [])
        if model not in acc["unknown_models"]:
            acc["unknown_models"].append(model)
    for model, o in other.get("models", {}).items():
        by = acc.setdefault("models", {}).setdefault(model, {"messages": 0, "usd": 0.0, "output": 0})
        for k in by:
            by[k] += o.get(k, 0)
    return acc


def cache_hit(acc):
    """入力のうちキャッシュから読んだ割合（入力・キャッシュ書き込み・キャッシュ読み込みの和に対して）。"""
    total = acc.get("input", 0) + acc.get("cache_write", 0) + acc.get("cache_read", 0)
    return round(acc.get("cache_read", 0) / total, 3) if total else None


FEW_JOBS = 3  # これより少ない件数では、中央値と幅から差を言わない（notes/harness/measurement.md）


def spread(values):
    """件数・中央値・最小・最大。比べるときは数字と一緒に残す。"""
    vs = sorted(values)
    n = len(vs)
    if not n:
        return {"n": 0, "median": None, "min": None, "max": None}
    mid = n // 2
    median = vs[mid] if n % 2 else (vs[mid - 1] + vs[mid]) / 2
    return {"n": n, "median": median, "min": vs[0], "max": vs[-1]}


def groups(jobs):
    """job の合計コストを、種別 × リスクごとの件数・中央値・幅にまとめる。

    比べられるのは done になった練習でない job だけ。途中の job（まだ全部を数えていない）・取り下げた job（abandoned）・
    練習は外し、外した数を返す。
    価格表に無いモデルのある job は金額が小さく出るので、その数も添える。
    """
    out, skipped = {}, {"running": 0, "abandoned": 0, "practice": 0}
    for j in jobs:
        if j.get("practice"):
            skipped["practice"] += 1
            continue
        if j.get("stage") != "done":
            skipped["abandoned" if j.get("stage") == "abandoned" else "running"] += 1
            continue
        g = out.setdefault((j.get("kind") or "feature", j.get("risk") or "?"), {"usd": [], "tasks": set(), "unknown_prices": 0})
        g["usd"].append(j["total"].get("usd", 0.0))
        g["tasks"].add(j.get("tasks", 0))
        if j["total"].get("unknown_models"):
            g["unknown_prices"] += 1
    rows = []
    for (kind, risk), g in sorted(out.items()):
        s = spread(g["usd"])
        rows.append({"kind": kind, "risk": risk, **s, "tasks": sorted(g["tasks"]),
                     "unknown_prices": g["unknown_prices"], "few": s["n"] < FEW_JOBS})
    return {"groups": rows, "skipped": skipped, "few_jobs": FEW_JOBS}
