"""人の PR レビューの指摘のうち、自律のレビュー（code・security・ux・comments・adversarial）が拾えなかったもの（すり抜け）を数える。

人の指摘は、human-review → building の feedback-<k>.md から読む。形は 2 つ:
- `- [must] path:line: 本文`（pr-review のページから投稿したセルフレビューの対応）
- `## C-<id> \\`path:line\\`` の見出しと、バッジ `![must](…review-must…)` と本文（job feedback-from-review）

突き合わせる相手は、差し戻しの前の最後のレビュー round（agents_started の review-*@N）の review-*.md の `## Findings`。
同じファイル（名前）を挙げた指摘があれば「拾えた」、無ければ「すり抜け」。ファイルの無い指摘（全体のコメント）は数えない。
"""

import re
from pathlib import Path

from interventions import TRANSITION, normalized

TAGS = ("must", "imo", "nits", "ask", "next")
LINE_ITEM = re.compile(r"^\s*-\s*\[(must|imo|nits|ask|next)\]\s*(\S+?)(?::\d+)?(?::|\s)\s*(.*)$")
HEADING = re.compile(r"^##\s+C-\d+\s+`([^`]+?)(?::\d+)?`")
BADGE = re.compile(r"review-(must|imo|nits|ask|next)\b")
FEEDBACK = re.compile(r"feedback-\d+\.md")
PATHLIKE = re.compile(r"[\w.-]+\.[A-Za-z]{1,5}$")


def read(path):
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return ""


def items(text):
    """feedback の本文から、人の指摘 [{tag, path, text}] を取り出す（ファイルの無いものは除く）。"""
    out = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        m = LINE_ITEM.match(ln)
        if m and PATHLIKE.search(m.group(2)):
            out.append({"tag": m.group(1), "path": m.group(2), "text": m.group(3).strip()[:200]})
        h = HEADING.match(ln)
        if h:
            tag, body = None, []
            j = i + 1
            while j < len(lines) and not lines[j].startswith("## "):
                b = BADGE.search(lines[j])
                if b and tag is None:
                    tag = b.group(1)
                elif lines[j].strip() and not lines[j].lstrip().startswith("!["):
                    body.append(lines[j].strip())
                j += 1
            if tag and PATHLIKE.search(h.group(1)):
                out.append({"tag": tag, "path": h.group(1), "text": " ".join(body)[:200]})
            i = j
            continue
        i += 1
    return out


def findings_text(jd, n):
    """review round n の、全レビュアーの Findings の本文をつなげたもの（無ければ空）。"""
    texts = []
    for p in sorted((Path(jd) / "review" / f"round-{n}").glob("review-*.md")):
        m = re.search(r"^## Findings\s*\n(.*?)(?=^## |\Z)", read(p), re.S | re.M)
        if m:
            texts.append(m.group(1))
    return "\n".join(texts)


def last_round_before(job, at):
    rounds = [int(k.split("@")[1]) for k, t in (job.get("agents_started") or {}).items()
              if k.startswith("review-") and "@" in k and t and t <= at]
    return max(rounds) if rounds else None


def escapes_of(job, jd):
    """job の人の指摘。[{at, feedback, round, tag, path, text, caught}]（ファイルを挙げたものだけ）。"""
    job = normalized(job)
    out = []
    for h in job.get("history", []):
        m = TRANSITION.match(h.get("event", ""))
        if not m or m.group(1) != "human-review" or m.group(2) != "building":
            continue
        fb = FEEDBACK.search(m.group(3) or "")
        if not fb:
            continue
        n = last_round_before(job, h["at"])
        auto = findings_text(jd, n) if n is not None else ""
        for it in items(read(Path(jd) / fb.group(0))):
            name = it["path"].rsplit("/", 1)[-1]
            out.append({"at": h["at"], "feedback": fb.group(0), "round": n, **it, "caught": bool(name and name in auto)})
    return out


def summarize(escs):
    """{total, escaped, caught, by_tag: {tag: escaped}}"""
    escaped = [e for e in escs if not e["caught"]]
    return {"total": len(escs), "escaped": len(escaped), "caught": len(escs) - len(escaped),
            "by_tag": {t: sum(1 for e in escaped if e["tag"] == t) for t in TAGS if any(e["tag"] == t for e in escaped)}}


REPEAT_JOBS = 2


def findings(per_job):
    """すり抜けが 2 job 以上で出たら改善の種にする。per_job は [(job id, escapes)]。"""
    hit = [(jid, [e for e in escs if not e["caught"]]) for jid, escs in per_job]
    hit = [(jid, es) for jid, es in hit if es]
    if len(hit) < REPEAT_JOBS:
        return []
    total = sum(len(es) for _, es in hit)
    tags = {}
    for _, es in hit:
        for e in es:
            tags[e["tag"]] = tags.get(e["tag"], 0) + 1
    return [{
        "fp": "escape:human-review", "kind": "escape", "stage": "human-review", "count": total, "jobs": [j for j, _ in hit],
        "title": f"自律のレビューが拾えず人の PR レビューで出た指摘 {total} 件（{len(hit)} job。"
                 + "・".join(f"{t} {n}" for t, n in sorted(tags.items(), key=lambda x: -x[1])) + "）",
        "evidence": [{"job": j, "at": e["at"], "text": f"[{e['tag']}] {e['path']}: {e['text']}"} for j, es in hit for e in es],
        "hint": "繰り返す種類をルールかレビューの観点に足す",
    }]
