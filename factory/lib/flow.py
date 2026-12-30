"""job の画面（ダッシュボードの #job/<job>）の中身。工程の流れ・周回・進み具合・計画と実績・判断に要ること。

形: 工程（実装 → 統合 → 受入 → レビュー → 承認）と、その中で動くもの（タスク・レビュアー・敵役）を「項目」にし、
項目ごとに周回（rounds）を持つ。レビューや人の指摘で実装に戻ると、やり直した項目だけ周回が増える。
人の判断待ちをはさんで同じ工程に戻っただけなら、同じ周回の続きとして数え、待った時間を waits に分ける。

計画値: 設計の大きさ（受け入れ条件の数・plan の長さ）が近い、その job より前に終わったタスクの中央値。
job フォルダの .flow-plan.json に 1 回だけ書き、あとから変えない。job が始まってから時間がたって書いたもの
（この仕組みの前の job など）は late を true にし、画面で「推定」と出す。材料はその job の created より前の記録だけなので、
いつ計算しても先の記録は混ざらない。

見込み: 今の時刻 ＋ 残り。タスクは、通過したチェックポイントから終わりまでの中央値で残りを出し直す。
答えを待っている間は出さない。履歴の文言は factory/bin/job の log() が書くもの（stall.py・timeline.py と同じ）。
"""

import functools
import json
import math
import os
import re
import statistics
import threading
from pathlib import Path

import agent_log as A
import interventions as I
import timeline as T

STAGES = ("building", "integrating", "accepting", "reviewing", "approving")
LABELS = I.STAGE_LABELS
TASK_MOVE = re.compile(r"^task (\S+): (\S+) → ([a-z]+)(?:（round (\d+)）)?")
TASK_BLOCKED = re.compile(r"^task \S+: \S+ → blocked")
CHECKPOINTS = (("edit", "書き始めた"), ("commit", "最初のコミット"), ("report", "報告を書いた"), ("pass", "テストを通った"))
REVIEWER_LABELS = {"code": "コード", "security": "セキュリティ", "comments": "コメント", "ux": "使い勝手", "adversarial": "敵役の検証"}
ANGLE_LABELS = {"access": "権限", "input": "入力", "state": "状態", "money": "お金", "concurrency": "同時実行"}
FINISHED = ("done", "abandoned")
PLAN_FILE = ".flow-plan.json"
PLAN_VERSION = 1
LATE_SEC = 600        # job を作ってからこれより遅く書いた計画は「推定」
NEAR = 9              # 計画値に使う、設計の大きさが近いタスクの数
MIN_SAMPLES = 5       # これより少なければ計画値を出さない
RECENT = 60           # 工程の計画値に使う、直近の記録の数
SHOW_DELAY_SEC = 30   # 遅れの内訳に出す下限


# ---- 時刻と工程の周回 --------------------------------------------------------

def _runs(job, now):
    """工程ごとの周回 {stage: [{stage, n, start, end, waits, note, from}]}。end が None なら進行中。"""
    runs = {s: [] for s in STAGES}
    last, wait, order = None, None, []
    resumed = {A.epoch(h["at"]) for h in job.get("history", []) if h.get("event", "").startswith("needs-human → ")}
    for s in T.build_steps(job):
        start, end = A.epoch(s["start"]), A.epoch(s.get("end"))
        if s["stage"] == "needs-human":
            wait = [start, end]
            continue
        if wait is None and start in resumed and last and last["stage"] in runs and last["stage"] != s["stage"]:
            last["waits"].append([_blocked_at(job, last["start"], start), start])  # タスクの blocked で止まり、別の工程へ進んだ・取りやめた
        if s["stage"] not in runs:
            last, wait = {"stage": s["stage"]}, None
            continue
        if last and last["stage"] == s["stage"]:
            # 判断待ちをはさんだ続き。タスクの blocked で入った判断待ちは工程の移りとして残らないので、blocked の時刻から数える
            last["waits"].append(wait or [_blocked_at(job, last["start"], start), start])
            last["end"] = end
        else:
            last = {"stage": s["stage"], "n": len(runs[s["stage"]]) + 1, "start": start, "end": end, "waits": [],
                    "note": s["note_in"], "from": "needs-human" if wait else last["stage"] if last else None}
            runs[s["stage"]].append(last)
            order.append(last)
        wait = None
    if wait is None and job.get("stage") == "needs-human" and last and last["stage"] in runs:  # タスクの blocked で入った、今の判断待ち
        at = A.epoch((job.get("needs_human") or {}).get("at")) or _blocked_at(job, last["start"], now)
        wait = [max(at, last["start"]), None]
    if wait and wait[1] is None and last and last["stage"] in runs:  # 今、判断待ち。止まった工程の続きとして待ちに数える
        last["waits"].append([wait[0], None])
        last["end"], last["held"] = None, True
    first = runs["building"][0] if runs["building"] else None
    builds = [A.epoch(h["at"]) for h in job.get("history", []) if re.match(r"^task \S+: queued → build", h.get("event", ""))]
    if first and builds:
        first["start"] = max(first["start"], min(builds))  # job を作ってから起動するまでは、実装の時間に数えない
    for i, r in enumerate(order):
        r["order"] = i
        r["sec"] = max(0, (r["end"] or now) - r["start"])
        r["waited"] = sum((e or now) - s for s, e in r["waits"])
    return runs, order


def _blocked_at(job, start, until):
    ats = [A.epoch(h["at"]) for h in job.get("history", []) if TASK_BLOCKED.match(h.get("event", ""))]
    return max((t for t in ats if start <= t <= until), default=until)


def _task_runs(job, runs, now):
    """タスクの周回 {tid: [{n, start, end, state, builds, gates, fails, blocked, run}]}。実装の周回の中で動いた分を 1 つにする。"""
    out = {tid: [] for tid in job.get("tasks", {})}
    moves = []
    for h in job.get("history", []):
        m = TASK_MOVE.match(h.get("event", ""))
        if m and m.group(1) in out:
            moves.append((A.epoch(h["at"]), m.group(1), m.group(2), m.group(3), m.group(4)))
    for run in runs["building"]:
        for tid, rounds in out.items():
            cur = None
            for at, t, src, dst, rnd in moves:
                if t != tid or at < run["start"] - 1 or run["end"] is not None and at > run["end"] + 1:
                    continue
                if dst == "build":
                    if cur is None:
                        cur = {"n": len(rounds) + 1, "start": at, "end": None, "builds": [], "gates": [], "fails": 0,
                               "blocked": 0, "run": run, "state": "run"}
                        rounds.append(cur)
                    _close(cur, at)
                    cur["builds"].append([at, None])
                    cur["round"], cur["state"], cur["end"] = rnd or cur.get("round"), "run", None
                    if src == "gate":
                        cur["fails"] += 1
                elif cur is None:
                    continue
                elif dst == "gate":
                    _close(cur, at)
                    cur["gates"].append([at, None, cur.get("round")])
                elif dst == "done":
                    _close(cur, at)
                    cur["end"], cur["state"] = at, "done"
                elif dst == "blocked":
                    _close(cur, at)
                    cur["blocked"] += 1
                    cur["state"] = "blocked"
                elif dst == "rework":
                    _close(cur, at)
                    cur["state"] = "wait"
            if cur and cur["state"] != "done" and run["end"] is not None:
                cur["end"] = run["end"]
                _close(cur, run["end"])
                if cur["state"] == "run":
                    cur["state"] = "stopped"  # 取りやめなどで、終わる前に工程が閉じた
    for rounds in out.values():
        for r in rounds:
            r["sec"] = max(0, (r["end"] or now) - r["start"])
            r["waited"] = sum(max(0, min(e or now, r["end"] or now) - max(s, r["start"])) for s, e in r["run"]["waits"])
    return out


def _close(cur, at):
    for seg in (cur["builds"][-1:] + cur["gates"][-1:]):
        if seg[1] is None:
            seg[1] = at


def _within(times, start, end):
    return [t for t in times if t >= start - 1 and (end is None or t <= end + 1)]


def _agents(digests, start, end, agent, task=None, angle=None):
    """期間の中で動いたエージェント [{path, start, end, d}]。同じ builder を再開するので、期間で切る。"""
    out = []
    for d in digests:
        if d["agent"] != agent or task is not None and d["task"] != task or d["angle"] != angle:
            continue
        ts = _within(d["times"], start, end)
        if ts:
            out.append({"path": d["path"], "start": ts[0], "end": ts[-1], "d": d})
    return sorted(out, key=lambda a: a["start"])


def _checkpoints(r, digests, tid):
    """チェックポイント → 周回の始まりからの秒。まだのもの・記録が無いものは入れない。"""
    out = {}
    end = r["end"]
    for a in _agents(digests, r["start"], end, "factory-builder", tid):
        for key, name in (("edit", "edits"), ("commit", "commits"), ("report", "reports")):
            ts = _within(a["d"][name], r["start"], end)
            if ts:
                out[key] = min(out.get(key, math.inf), max(0, ts[0] - r["start"]))
    if r["state"] == "done":
        out["pass"] = r["end"] - r["start"]
    return out


# ---- 過去の記録と計画値 -------------------------------------------------------

_facts = {}  # job フォルダ → (印, 記録)
_facts_lock = threading.Lock()


@functools.lru_cache(maxsize=None)
def _real(path):
    """チケットのフォルダは別のチケットからの symlink のことがあるので、実体のパスでそろえる。"""
    return os.path.realpath(path)


def _by_job(digests):
    out = {}
    for d in digests:
        out.setdefault(_real(d["job_dir"]), []).append(d)
    return out


def _facts_of(jd, digests):
    """終わった周回の記録 {stages: [...], tasks: [...]}。job.json とエージェントの記録が変わらなければ使い回す。"""
    try:
        st = (jd / "job.json").stat()
    except OSError:
        return None
    sig = (st.st_mtime_ns, st.st_size, len(digests), sum(len(d["times"]) for d in digests))
    with _facts_lock:
        hit = _facts.get(jd)
    if hit and hit[0] == sig:
        return hit[1]
    try:
        job = I.normalized(json.loads((jd / "job.json").read_text()))
        runs, order = _runs(job, 0)
        tasks = _task_runs(job, runs, 0)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    facts = {"stages": [], "tasks": []}
    for r in order:
        if r["end"] and not r.get("held"):
            facts["stages"].append({"stage": r["stage"], "first": r["n"] == 1, "sec": max(1, r["sec"] - r["waited"]), "end": r["end"],
                                    "product": job.get("product")})
    for tid, rounds in tasks.items():
        size = _size(jd, job, tid)
        for r in rounds:
            if r["state"] == "done":
                net = max(1, r["sec"] - r["waited"])
                cps = {k: min(v, net) for k, v in _checkpoints(r, digests, tid).items()}
                cps["pass"] = net
                facts["tasks"].append({**size, "first": r["n"] == 1, "sec": net, "end": r["end"], "cps": cps})
    with _facts_lock:
        _facts[jd] = (sig, facts)
    return facts


def _size(jd, job, tid):
    t = job["tasks"][tid]
    text = ""
    for v in sorted(jd.glob("spec-v*")):  # 最初の版。計画は始めたときの設計で立てる
        p = v / str(t.get("plan") or "")
        if p.is_file():
            text = T.read(p)
            break
    return {"ac": len(t.get("ac") or []), "plan": len(text), "repo": t.get("repo")}


def _median(xs):
    return round(statistics.median(xs)) if xs else None


def _near(size, samples):
    def far(s):
        return (abs(math.log(1 + s["ac"]) - math.log(1 + size["ac"])) + abs(math.log(1 + s["plan"]) - math.log(1 + size["plan"]))
                + (0.3 if s["repo"] != size["repo"] else 0))
    return sorted(samples, key=far)[:NEAR]


def _task_plan(size, samples):
    near = _near(size, samples)
    if len(near) < MIN_SAMPLES:
        return None
    secs = sorted(s["sec"] for s in near)
    cps, floor = {}, 0
    for key, _ in CHECKPOINTS:
        v = _median([s["cps"][key] for s in near if key in s["cps"]])
        if v is not None:
            floor = max(floor, v)  # 中央値を別々に取るので、順番が入れ替わらないようにそろえる
            cps[key] = floor
    total = cps["pass"]
    # 通過したあとの残り。チェックポイントごとに「そこから終わりまで」の中央値
    rest = {k: _median([s["cps"]["pass"] - s["cps"][k] for s in near if k in s["cps"]]) for k in ("edit", "commit", "report")}
    return {"cps": cps, "sec": total, "low": secs[len(secs) // 4], "high": secs[(3 * len(secs)) // 4],
            "rest": {k: v for k, v in rest.items() if v is not None}, "n": len(near)}


def _stage_plan(stage, first, product, samples):
    xs = [s for s in samples if s["stage"] == stage and s["first"] == first]
    own = [s for s in xs if s["product"] == product]
    xs = own if len(own) >= MIN_SAMPLES else xs
    xs = sorted(xs, key=lambda s: s["end"])[-RECENT:]
    return _median([s["sec"] for s in xs]) if len(xs) >= MIN_SAMPLES else None


def make_plan(job, jd, all_dirs, by_job, now):
    """job の計画値。job を作る前に終わった記録だけから出す。"""
    created = A.epoch(job.get("created")) or now
    stages, tasks = [], []
    for other in all_dirs:
        if _real(other) == _real(jd):
            continue
        facts = _facts_of(Path(other), by_job.get(_real(other), []))
        if facts:
            stages += [s for s in facts["stages"] if s["end"] <= created]
            tasks += [s for s in facts["tasks"] if s["end"] <= created]
    product = job.get("product")
    again = [s["sec"] for s in sorted((s for s in tasks if not s["first"]), key=lambda s: s["end"])[-RECENT:]]
    return {"version": PLAN_VERSION, "at": round(now), "late": now - created > LATE_SEC,
            "stages": {s: _stage_plan(s, True, product, stages) for s in STAGES if s != "building"},
            "again": {**{s: _stage_plan(s, False, product, stages) for s in STAGES if s != "building"},
                      "task": _median(again) if len(again) >= MIN_SAMPLES else None},
            "tasks": {tid: _task_plan(_size(jd, job, tid), [s for s in tasks if s["first"]]) for tid in job.get("tasks", {})}}


def plan_of(job, jd, all_dirs, now, digests=None):
    """保存した計画値。無ければ作って job フォルダに書く（書けなくても画面には出す）。"""
    path = Path(jd) / PLAN_FILE
    try:
        plan = json.loads(path.read_text())
        if plan.get("version") == PLAN_VERSION:
            return plan
    except (OSError, ValueError, AttributeError):
        pass
    plan = make_plan(job, Path(jd), all_dirs, _by_job(A.digests() if digests is None else digests), now)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}")
    try:
        tmp.write_text(json.dumps(plan, ensure_ascii=False))
        tmp.replace(path)
    except OSError:
        pass
    return plan


# ---- 残りの見込み ------------------------------------------------------------

def _task_left(plan, cps, elapsed):
    """タスクの残り {sec, low, high}。最初のコミットまでは当たりにくいので、幅（low・high）で出す。"""
    if not plan:
        return None
    for key in ("report", "commit", "edit"):
        if key in cps and key in plan["rest"]:
            left = max(0, plan["rest"][key] - (elapsed - cps[key]))
            break
    else:
        left = max(0, plan["sec"] - elapsed)
    out = {"sec": left}
    if "commit" not in cps and "report" not in cps:
        out.update(low=max(0, plan["low"] - elapsed), high=max(0, plan["high"] - elapsed))
    return out


def _percent(elapsed, left):
    if left is None:
        return None
    return min(95, round(100 * elapsed / max(1, elapsed + left)))


def _critical(tasks, secs):
    """依存の順に並べたときの、いちばん長い道の秒。"""
    done = {}

    def end(tid, seen=()):
        if tid in done:
            return done[tid]
        if tid in seen:
            return 0
        before = [end(d, (*seen, tid)) for d in tasks[tid].get("deps") or [] if d in tasks]
        done[tid] = max(before, default=0) + secs.get(tid, 0)
        return done[tid]

    return max((end(t) for t in tasks), default=0)


# ---- 項目 -------------------------------------------------------------------

def _review_label(agent):
    return REVIEWER_LABELS.get(agent, agent)


def _verdict(jd, rel):
    """報告の 1 行目 → (画面の言葉, 色)。"""
    v = T.verdict_of(jd / rel) if rel else ""
    if not v:
        return "", ""
    if re.search(r"FAIL|BLOCKED", v):
        return "FAIL" if "FAIL" in v else "止まった", "stop"
    if re.search(r"CHANGES|\bNG\b", v):
        return "指摘あり", "stop"
    if "ESCALATE" in v:
        return "人に確認", "warn"
    if re.search(r"PASS|APPROVE|READY", v):
        return "PASS", "good"
    if v.startswith("# 敵役"):  # 判定の行は無い。本物かは検証役が確かめるので、指摘があっても赤にしない
        n = T.findings_count(T.read(jd / rel))
        return f"指摘 {n}", "warn" if n else "good"
    return "", ""


def _points(jd, rel, heading, limit=5):
    return [_plain(b) for b in T.bullets(T.section(T.read(jd / rel), heading))][:limit] if rel else []


def _plain(text, limit=160):
    text = " ".join(re.sub(r"[`*]", "", text).split())
    cut = text.find("。")
    text = text[:cut + 1] if 0 < cut < limit else text
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _cause(job, jd, runs, run):
    """実装をやり直したきっかけ。"""
    note, src = run["note"] or "", run["from"]
    if src == "reviewing" and runs["reviewing"]:
        before = [r for r in runs["reviewing"] if r["order"] < run["order"]]
        found = []
        for n in _review_rounds(job, before[-1]) if before else []:
            for r in job.get("reviewers") or {}:
                rel = f"review/round-{n}/review-{r}.md"
                if _verdict(jd, rel)[1] == "stop":
                    points = _points(jd, rel, "Findings", 1)
                    found.append(f"{_review_label(r)}のレビュー" + (f": {points[0]}" if points else ""))
        return " / ".join(found) or "レビューで指摘が出た"
    line = _feedback(jd, note)
    if line:
        return line
    if note.startswith("答えで"):
        return "問いの答えが仮決定と違った"
    return {"integrating": "統合のテストが落ちた", "accepting": "受け入れテストで NG が出た", "approving": "承認の前に直しが要った",
            "human-review": "PR レビューの指摘"}.get(src, _plain(note) or "やり直し")


def _feedback(jd, note):
    """人の指摘（feedback-<k>.md）を 1 行に。PR レビューの投稿なら件数と最初の指摘。"""
    m = I.FEEDBACK.search(note or "")
    text = T.read(jd / m.group(0)) if m else ""
    if not text.strip():
        return ""
    items = re.findall(r"^### \[(\w+)\][^\n]*\n+([^\n]+)", text, re.M)
    if items:
        return f"PR レビューの指摘 {len(items)} 件: {_plain(items[0][1])}"
    body = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    return f"あなたの指摘: {_plain(re.sub(r'^[-*] ', '', body[0]))}" if body else ""


def _review_rounds(job, run, now=None):
    """レビューの周回の間に動いた review の round 番号（新しい順）。"""
    out = set()
    for key, at in (job.get("agents_started") or {}).items():
        t = A.epoch(at)
        if "@" in key and t and run["start"] - 1 <= t and (run["end"] is None or t <= run["end"] + 1):
            out.add(int(key.split("@")[1]))
    return sorted(out, reverse=True)


class _Builder:
    def __init__(self, job, jd, plan, digests, now, screen, light, prior):
        self.job, self.jd, self.plan, self.now = job, Path(jd), plan, now
        self.digests = [d for d in digests if _real(d["job_dir"]) == _real(jd)]
        self.screen, self.light, self.prior = screen, light, prior
        self.runs, self.order = _runs(job, now)
        self.tasks = _task_runs(job, self.runs, now)
        self.items = {}
        self.live = job.get("stage") in STAGES
        # 取りやめたときに途中だった工程（PR レビューまで進んでいれば無い）
        self.cut = self.order[-1]["stage"] if self.order and not any(h.get("event", "").startswith("human-review → abandoned") for h in job.get("history", [])) else None

    # -- 共通
    def agent_state(self, run, agents, reported):
        """そのエージェントが今も動いているか。報告を書いたか、工程が終わっていれば終わり。"""
        return "run" if run["end"] is None and not run.get("held") and self.live and not reported and agents else "done"

    def typical(self, agent, angle):
        return self.prior.get((agent, angle))

    def round(self, n, start, end, **kw):
        sec = None if start is None else max(0, (end or self.now) - start)
        return {"n": n, "start": start, "end": end, "sec": sec, "plan": None, "state": "done", "verdict": "", "tone": "", "cause": "",
                "waited": 0, "why": [], "rows": [], "parts": [], "points": [], "files": [], "logs": [], "left": None, **kw}

    def files(self, *rels):
        return [{"path": r, "label": label} for r, label in rels if r and (self.jd / r).is_file()]

    # -- 実装
    def building(self):
        tasks = self.job.get("tasks", {})
        single = len(tasks) == 1
        for tid in tasks:
            self.items[f"task:{tid}"] = self.task_item(tid)
        runs = []
        for run in self.runs["building"]:
            worked = {tid: next((x for x in self.items[f"task:{tid}"]["rounds"] if x["_run"] is run), None) for tid in tasks}
            plan = self.building_plan() if run["n"] == 1 else None
            r = self.round(run["n"], run["start"], run["end"], plan=plan, waited=run["waited"], state="run" if run["end"] is None else "done",
                           cause="" if run["n"] == 1 else _cause(self.job, self.jd, self.runs, run))
            if run["end"] is None:
                r["left"] = self.building_left()
            if single:
                own = next(iter(worked.values()))
                if own:
                    r.update({k: own[k] for k in ("head", "rows", "why", "points", "files", "logs", "verdict", "tone")})
            else:
                r["head"] = "タスク"
                for tid, x in worked.items():
                    if x:
                        r["rows"].append({"n": tid, "plan": x["plan"], "sec": x["sec"], "state": x["state"], "item": f"task:{tid}"})
                    elif run["n"] > 1:
                        r["rows"].append({"n": tid, "plan": None, "sec": None, "state": "carried", "item": f"task:{tid}"})
                    else:
                        r["rows"].append({"n": tid, "plan": (self.plan["tasks"].get(tid) or {}).get("sec"), "sec": None, "state": "wait",
                                          "item": f"task:{tid}"})
                r["rows"].append({"n": "工程全体", "plan": plan, "sec": r["sec"], "state": r["state"], "total": True})
            r["why"] = r["why"] or self.wait_note(run)
            runs.append(r)
        return self.item("building", runs, tree=None if single else self.task_tree(tasks))

    def wait_note(self, run):
        return [f"答えを待った {_dur(run['waited'])} を含む"] if run["waited"] >= 30 else []

    def building_plan(self):
        secs = {tid: (self.plan["tasks"].get(tid) or {}).get("sec") for tid in self.job["tasks"]}
        return _critical(self.job["tasks"], secs) if secs and all(secs.values()) else None

    def building_left(self):
        """実装の残り。終わったタスクは 0、動いているものは残り、待ちは計画（やり直しなら、やり直しの中央値）。"""
        secs = {}
        for tid, t in self.job["tasks"].items():
            item = self.items[f"task:{tid}"]
            cur = item["rounds"][-1] if item["rounds"] else None
            if t.get("stage") == "done":
                secs[tid] = 0
            elif cur and cur["state"] == "run":
                secs[tid] = (cur["left"] or {}).get("sec")
            elif cur:
                secs[tid] = self.plan["again"].get("task")
            else:
                secs[tid] = (self.plan["tasks"].get(tid) or {}).get("sec")
        return {"sec": _critical(self.job["tasks"], secs)} if all(v is not None for v in secs.values()) else None

    def task_item(self, tid):
        t = self.job["tasks"][tid]
        plan = self.plan["tasks"].get(tid)
        rounds = []
        for x in self.tasks[tid]:
            first = x["n"] == 1
            cps = _checkpoints(x, self.digests, tid)
            r = self.round(x["n"], x["start"], x["end"], plan=plan["sec"] if plan and first else None, waited=x["waited"], state=x["state"], _run=x["run"],
                           head="チェックポイント", cause="" if first else _cause(self.job, self.jd, self.runs, x["run"]))
            if x["state"] == "run":
                r["left"] = _task_left(plan, cps, x["sec"] - x["waited"]) if first else \
                    {"sec": max(0, self.plan["again"]["task"] - (x["sec"] - x["waited"]))} if self.plan["again"].get("task") else None
            for key, label in CHECKPOINTS:
                if first or key in ("report", "pass"):
                    r["rows"].append({"n": label, "plan": plan["cps"].get(key) if plan and first else None, "sec": cps.get(key),
                                      "state": "done" if key in cps else "wait" if x["state"] != "done" else "none"})
            if x["fails"]:
                r["why"].append(f"テストが {x['fails']} 回落ちて直した")
            if x["blocked"]:
                r["why"].append("途中で止まり、答えを待った" if x["waited"] else "途中で止まった")
            r["why"] += self.wait_note(x)
            latest = x is self.tasks[tid][-1]
            build = f"tasks/{tid}/build.md"
            if latest:
                r["points"] = _points(self.jd, build, "Summary")
                r["files"] = self.files((build, "builder の報告"))
            agents = _agents(self.digests, x["start"], x["end"], "factory-builder", tid)
            if agents:
                r["logs"].append(self.agent_log("build", "実装", agents, x["start"], x["end"], x["state"] == "run" and x["builds"][-1][1] is None))
            for i, (_, end, k) in enumerate(x["gates"]):
                rel = f"tasks/{tid}/round-{k}/checks"
                verdict, tone = _verdict(self.jd, f"{rel}.md")
                running = end is None and x["state"] == "run"
                r["logs"].append({"key": f"gate{i}", "label": "テスト" + (f" {verdict}" if verdict else ""), "live": running, "_file": f"{rel}.log"})
                r["verdict"], r["tone"] = verdict, tone
                if latest and i == len(x["gates"]) - 1:
                    r["files"] += self.files((f"{rel}.md", "テストの結果"))
            if x["state"] != "done":
                r["verdict"], r["tone"] = ("止まった", "stop") if x["state"] == "blocked" else ("", "")
            rounds.append(r)
        state = {"queued": "wait", "rework": "wait", "done": "done", "blocked": "blocked"}.get(t.get("stage"), "run")
        if self.job.get("stage") in FINISHED and state in ("run", "blocked"):
            state = "stopped"
        note = ""
        if rounds and rounds[-1]["_run"] is not self.runs["building"][-1]:
            note = f"{len(self.runs['building'])} 周目は変更が無く、この結果を引き継いだ"
        return {"id": f"task:{tid}", "label": tid, "sub": f"実装 · {t.get('repo')} · 受け入れ条件 {len(t.get('ac') or [])} 件",
                "plan": plan["sec"] if plan else None, "state": state, "rounds": rounds, "note": note, "stage": "building"}

    def task_tree(self, tasks):
        """依存でつながるタスクを 1 本の列にし、列どうしは同時に動くものとして並べる。"""
        group = {t: t for t in tasks}

        def root(t):
            while group[t] != t:
                t = group[t]
            return t

        for tid, t in tasks.items():
            for d in t.get("deps") or []:
                if d in tasks:
                    group[root(tid)] = root(d)
        lanes = []
        for g in dict.fromkeys(root(t) for t in tasks):
            left, seq, done = [t for t in tasks if root(t) == g], [], set()
            repos = {tasks[t].get("repo") for t in left}
            while left:
                ready = [t for t in left if all(d in done or d not in tasks for d in tasks[t].get("deps") or [])] or left[:1]
                if seq:
                    seq.append({"join": "できたら" if len(seq[-1].get("par", [1])) == 1 else f"{len(seq[-1]['par'])} つできたら"})
                seq.append({"item": f"task:{ready[0]}"} if len(ready) == 1 else {"par": [{"item": f"task:{t}"} for t in ready]})
                done |= set(ready)
                left = [t for t in left if t not in done]
            lanes.append({"group": "・".join(sorted(str(r) for r in repos)), "seq": seq})
        return [{"par": lanes}] if len(lanes) > 1 else lanes

    def agent_log(self, key, label, agents, start, end, live):
        return {"key": key, "label": label, "live": live, "_paths": [a["path"] for a in agents], "_start": start, "_end": end}

    # -- 統合・受入・承認
    def integrating(self):
        rounds = []
        for run in self.runs["integrating"]:
            m = T.INTEGRATION.search(run["note"] or "")
            rel = f"integration/round-{m.group(1) if m else run['n']}/checks"
            r = self.stage_round(run, f"{rel}.md")
            r["logs"] = [{"key": "gate", "label": "取り込みとテスト", "live": r["state"] == "run", "_file": f"{rel}.log"}]
            r["files"] = self.files((f"{rel}.md", "統合の結果"))
            rounds.append(r)
        return self.item("integrating", rounds)

    def stage_round(self, run, rel):
        plan = self.plan["stages"].get(run["stage"]) if run["n"] == 1 else None
        verdict, tone = _verdict(self.jd, rel) if run["end"] is not None else ("", "")
        r = self.round(run["n"], run["start"], run["end"], plan=plan, waited=run["waited"], state="run" if run["end"] is None else "done",
                       verdict=verdict, tone=tone,
                       head="工程", cause="" if run["n"] == 1 else "実装が変わった", why=self.wait_note(run))
        r["rows"] = [{"n": "工程全体", "plan": plan, "sec": r["sec"], "state": r["state"], "total": True}]
        if run["end"] is None:
            usual = plan or self.plan["again"].get(run["stage"]) or self.plan["stages"].get(run["stage"])
            r["left"] = {"sec": max(0, usual - (r["sec"] - run["waited"]))} if usual else None
        return r

    def accepting(self):
        rounds = []
        hist = [(A.epoch(h["at"]), h.get("event", "")) for h in self.job.get("history", [])]
        for run in self.runs["accepting"]:
            evs = [(t, e) for t, e in hist if run["start"] - 1 <= t and (run["end"] is None or t <= run["end"] + 1)]
            first = lambda head: next((t for t, e in evs if e.startswith(head)), None)  # noqa: E731
            start = next((T.ACCEPT_START.match(e).group(1) for _, e in evs if T.ACCEPT_START.match(e)), None)
            rel = f"acceptance/round-{start}/result.md" if start else ""
            r = self.stage_round(run, rel)
            r["files"] = self.files((rel, "受け入れテストの結果"))
            r["points"] = _points(self.jd, rel, "Summary")
            r["parts_head"] = "中で動いたもの"
            up, test, shots = first("env up"), first("accept-start"), first("shots-start")
            for key, label, begin, agent, until in (("env", "画面を起動", run["start"], None, up),
                                                    ("runner", "受け入れテスト", test, "acceptance-runner", None),
                                                    ("shots", "PR に載せる画面の撮影", shots, "factory-pr-shots", None)):
                if begin is None or key == "env" and up is None and test is not None:
                    continue
                agents = _agents(self.digests, begin, run["end"], agent) if agent else []
                running = run["end"] is None and (key == "env" and up is None or bool(agent) and not (key == "runner" and _verdict(self.jd, rel)[0]))
                end = until or (max(a["end"] for a in agents) if agents else run["end"])
                r["parts"].append({"n": label, "result": r["verdict"] if key == "runner" else "", "tone": r["tone"] if key == "runner" else "",
                                   "sec": max(0, (self.now if running else end or self.now) - begin), "state": "run" if running else "done"})
                if agents:
                    r["logs"].append(self.agent_log(key, label, agents, begin, run["end"], running))
            rounds.append(r)
        item = self.item("accepting", rounds)
        if rounds and len(rounds) < len(self.runs["building"]) and rounds[-1]["end"] and \
                any(r["order"] > self.runs["accepting"][-1]["order"] for r in self.runs["reviewing"]):
            item["note"] = f"{len(self.runs['building'])} 周目は画面のタスクに変更が無く、この結果を引き継いだ"
        return item

    def approving(self):
        rounds = []
        for run in self.runs["approving"]:
            ns = [int(k.split("@")[1]) for k, at in (self.job.get("agents_started") or {}).items()
                  if k.startswith("approve@") and run["start"] - 1 <= (A.epoch(at) or 0) <= (run["end"] or self.now) + 1]
            rel = f"approve/round-{max(ns)}/decision.md" if ns else ""
            r = self.stage_round(run, rel)
            agents = _agents(self.digests, run["start"], run["end"], "factory-approver")
            if agents:
                r["logs"].append(self.agent_log("approve", "承認", agents, run["start"], run["end"], r["state"] == "run"))
            r["points"] = _points(self.jd, rel, "人に確かめること") or _points(self.jd, rel, "Summary")
            r["files"] = self.files((rel, "承認の判断"))
            rounds.append(r)
        return self.item("approving", rounds)

    # -- レビュー
    def reviewing(self):
        reviewers = list(self.job.get("reviewers") or {})
        angles = list(self.job.get("attackers") or []) if "adversarial" in reviewers else []
        nodes = [(f"review:{r}", _review_label(r), f"factory-review-{r}", None, r) for r in reviewers]
        nodes += [(f"attack:{a}", f"敵役: {ANGLE_LABELS.get(a, a)}", "factory-review-adversarial", a, None) for a in angles]
        for iid, label, *_ in nodes:
            self.items[iid] = {"id": iid, "label": label, "sub": "レビュー", "plan": None, "state": "wait", "rounds": [], "note": "", "stage": "reviewing"}
        rounds = []
        for run in self.runs["reviewing"]:
            ns = _review_rounds(self.job, run)
            r = self.stage_round(run, "")
            r["parts_head"] = "レビュアー"
            states = []
            for iid, label, agent, angle, kind in nodes:
                x = self.review_node(run, ns, label, agent, angle, kind)
                item = self.items[iid]
                if x is None:
                    carried = run["n"] > 1 and bool(item["rounds"])
                    waiting = run["end"] is None and not carried
                    if carried or waiting:
                        r["parts"].append({"n": label, "result": "引き継ぎ" if carried else "待ち", "tone": "", "sec": None,
                                           "state": "carried" if carried else "wait", "item": iid})
                    if carried:
                        item["note"] = f"レビュー {run['n']} 周目は変更が無く、この結果を引き継いだ"
                    elif waiting:
                        item["state"] = "wait"
                    continue
                x["n"] = len(item["rounds"]) + 1
                x["cause"] = "" if x["n"] == 1 else "実装が変わった"
                item["rounds"].append(x)
                item["note"], item["state"] = "", x["state"]
                states.append((x["verdict"], x["tone"], kind))
                r["parts"].append({"n": label, "result": x["verdict"], "tone": x["tone"], "sec": x["sec"], "state": x["state"], "item": iid})
            if run["end"] is not None:
                r["verdict"], r["tone"] = ("指摘あり", "stop") if any(t == "stop" and k for _, t, k in states) else ("PASS", "good") if states else ("", "")
            rounds.append(r)
        plain = [{"item": f"review:{r}"} for r in reviewers if r != "adversarial"]
        if angles:
            plain.append({"group": "敵役", "seq": [{"par": [{"item": f"attack:{a}"} for a in angles]} if len(angles) > 1 else {"item": f"attack:{angles[0]}"},
                                                  {"join": f"{len(angles)} 本そろったら" if len(angles) > 1 else "終わったら"},
                                                  {"item": "review:adversarial"}]})
        elif "adversarial" in reviewers:
            plain.append({"item": "review:adversarial"})
        return self.item("reviewing", rounds, tree=[{"par": plain}] if len(plain) > 1 else plain)

    def review_node(self, run, ns, label, agent, angle, kind):
        """レビュアー 1 体の、この周回の動き。動いていなければ None（引き継ぎか、まだ）。"""
        key = f"review-{kind}" if kind else f"attack-{angle}"
        starts = [(n, A.epoch(self.job["agents_started"][f"{key}@{n}"])) for n in ns if f"{key}@{n}" in self.job.get("agents_started", {})]
        agents = _agents(self.digests, run["start"], run["end"], agent, angle=angle)
        rel = next((p for n in [n for n, _ in starts] or ns for p in [f"review/round-{n}/" + (f"{key}.md" if kind else f"adversarial/{angle}.md")]
                    if (self.jd / p).is_file()), "")
        if not agents and not starts:
            return None
        start = min([a["start"] for a in agents] or [t for _, t in starts])
        reported = bool(rel)
        state = "run" if run["end"] is None and not run.get("held") and not reported else "done"
        end = None if state == "run" else max(a["end"] for a in agents) if agents else self.written(rel, start, run["end"])
        verdict, tone = _verdict(self.jd, rel)
        r = self.round(0, start, end, state=state, verdict=verdict, tone=tone)
        if state == "run":
            usual = self.typical(agent, angle)
            r["left"] = {"sec": max(0, usual - r["sec"])} if usual else None
        r["points"] = _points(self.jd, rel, "Findings") if tone == "stop" else _points(self.jd, rel, "Summary")
        r["points_head"] = "見つかったこと" if tone == "stop" else "まとめ"
        r["files"] = self.files((rel, "レビューの報告"))
        if agents:
            r["logs"].append(self.agent_log("agent", label, agents, run["start"], run["end"], state == "run"))
        return r

    def written(self, rel, start, limit):
        """トランスクリプトの無いレビュアー（Gemini・記録が消えたもの）の終わり。報告を書いた時刻が工程の中ならそれを使う。"""
        try:
            at = round((self.jd / rel).stat().st_mtime) if rel else None
        except OSError:
            at = None
        return at if at and start <= at <= (limit or self.now) else limit

    def item(self, stage, rounds, tree=None):
        state = rounds[-1]["state"] if rounds else "wait"
        if self.job.get("stage") == "needs-human" and rounds and rounds[-1]["end"] is None:
            state = "blocked"
        elif self.job.get("stage") == "abandoned" and rounds and self.cut == stage:
            state = "stopped"
        self.items[stage] = {"id": stage, "label": LABELS.get(stage, stage), "sub": "", "plan": None, "state": state, "rounds": rounds,
                             "note": "", "stage": stage, "tree": tree}
        return self.items[stage]

    # -- まとめ
    def build(self):
        for stage in STAGES:
            getattr(self, stage)()
        self.items["building"]["plan"] = self.building_plan()
        for s in STAGES[1:]:
            self.items[s]["plan"] = self.plan["stages"].get(s)
        stages = [s for s in STAGES if self.items[s]["rounds"] or self.expected(s)]
        for item in self.items.values():
            self.finish(item)
        return stages

    def expected(self, stage):
        """まだ通っていない工程を、これから通るか。"""
        if not self.live and self.job.get("stage") != "needs-human":
            return False
        if self.light:
            return stage in ("building", "reviewing")
        return stage != "accepting" or self.screen

    def finish(self, item):
        rs = item["rounds"]
        item["sec"] = sum(r["sec"] or 0 for r in rs) if rs else None
        item["diff"] = item["sec"] - sum(r["waited"] for r in rs) - item["plan"] if rs and item["plan"] and item["state"] == "done" else None
        for r in rs:
            for row in r["rows"]:  # 答えを待った時間は遅れに数えない（計画値にも入っていない）
                if row["plan"] is not None and row["sec"] is not None and row["state"] == "done":
                    row["diff"] = row["sec"] - row["plan"] - (self.row_waited(r, row))
        cur = rs[-1] if rs else None
        item["percent"] = 0 if not rs else 100 if item["state"] == "done" else _percent(cur["sec"] - cur["waited"], (cur["left"] or {}).get("sec")) if cur["state"] == "run" else None
        item["left"] = cur["left"] if cur and cur["state"] == "run" else None
        item["verdict"], item["tone"] = (cur["verdict"], cur["tone"]) if cur and item["state"] == "done" else ("", "")

    def row_waited(self, r, row):
        if row.get("item"):
            return self.items[row["item"]]["rounds"][0]["waited"]
        return r["waited"] if row.get("total") or row["n"] == CHECKPOINTS[-1][1] else 0

    def forecast(self, stages):
        """job 全体の計画と見込み（機械が動く時間だけ。人の番と答え待ちは数えない）。"""
        plans = {s: self.items[s]["plan"] for s in stages}
        plan = sum(plans.values()) if plans and all(plans.values()) else None
        spent = sum(r["sec"] - r["waited"] for r in self.order)
        waited = sum(r["waited"] for r in self.order)
        out = {"plan": plan, "sec": spent, "waited": waited, "left": None, "start": self.order[0]["start"] if self.order else None,
               "end": self.order[-1]["end"] if self.order else None, "late": bool(self.plan.get("late")), "paused": False}
        if not self.live:
            out["paused"] = self.job.get("stage") == "needs-human"
            return out
        now = STAGES.index(self.job["stage"])
        left = (self.items[self.job["stage"]]["left"] or {}).get("sec")
        for s in stages:
            if left is None:
                break
            if STAGES.index(s) > now:
                again = bool(self.items[s]["rounds"])
                if again and s == "accepting" and not self.accept_again():
                    continue
                more = (self.plan["again"].get(s) if again else None) or self.plan["stages"].get(s)
                left = None if more is None else left + more
        out["left"] = left
        return out

    def accept_again(self):
        """画面のタスクをこの周回でやり直していれば、受入も流し直す（job の引き継ぎと同じ考え方）。"""
        run = self.runs["building"][-1]
        shown = set(self.job.get("shot_tasks") or [])
        return any(x["run"] is run for tid in shown for x in self.tasks.get(tid, []))

    def delays(self, stages):
        """遅れの内訳 [{n, sec}]。大きい順。やり直しは計画に無いので、丸ごと 1 行にまとめる。"""
        rows = []
        again = {}
        for r in self.order:
            if r["n"] > 1:
                again[r["cause_kind"]] = again.get(r["cause_kind"], 0) + r["sec"] - r["waited"]
        rows += [{"n": k, "sec": v} for k, v in again.items()]
        for s in stages:
            first, plan = self.runs[s][:1], self.items[s]["plan"]
            if first and plan and first[0]["end"]:
                rows.append({"n": f"{LABELS[s]}が長引いた", "sec": first[0]["sec"] - first[0]["waited"] - plan})
        return sorted((r for r in rows if r["sec"] >= SHOW_DELAY_SEC), key=lambda r: -r["sec"])

    def mark_causes(self):
        kind = ""
        for r in self.order:
            if r["stage"] == "building" and r["n"] > 1:
                kind = {"reviewing": "レビューで戻った", "human-review": "PR レビューで戻った", "accepting": "受け入れテストで戻った",
                        "integrating": "統合で戻った", "needs-human": "答えで直した"}.get(r["from"], "やり直した")
            r["cause_kind"] = kind or "やり直した"


def _dur(sec):
    sec = int(sec)
    if sec >= 3600:
        return f"{sec // 3600}h{sec % 3600 // 60:02d}m"
    return f"{sec // 60}m{sec % 60:02d}s" if sec >= 60 else f"{sec}s"


def typical_secs(digests):
    """エージェントの種類ごとの、1 回の動きの中央値。進み具合のバーの目安に使う。"""
    xs = {}
    for d in digests:
        if d["times"] and d["times"][-1] - d["times"][0] < 3600:
            xs.setdefault((d["agent"], d["angle"]), []).append(d["times"][-1] - d["times"][0])
    return {k: _median(v[-RECENT:]) for k, v in xs.items() if len(v) >= MIN_SAMPLES}


def build(job, jd, all_dirs, now, screen=True, light=False):
    """画面に渡す形。`_` で始まる項目は中だけで使う（ログの場所）。public() で落とす。"""
    job = I.normalized(job)
    digests = A.digests()
    plan = plan_of(job, jd, all_dirs, now, digests)
    b = _Builder(job, jd, plan, digests, now, screen, light, typical_secs(digests))
    stages = b.build()
    b.mark_causes()
    # 中に項目を並べる工程は中の項目で、並べない工程（タスクが 1 つの実装など）は工程で数える
    shown = [i for i in b.items.values() if (not i.get("tree") if i["id"] in STAGES else b.items[i["stage"]].get("tree"))]
    running = [i["id"] for i in shown if i["state"] == "run"]
    return {"id": job.get("id"), "stage": job.get("stage"), "now": now, "stages": stages, "items": b.items, "running": running,
            "forecast": b.forecast(stages), "delays": b.delays(stages)}


def public(obj):
    if isinstance(obj, dict):
        return {k: public(v) for k, v in obj.items() if not str(k).startswith("_")}
    return [public(v) for v in obj] if isinstance(obj, list) else obj


def log_lines(flow, jd, item, n, key, limit=200):
    """1 つのログ {live, lines: [{at, kind, text}], gone}。gone は、記録が消えて出せない。"""
    rounds = (flow["items"].get(item) or {}).get("rounds") or []
    r = next((x for x in rounds if x["n"] == n), None)
    log = next((x for x in (r or {}).get("logs", []) if x["key"] == key), None)
    if log is None:
        return None
    if "_file" in log:
        rows = tail(Path(jd) / log["_file"], limit)
        return {"live": log["live"], "lines": rows, "gone": False}
    rows = []
    for path in log["_paths"]:
        rows += A.lines(path, log["_start"], log["_end"], limit)
    return {"live": log["live"], "lines": sorted(rows, key=lambda x: x["at"])[-limit:], "gone": not any(Path(p).is_file() for p in log["_paths"])}


def latest_command(flow):
    """動いているエージェントの、いちばん新しいコマンド {at, kind, text}。無ければ None。"""
    best = None
    for iid in flow["running"]:
        rounds = flow["items"][iid]["rounds"]
        for log in rounds[-1]["logs"] if rounds else []:
            for path in log.get("_paths", []) if log["live"] else []:
                row = A.last_command(path)
                if row and (best is None or row["at"] > best["at"]):
                    best = row
    return best


TAIL_BYTES = 64 * 1024


def tail(path, limit):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - TAIL_BYTES))
            text = f.read().decode(errors="replace")
    except OSError:
        return []
    return [{"at": None, "kind": "out", "text": A.masked(ln)[:A.MAX_TEXT]} for ln in text.splitlines() if ln.strip()][-limit:]
