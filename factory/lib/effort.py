"""Generic workflow validation and measurement utility. See function contracts below."""

from datetime import datetime, timezone

import timeline as T

ENDED = {"done", "abandoned"}
NONE_KEY = "（要件なし）"


def parse(at):
    return datetime.fromisoformat(at.replace("Z", "+00:00")) if at else None


def month_range(month):
    """'YYYY-MM' → (月初, 翌月初)。UTC で区切る（job の時刻が UTC のため）。"""
    y, m = (int(x) for x in month.split("-"))
    start = datetime(y, m, 1, tzinfo=timezone.utc)
    end = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=timezone.utc)
    return start, end


def requirements_of(job):
    """job が実装する要件のチケット（job.json の requirement。無ければ ticket-tree の implements）。"""
    impl = list(((job.get("requirement") or {}).get("implements") or {}))
    if impl:
        return impl
    found = []
    for rec in (job.get("jira") or {}).values():
        for k in (rec or {}).get("implements") or []:
            if k not in found:
                found.append(k)
    return found


def job_seconds(job, start, end, now):
    """[start, end) のうち、job が工程（done・取り下げの前）にいた秒数の、工程ごとの合計。"""
    out = {}
    for s in T.build_steps(job):
        if s["stage"] in ENDED:
            continue
        a, b = parse(s["start"]), parse(s.get("end")) or now
        if not a:
            continue
        a, b = max(a, start), min(b, end)
        if b > a:
            out[s["stage"]] = out.get(s["stage"], 0) + (b - a).total_seconds()
    return out


def month_effort(jobs, month, now=None):
    """jobs は job.json の dict の並び。{"month", "total_sec", "rows": [{requirement, sec, share, jobs, stages, asset}]}。
    要件を複数実装する job は等分する。練習の job は数えない。"""
    now = now or datetime.now(timezone.utc)
    start, end = month_range(month)
    rows = {}
    for job in jobs:
        if job.get("practice"):
            continue
        by_stage = job_seconds(job, start, end, now)
        total = sum(by_stage.values())
        if not total:
            continue
        keys = requirements_of(job) or [NONE_KEY]
        impl = (job.get("requirement") or {}).get("implements") or {}
        for k in keys:
            row = rows.setdefault(k, {"requirement": k, "sec": 0.0, "jobs": [], "stages": {}, "asset": None})
            row["sec"] += total / len(keys)
            row["jobs"].append(job.get("id"))
            for stage, sec in by_stage.items():
                row["stages"][stage] = row["stages"].get(stage, 0) + sec / len(keys)
            if k in impl:
                row["asset"] = impl[k].get("judgment") or row["asset"]
    grand = sum(r["sec"] for r in rows.values())
    out = sorted(rows.values(), key=lambda r: (r["requirement"] == NONE_KEY, -r["sec"]))
    for r in out:
        r["share"] = round(r["sec"] / grand, 3) if grand else 0
    return {"month": month, "total_sec": grand, "rows": out}
