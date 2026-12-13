"""job をステップ（工程 × round）の並びに切り、成果物・意思決定・仮決定・コストを各ステップに結び付ける。

ステップは job の段階の移り（history の「X → Y」）で区切る。成果物は、job の記録にある時刻（問いを出した時刻・round を
始めた時刻・レビュアーを起動した時刻など）で、その時刻を含むステップに置く。時刻の分からない成果物は job 全体のもの（step なし）。
コストはサブエージェントとオーケストレーターのメッセージの時刻で振り分ける（costs.py）。job の created より前（同じフォルダで
作り直す前の試行）は prior に分け、合計とエージェントごとには入れない。

履歴の文言は factory/bin/job の log() が書くもの。文言を変えたら、ここの正規表現と tests/test_timeline.py もそろえる。
"""

import re
from pathlib import Path

import costs as C
from interventions import STAGE_LABELS, TRANSITION, first_line, normalized

LABELS = {**STAGE_LABELS, "needs-human": "人の判断待ち", "done": "完了", "abandoned": "取り下げ",
          "prior": "作り直す前の job"}
TASK_BUILD = re.compile(r"^task (\S+): \S+ → build（round (\d+)）")
TASK_BLOCKED = re.compile(r"^task (\S+): \S+ → blocked")
INTEGRATION = re.compile(r"統合 round (\d+)")
ACCEPT_START = re.compile(r"^accept-start round (\d+)")
DESIGN_ACCEPT = re.compile(r"^design-accept (\S+)")
REVIEW_PAGE = re.compile(r"^review-page ([^\s（]+)")
STEP_EVENT = re.compile(r"^step ([^\s（]+) ([^\s（:]+)")
FEEDBACK = re.compile(r"feedback-(\d+)\.md")
SPEC_BUMP = re.compile(r"spec-v(\d+)")
HUMAN_EVENTS = re.compile(r"^(answer|reply|take-review|step|set-ticket|feedback-\d+\.md に)")
# 中身を読んで判断を読む成果物。ほか（受け入れの .mjs・.txt、ログ、review-page の JSON）は作業ファイル
PRIMARY = re.compile(r"(^|/)(build|pr|blocked|checks|result|decision|human|env|before-done|[a-z-]+-done)\.md$"
                     r"|(^|/)review-[a-z]+\.md$|(^|/)(Q|A)-\d+(\.reply)?\.md$|^feedback-\d+\.md$|^spec-v\d+/|^acceptance/viewpoints-"
                     r"|^steps/|review\.html$")


def read(path):
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def section(text, heading):
    m = re.search(rf"^## {re.escape(heading)}\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1).strip() if m else ""


def bullets(text):
    return [re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", ln).strip() for ln in text.splitlines() if re.match(r"^\s*(?:[-*]|\d+\.)\s+", ln)]


# ---- ステップ 00000000-0000-4000-8000-000000000001---------------------------

def build_steps(job):
    """[{i, stage, label, start, end, rounds, note_in, note_out, human: [...], events: [...]}]"""
    hist = job.get("history", [])
    created = job.get("created") or (hist[0]["at"] if hist else "")
    steps = [{"stage": "building", "start": created, "note_in": "create"}]
    for h in hist:
        m = TRANSITION.match(h.get("event", ""))
        if m and m.group(1) != m.group(2):
            steps[-1]["end"] = h["at"]
            steps[-1]["note_out"] = m.group(3) or ""
            steps[-1]["next"] = m.group(2)
            steps.append({"stage": m.group(2), "start": h["at"], "note_in": m.group(3) or ""})
    last = steps[-1]
    last.setdefault("end", job.get("ended") if last["stage"] in ("done", "abandoned") else None)
    passes = 1  # 何周目の作り直しか（building へ戻るたびに 1 つ増える。最初の実装〜承認が 1）
    for i, s in enumerate(steps):
        if i and s["stage"] == "building":
            passes += 1
        s["pass"] = passes
        s.update({"i": i, "label": LABELS.get(s["stage"], s["stage"]), "rounds": [], "events": [], "human": [],
                  "files": [], "decisions": [], "cost": C.empty(), "by_agent": {}})
        s.setdefault("note_out", "")
        s.setdefault("next", None)
    for h in hist:
        s = step_at(steps, h["at"])
        if s is None:
            continue
        ev = h.get("event", "")
        if TRANSITION.match(ev):
            continue
        s["events"].append(h)
        m = TASK_BUILD.match(ev)
        if m:
            s["rounds"].append(f"{m.group(1)} r{m.group(2)}")
        for rx, fmt in ((INTEGRATION, "統合 r{}"), (ACCEPT_START, "受入 r{}")):
            m = rx.search(ev)
            if m and fmt.format(m.group(1)) not in s["rounds"]:
                s["rounds"].append(fmt.format(m.group(1)))
        if HUMAN_EVENTS.match(ev):
            s["human"].append(h)
    for s in steps:
        m = INTEGRATION.search(s["note_in"]) if s["stage"] == "integrating" else None
        if m:
            s["rounds"].insert(0, f"統合 r{m.group(1)}")
    for key, at in (job.get("agents_started") or {}).items():
        s = step_at(steps, at)
        if s is not None and "@" in key:
            tag = f"review r{key.split('@')[1]}"
            if tag not in s["rounds"]:
                s["rounds"].append(tag)
    return steps


def step_at(steps, at):
    """at を含むステップ（start <= at < end）。最後のステップは end が無ければ開いたまま。"""
    if not at:
        return None
    found = None
    for s in steps:
        if s["start"] and s["start"] <= at and (s.get("end") is None or at < s["end"] or s is steps[-1]):
            found = s
    return found


# ---- 成果物の時刻 00000000-0000-4000-8000-000000000001-------------------------

def file_times(job):
    """成果物の相対パス → 作られた時刻（job の記録から）。"""
    hist = job.get("history", [])
    created = job.get("created") or (hist[0]["at"] if hist else "")
    last_build, last_blocked, integ, accept, design, page, step_ev, feedback, spec = {}, {}, {}, {}, {}, {}, {}, {}, {"1": created}
    design_count = {}
    for h in hist:
        ev, at = h.get("event", ""), h["at"]
        m = TASK_BUILD.match(ev)
        if m:
            last_build[m.group(1)] = at
            last_build[(m.group(1), m.group(2))] = at
        m = TASK_BLOCKED.match(ev)
        if m:
            last_blocked[m.group(1)] = at
        m = INTEGRATION.search(ev)
        if m:
            integ[m.group(1)] = at
        m = ACCEPT_START.match(ev)
        if m:
            accept[m.group(1)] = at
        m = DESIGN_ACCEPT.match(ev)
        if m:
            design[m.group(1)] = at
            design_count[m.group(1)] = design_count.get(m.group(1), 0) + 1
            design[(m.group(1), design_count[m.group(1)])] = at
        m = REVIEW_PAGE.match(ev)
        if m:
            page[m.group(1)] = at
        m = STEP_EVENT.match(ev)
        if m:
            step_ev[m.group(1)] = at
        for k in FEEDBACK.findall(ev):
            feedback.setdefault(k, at)
        if "plan の直しで" in ev or ev.startswith("answer"):
            for v in SPEC_BUMP.findall(ev):
                spec.setdefault(v, at)
    for a in (job.get("answers") or {}).values():
        if a.get("changed") and a.get("spec_version"):
            spec.setdefault(str(a["spec_version"]), a.get("at"))
    started = job.get("agents_started") or {}
    qs, ans = job.get("questions") or {}, job.get("answers") or {}

    def when(rel):
        parts = rel.split("/")
        if parts[0].startswith("spec-v"):
            return spec.get(parts[0][6:])
        if parts[0] == "tasks" and len(parts) >= 3:
            tid = parts[1]
            m = re.match(r"round-(\d+)$", parts[2])
            if m:
                return last_build.get((tid, m.group(1)))
            if parts[2] == "blocked.md":
                return last_blocked.get(tid) or last_build.get(tid)
            return last_build.get(tid)
        if parts[0] == "integration" and len(parts) >= 2:
            return integ.get(parts[1][6:])
        if parts[0] == "acceptance" and len(parts) >= 2:
            m = re.match(r"round-(\d+)$", parts[1])
            if m:
                return accept.get(m.group(1))
            m = re.match(r"viewpoints-(.+?\.md)(?:\.spec-v(\d+))?$", parts[1])
            if m:
                return design.get((m.group(1), int(m.group(2)))) if m.group(2) else design.get(m.group(1))
        if parts[0] == "review" and len(parts) >= 3:
            n = parts[1][6:]
            role = parts[2][:-3]  # review-code
            if parts[2] == "adversarial" and len(parts) == 4 and parts[3].endswith(".md"):
                role = f"attack-{parts[3][:-3]}"  # adversarial/<切り口>.md は敵役
            return started.get(f"{role}@{n}")
        if parts[0] == "approve" and len(parts) >= 3:
            n = parts[1][6:]
            return started.get(f"approve@{n}") if parts[2] == "decision.md" else None
        if parts[0] == "questions" and len(parts) == 2:
            m = re.match(r"(Q-\d+)(\.reply)?\.md$", parts[1])
            if m:
                q = qs.get(m.group(1), {})
                return (q.get("reply") or {}).get("at") if m.group(2) else q.get("asked")
        if parts[0] == "answers" and len(parts) == 2:
            return (ans.get(parts[1][:-3]) or {}).get("at")
        m = re.match(r"feedback-(\d+)\.md$", rel)
        if m:
            return feedback.get(m.group(1))
        if parts[0] == "review-page" and len(parts) >= 2:
            return page.get(parts[1])
        if parts[0] == "steps" and len(parts) == 2:
            return step_ev.get(parts[1][:-3])
        return None

    return when


# ---- 意思決定 00000000-0000-4000-8000-000000000001---------------------------

def verdict_of(path):
    return first_line(read(path), 80)


def findings_count(text):
    body = section(text, "Findings")
    if not body or body.strip().startswith("なし"):
        return 0
    return len(bullets(body)) or 1


def question_summary(jd, qid, q, answers):
    text = read(jd / "questions" / f"{qid}.md")
    ask = first_line(section(text, "問い"), 200)
    prov = first_line(section(text, "仮決定"), 240)
    a = answers.get(q.get("answer") or "", {})
    if q.get("status") == "OPEN":
        status = "plan の直し待ち" if q.get("reply") else "未回答"
    else:
        status = "仮決定どおり" if a.get("matches") else "作り直し"
    ans_text = first_line(section(read(jd / "answers" / f"{q.get('answer')}.md"), "答え"), 240) if q.get("answer") else ""
    return {"id": qid, "task": q.get("task"), "blocking": bool(q.get("blocking")), "question": ask, "provisional": prov,
            "status": status, "answer": q.get("answer"), "answer_text": ans_text, "asked": q.get("asked")}


def step_decisions(jd, job, s):
    """ステップの判断を [{kind, who, text, tone, path}] で。tone は good / stop / warn / info。"""
    out = []

    def tone(v):
        v = v.upper()
        return "good" if re.search(r"PASS|APPROVE|READY", v) else "stop" if re.search(r"FAIL|BLOCKED|CHANGES|ESCALATE|NG", v) else "info"

    for f in s["files"]:
        p, name = f["path"], f["path"].rsplit("/", 1)[-1]
        text = None
        if re.match(r"tasks/[^/]+/round-\d+/checks\.md$", p):
            v = verdict_of(jd / p)
            out.append({"kind": "gate", "who": f"gate（{p.split('/')[1]} {p.split('/')[2]}）", "text": v, "tone": tone(v), "path": p})
        elif p.startswith("integration/") and name == "checks.md":
            v = verdict_of(jd / p)
            out.append({"kind": "gate", "who": "統合の gate", "text": v, "tone": tone(v), "path": p})
        elif p.startswith("acceptance/round-") and name == "result.md":
            text = read(jd / p)
            v = first_line(text, 60)
            ok, ng = len(re.findall(r"\|\s*OK[^|]*\|", text)), len(re.findall(r"\|\s*NG[^|]*\|", text))
            out.append({"kind": "accept", "who": "受け入れテスト", "text": f"{v}（OK {ok} / NG {ng}）", "tone": tone(v), "path": p})
        elif p.startswith("review/") and name.startswith("review-"):
            text = read(jd / p)
            v = first_line(text, 40)
            n = findings_count(text)
            out.append({"kind": "review", "who": name[:-3], "text": f"{v}" + (f"・指摘 {n}" if n else ""), "tone": tone(v), "path": p})
        elif p.startswith("approve/") and name == "decision.md":
            text = read(jd / p)
            v = first_line(text, 40)
            ask = first_line(section(text, "人に確かめること"), 200)
            out.append({"kind": "approve", "who": "approver", "text": v + (f": {ask}" if ask else ""), "tone": tone(v), "path": p})
        elif re.match(r"tasks/[^/]+/build\.md$", p):
            v = verdict_of(jd / p)
            out.append({"kind": "build", "who": f"builder（{p.split('/')[1]}）", "text": v, "tone": tone(v), "path": p})
        elif re.match(r"feedback-\d+\.md$", p):
            out.append({"kind": "human", "who": "人の指示", "text": first_line(read(jd / p), 240), "tone": "warn", "path": p})
        elif re.match(r"answers/A-\d+\.md$", p):
            a = (job.get("answers") or {}).get(name[:-3], {})
            head = "仮決定どおり" if a.get("matches") else "作り直し"
            out.append({"kind": "human", "who": f"人の答え {name[:-3]}（{', '.join(a.get('questions', []))}）",
                        "text": f"{head}: " + first_line(section(read(jd / p), "答え"), 200), "tone": "info" if a.get("matches") else "warn",
                        "path": p})
    if s["stage"] == "needs-human":
        out.insert(0, {"kind": "stop", "who": "止まった理由", "text": first_line(s["note_in"], 240), "tone": "stop", "path": None})
    if s["note_out"] and s["next"]:
        out.append({"kind": "outcome", "who": f"→ {LABELS.get(s['next'], s['next'])}", "text": first_line(s["note_out"], 200),
                    "tone": "warn" if s["next"] in ("building", "needs-human") and s["stage"] != "building" else "info", "path": None})
    return out


def provisional(jd, job):
    """job の仮決定の一覧。問い（仮決定と、人の答え）と、builder が build.md に書いた仮決定（問いにしなかった判断を含む）。"""
    answers = job.get("answers") or {}
    qs = [question_summary(jd, qid, q, answers)
          for qid, q in sorted((job.get("questions") or {}).items(), key=lambda x: int(x[0][2:]))]
    builds = []
    for tid in job.get("tasks", {}):
        text = read(jd / "tasks" / tid / "build.md")
        for b in bullets(section(text, "仮決定")):
            ref = re.match(r"(Q-\d+)", b)
            builds.append({"task": tid, "text": b, "question": ref.group(1) if ref else None})
    return {"questions": qs, "builder": builds}


# ---- まとめ 00000000-0000-4000-8000-000000000001----------------------------

def timeline(job, jd, prices, msgs=None):
    """{steps, unplaced, provisional, cost}。msgs は costs.messages の結果（無ければ読む）。"""
    jd = Path(jd)
    job = normalized(job)
    steps = build_steps(job)
    when = file_times(job)
    unplaced = []
    for p in sorted(jd.rglob("*")):
        if not p.is_file() or p.name.startswith(".") or "shots" in p.parts or p.name == "login-url.txt":
            continue
        rel = str(p.relative_to(jd))
        entry = {"path": rel, "primary": bool(PRIMARY.search(rel)),
                 "first": first_line(read(p), 80) if p.suffix == ".md" else None}
        s = step_at(steps, when(rel))
        (s["files"] if s is not None else unplaced).append(entry)
    for s in steps:
        s["decisions"] = step_decisions(jd, job, s)
        s["questions"] = [qid for qid, q in (job.get("questions") or {}).items() if step_at(steps, q.get("asked")) is s]
    total = C.empty()
    prior = C.empty()  # 同じ job フォルダで job を作り直す前（created より前）のメッセージ
    by_agent = {}
    msgs = C.messages(jd, prices) if msgs is None else msgs
    now, before = C.split_prior(msgs, job.get("created"))
    for m in before:
        C.add(prior, m)
    for m in now:
        C.add(total, m)
        C.add(by_agent.setdefault(m["agent"], C.empty()), m)
        s = step_at(steps, m["at"])
        if s is None:
            continue
        C.add(s["cost"], m)
        key = m["agent"] + (f"（{m['task']}）" if m["task"] and m["agent"] == "factory-builder" else "")
        C.add(s["by_agent"].setdefault(key, C.empty()), m)
    for s in steps:
        s["events"] = [e for e in s["events"]][-20:]
        s["human"] = [{"at": h["at"], "event": h["event"][:200]} for h in s["human"]]
    return {"steps": steps, "unplaced": unplaced, "provisional": provisional(jd, job),
            "cost": {"total": total, "by_agent": by_agent, "prior": prior}}
