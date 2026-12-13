"""レビュアーを Gemini（Google の Gemini API）で動かす。

Claude のサブエージェントと違い、Gemini にはツールを持たせない。読む材料（エージェント定義・brief・ルール・spec・build.md・
差分・変わったファイルの全文・前の round のレビュー）をこちらで集めて 1 回で渡し、返ってきた本文を確かめてから
review/round-N/review-<kind>.md に書く。コマンドを流せないので、確度は 3 までになる。

確かめるのは、1 行目が VERDICT: PASS|CHANGES か・## Findings があるか・Findings の `パス:行` が差分で変わった
ファイルか（factory はパスから担当タスクを割り出して差し戻すので、無いパスは作り直しを迷わせる）。
通らなければ何も書かずに失敗を返す。オーケストレーターは config の gemini.fallback のモデルで Claude のレビュアーを起動する。

使用量は呼ぶたびに review/round-N/gemini-<kind>-<時刻>.usage.json に残し、costs.py が job のコストに足す。
"""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

PREFIX = "gemini:"
KINDS = ("code", "comments")  # ツール無しで成り立つもの。security・ux・adversarial はコマンドや画面の結果に頼る
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta"
MAX_CHARS = 600_000  # 渡す材料の上限（文字数）。日本語は 1 文字 1 トークン近いので、入力の上限（100 万トークン）に余裕を残す。超えたら変わったファイルの全文から削る
FILE_CHARS = 120_000  # 変わったファイル 1 つの全文の上限
VERDICTS = ("VERDICT: PASS", "VERDICT: CHANGES")
# comments のレビュアーが「読む」の 1 に挙げる、ワークスペースのコメントの決まり
EXTRA_READS = {"comments": ["rules/comments.md", "rules/references/comment-guideline.md"]}

TOOLLESS = """\
# このレビューの進め方（Gemini で動かす。下のエージェント定義より優先する）

- ツールは使えない。ファイルを読む・コマンドを流す・ファイルを書くことはできない。読む材料は、このメッセージの
  「# 材料」にすべて入っている。材料に無いものを読んだ・流したと書かない
- エージェント定義に「読む」「流す」「書く」とあるのは、材料の該当する節を読むことに置き換える。確度は 3 まで
  （4 以上はコマンドの実行が要る）。確かめられなかったことは Notes に「未確認」と書く
- 返事は review-{kind}.md の中身だけ。1 行目は `VERDICT: PASS` か `VERDICT: CHANGES`。前置き・コードフェンスは付けない
- Findings の `パス:行` は「# 材料」の差分に出てくるファイルだけ。`git diff` の `+++ b/` の後ろと同じ、リポのルートからのパスで書く
  （リポ名を前に付けない・略さない）。差分の外のファイルを指さない
"""


LIMIT_STATUSES = (429,)
LIMIT_SECONDS = 3600  # 制限が解ける時刻が返事に無いときに、Gemini を呼ばずに飛ばす長さ


class ReviewError(Exception):
    pass


class LimitError(ReviewError):
    """Gemini の制限（レート・クォータ）に当たった。retry_after 秒のあいだは呼ばない。"""

    def __init__(self, message, retry_after=LIMIT_SECONDS):
        super().__init__(message)
        self.retry_after = retry_after


def retry_after(headers, body):
    """制限が解けるまでの秒数。Retry-After のヘッダーか、返事の retryDelay（"30s"）。無ければ LIMIT_SECONDS。"""
    value = (headers or {}).get("Retry-After")
    if value and str(value).isdigit():
        return int(value)
    m = re.search(r'"retryDelay":\s*"(\d+)(?:\.\d+)?s"', body or "")
    return int(m.group(1)) if m else LIMIT_SECONDS


def is_limit(status, body):
    return status in LIMIT_STATUSES or (status in (400, 403) and "RESOURCE_EXHAUSTED" in (body or ""))


def limited_until(state):
    """記録した制限が続いていれば、その時刻（epoch 秒）。無い・過ぎていれば None。"""
    try:
        until = json.loads(Path(state).read_text()).get("until", 0)
    except (OSError, ValueError):
        return None
    return until if until > time.time() else None


def remember_limit(state, seconds, reason):
    Path(state).parent.mkdir(parents=True, exist_ok=True)
    until = time.time() + seconds
    Path(state).write_text(json.dumps({"until": until, "until_at": _iso(until), "reason": reason[:300]},
                                      ensure_ascii=False) + "\n")


def state_path():
    """制限の記録の置き場所（job をまたいで効く。アカウント単位の制限なので）。"""
    return Path(os.environ.get("FACTORY_GEMINI_STATE") or Path.home() / ".cache" / "factory" / "gemini-limited.json")


def model_of(value):
    """config の値（`gemini:<モデル>`）から Gemini のモデル名を取る。Gemini でなければ None。"""
    return value[len(PREFIX):] if isinstance(value, str) and value.startswith(PREFIX) else None


def _sh(*args, cwd=None):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise ReviewError(f"{' '.join(args)} が失敗した（{cwd}）: {r.stderr.strip()[:300]}")
    return r.stdout


def _strip_frontmatter(text):
    return re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S).strip()


def _read(path, limit=None):
    try:
        text = Path(path).read_text()
    except (OSError, UnicodeDecodeError):
        return None
    if limit and len(text) > limit:
        return text[:limit] + f"\n…（{len(text) - limit} 文字を省いた）"
    return text


def brief_paths(brief):
    """brief の Viewpoints・Rules に出てくるファイルのパス（順序を保って重ねない）。"""
    out = []
    m = re.search(r"^Viewpoints[^:]*: (\S+)", brief, re.M)
    if m and not m.group(1).startswith("なし"):
        out.append(m.group(1))
    for m in re.finditer(r"^Kind viewpoints[^:]*: (\S+)", brief, re.M):
        out.append(m.group(1))
    out += re.findall(r"^- \[[^\]]+\] (\S+)", brief, re.M)
    return list(dict.fromkeys(out))


def changed_files(worktree, base):
    return [f for f in _sh("git", "diff", "--name-only", "--diff-filter=d", f"{base}...HEAD", cwd=worktree).splitlines() if f]


def materials(job_dir, job, kind, brief, workspace):
    """[(見出し, 本文)] と、差分で変わったファイルの集合。全文の節は後ろに置き、上限を超えたら削る。"""
    rnd = job["review_round"]
    head, tail, changed = [], [], set()
    for rel in brief_paths(brief) + EXTRA_READS.get(kind, []):
        path = Path(rel) if Path(rel).is_absolute() else workspace / rel
        body = _read(path)
        if body is not None:
            head.append((f"ルール・観点: {rel}", body))
    spec = job_dir / f"spec-v{job['spec_version']}"
    for p in sorted(spec.glob("*.md")) if spec.is_dir() else []:
        head.append((f"spec: {p.name}", p.read_text()))
    for tid, t in job["tasks"].items():
        build = _read(job_dir / "tasks" / tid / "build.md")
        if build is not None:
            head.append((f"build.md: {tid}", build))
    for m in range(rnd - 1, 0, -1):
        prev = _read(job_dir / "review" / f"round-{m}" / f"review-{kind}.md")
        if prev is not None:
            head.append((f"前の round（{m}）の review-{kind}.md", prev))
            break
    for tid, t in job["tasks"].items():
        wt, base = t.get("worktree"), t.get("base")
        if not wt or not base:
            continue
        files = changed_files(wt, base)
        changed.update(files)
        log = _sh("git", "log", "--oneline", f"{base}..HEAD", cwd=wt)
        diff = _sh("git", "diff", "--function-context", f"{base}...HEAD", cwd=wt)
        head.append((f"差分: タスク {tid}（リポ {t['repo']}・起点 {base}）", f"$ git log --oneline {base}..HEAD\n{log}\n"
                     f"$ git diff --function-context {base}...HEAD\n{diff}"))
        for f in files:
            body = _read(Path(wt) / f, FILE_CHARS)
            if body is not None:
                tail.append((f"変わったファイルの全文（HEAD）: {f}（リポ {t['repo']}）", body))
    return head, tail, changed


def prompt(agent_def, brief, kind, head, tail, limit=MAX_CHARS):
    def render(sections):
        return "\n\n".join(f"## {title}\n\n{body}" for title, body in sections)

    top = f"{TOOLLESS.format(kind=kind)}\n\n# エージェント定義\n\n{agent_def}\n\n# brief\n\n{brief}\n\n# 材料\n\n"
    text = top + render(head)
    if len(text) > limit:
        raise ReviewError(f"材料が上限を超える（{len(text)} 文字 > {limit}）。差分が大きいので Claude のレビュアーで")
    kept = []
    for sec in tail:
        if len(text) + len(render(kept + [sec])) + 2 > limit:
            continue
        kept.append(sec)
    return text + ("\n\n" + render(kept) if kept else "")


def call(model, text, api_key, endpoint=None, timeout=600):
    """Gemini API の generateContent を 1 回呼ぶ。(本文, usageMetadata)。"""
    url = f"{(endpoint or ENDPOINT).rstrip('/')}/models/{model}:generateContent"
    body = json.dumps({"contents": [{"role": "user", "parts": [{"text": text}]}],
                       "generationConfig": {"temperature": 0.2}}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw = res.read()
    except urllib.error.HTTPError as e:
        detail = e.read()[:2000].decode(errors="replace")
        if is_limit(e.code, detail):
            raise LimitError(f"Gemini の制限に当たった（{e.code}）: {detail[:300]}", retry_after(e.headers, detail)) from e
        raise ReviewError(f"Gemini API が {e.code} を返した: {detail[:500]}") from e
    except (urllib.error.URLError, OSError) as e:
        raise ReviewError(f"Gemini API に届かない: {e}") from e
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise ReviewError(f"Gemini API の返事が JSON でない: {raw[:200]!r}") from e
    cands = data.get("candidates") or []
    parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
    out = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not out.strip():
        raise ReviewError(f"Gemini の返事が空（finishReason: {cands[0].get('finishReason') if cands else 'なし'}）")
    return out, data.get("usageMetadata") or {}


def clean(text):
    text = text.strip()
    m = re.fullmatch(r"```(?:markdown|md)?\n(.*)\n```", text, re.S)
    return (m.group(1) if m else text).strip() + "\n"


def check(text, changed):
    """書いてよい中身か。だめなら理由の一覧。"""
    lines = text.splitlines()
    problems = []
    if not lines or lines[0].strip() not in VERDICTS:
        problems.append(f"1 行目が VERDICT: PASS|CHANGES でない: {lines[0][:80] if lines else '（空）'}")
    m = re.search(r"^## Findings\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        problems.append("## Findings が無い")
    else:
        for path in re.findall(r"([\w./@-]+\.\w+):\d+", m.group(1)):
            if path not in changed:  # job はリポのルートからのパスで担当タスクを割り出す。略した・リポ名の付いたパスは通さない
                problems.append(f"Findings のパスが差分のファイル（リポのルートからのパス）でない: {path}")
    if lines and lines[0].strip() == "VERDICT: CHANGES" and m and m.group(1).strip() in ("", "なし"):
        problems.append("CHANGES なのに Findings が無い")
    return problems


def usage_record(model, kind, usage, started, at):
    """costs.py が読む形（Claude の usage に寄せる）。thoughts は出力として数える。"""
    cached = usage.get("cachedContentTokenCount", 0)
    return {"at": at, "agent": f"factory-review-{kind}", "model": model, "started": started,
            "usage": {"input_tokens": usage.get("promptTokenCount", 0) - cached,
                      "output_tokens": usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0),
                      "cache_read_input_tokens": cached}}


def run(job_dir, kind, model, brief, workspace, api_key, endpoint=None, caller=call, now=time.time):
    """レビューを書く。書いたファイルのパスを返す。だめなら ReviewError（何も書かない。使用量だけは残す）。"""
    if kind not in KINDS:
        raise ReviewError(f"{kind} は Gemini では動かさない（{', '.join(KINDS)} だけ。ツールが要る）")
    job = json.loads((job_dir / "job.json").read_text())
    agent_def = _strip_frontmatter((workspace / ".claude" / "agents" / f"factory-review-{kind}.md").read_text())
    head, tail, changed = materials(job_dir, job, kind, brief, workspace)
    text = prompt(agent_def, brief, kind, head, tail)
    out_dir = job_dir / "review" / f"round-{job['review_round']}"
    out_dir.mkdir(parents=True, exist_ok=True)
    started = _iso(now())
    body, usage = caller(model, text, api_key, endpoint)
    (out_dir / f"gemini-{kind}-{int(now() * 1000)}.usage.json").write_text(
        json.dumps(usage_record(model, kind, usage, started, _iso(now())), ensure_ascii=False, indent=1) + "\n")
    body = clean(body)
    problems = check(body, changed)
    if problems:
        (out_dir / f"gemini-{kind}.rejected.md").write_text(body)
        raise ReviewError("Gemini の返事を書かない: " + " / ".join(problems)
                          + f"（返事は {out_dir / f'gemini-{kind}.rejected.md'}）")
    path = out_dir / f"review-{kind}.md"
    path.write_text(body)
    return path


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def first_line(path):
    lines = Path(path).read_text().splitlines()
    return lines[0].strip() if lines else ""


def env_key():
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
