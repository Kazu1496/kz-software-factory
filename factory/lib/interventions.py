"""job の履歴（job.json の history・questions・answers）から、人の介入を工程ごとに数える。

介入は 4 種類。重さは「作り直しを伴うか」で分ける（重み付けの点数は付けない。数と人待ちの時間をそのまま出す）。

| kind      | 何が起きたか                                            | 重さ  | 工程                      |
|-----------|00000000-0000-4000-8000-000000000001---------------------|-------|---------------------------|
| confirm   | builder の問いに、仮決定どおりと答えた                  | light | 問いを出したときの工程    |
| change    | builder の問いに、仮決定と違う答え（作り直し）を返した  | heavy | 問いを出したときの工程    |
| unblock   | needs-human で止まった job を、人が feedback・resolve で動かした | heavy | 止まった工程（from） |
| rework    | PR レビュー（human-review）で人が作り直しを指示した      | heavy | human-review              |

wait_sec は人を待った時間（問い: 出してから答えるまで。unblock: needs-human のあいだ。rework: human-review に入ってから
差し戻すまで）。job の記録が長く空いた止まりは stall_sec に分けて数える（factory/lib/stall.py）。plan の直し（spec の版が上がった）を伴った介入には plan_change を付ける。

自律の手戻り（レビュアー・受け入れテストの差し戻し）は介入ではないが、比べられるよう auto_rework に工程ごとに数える。
履歴の文言は factory/bin/job の log() が書くもの。文言を変えたら、ここの正規表現と tests/test_interventions.py もそろえる。
"""

import re
from datetime import datetime, timedelta, timezone

STAGES = ["building", "integrating", "accepting", "reviewing", "approving", "human-review"]
STAGE_LABELS = {"building": "実装", "integrating": "統合", "accepting": "受入", "reviewing": "レビュー",
                "approving": "承認", "human-review": "PR レビュー"}
KIND_LABELS = {"confirm": "問いの確認（仮決定どおり）", "change": "問いの答えで作り直し",
               "unblock": "止まった job を動かした", "rework": "PR レビューで差し戻し"}
HEAVY = {"change", "unblock", "rework"}

TRANSITION = re.compile(r"^([a-z-]+) → ([a-z-]+)(?:（(.*)）)?$", re.S)
ANSWER = re.compile(r"^answer (A-\d+)（([^、]+)、(仮決定どおり|作り直し: [^、）]*)")
TASK_REWORK = re.compile(r"rework: ([^、）]+)")
SPEC_BUMP = re.compile(r"plan の直しで spec-v(\d+)")
FEEDBACK = re.compile(r"feedback-\d+\.md")
TASK_BLOCKED = re.compile(r"^task (\S+): \S+ → blocked")


def utc(at):
    """時刻の文字列を UTC の「YYYY-MM-DDTHH:MM:SSZ」にそろえる（文字列のまま前後を比べるため）。読めなければそのまま。"""
    if not at or not isinstance(at, str):
        return at
    try:
        d = datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        return at
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalized(job):
    """job の時刻の欄（history・created・ended・問い・答え・needs_human・agents_started）を utc() にそろえた写し。
    log() は Z 付きの UTC で書くが、手で直した job.json やテストには +09:00 などが混ざる。"""
    if job.get("_utc"):
        return job
    j = dict(job)
    j["history"] = [{**h, "at": utc(h.get("at"))} for h in job.get("history", [])]
    for k in ("created", "ended"):
        j[k] = utc(job.get(k))
    j["questions"] = {qid: {**q, "asked": utc(q.get("asked")),
                            **({"reply": {**q["reply"], "at": utc(q["reply"].get("at"))}} if isinstance(q.get("reply"), dict) else {})}
                      for qid, q in (job.get("questions") or {}).items()}
    j["answers"] = {aid: {**a, "at": utc(a.get("at"))} for aid, a in (job.get("answers") or {}).items()}
    j["agents_started"] = {k: utc(v) for k, v in (job.get("agents_started") or {}).items()}
    j["_utc"] = True
    return j


def ts(at):
    return datetime.strptime(utc(at), "%Y-%m-%dT%H:%M:%SZ") if at else None


def seconds(a, b):
    if not a or not b:
        return 0
    return max(0, int((ts(b) - ts(a)).total_seconds()))


def transitions(job):
    """job の段階の移り変わり [(at, old, new, note)]。"""
    out = []
    for h in job.get("history", []):
        m = TRANSITION.match(h.get("event", ""))
        if m:
            out.append((h["at"], m.group(1), m.group(2), m.group(3) or ""))
    return out


def stage_at(trans, at):
    """at の時点の job の段階（create の直後は building）。"""
    stage = "building"
    for t_at, _old, new, _note in trans:
        if t_at > at:
            break
        stage = new
    return stage


def first_line(text, limit=160):
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    return line[:limit]


def feedback_line(jd, note):
    """note に出てくる feedback-<k>.md の、人が書いた指摘の最初の行（job フォルダが無ければ空）。"""
    m = FEEDBACK.search(note or "")
    if not jd or not m:
        return ""
    try:
        return first_line((jd / m.group(0)).read_text(), 240)
    except OSError:
        return ""


def events_of(job, jd=None):
    """人の介入の一覧（時刻の順）。[{at, stage, kind, heavy, wait_sec, plan_change, ref, detail}]。

    jd（job フォルダ）を渡すと、差し戻し・止まりの detail に feedback-<k>.md の最初の行を使う。"""
    job = normalized(job)
    trans = transitions(job)
    questions = job.get("questions", {})
    answers = job.get("answers", {})
    events = []

    # 問いの答え（answer A-n はまとめて複数の問いに答える。問いごとに 1 件）
    for h in job.get("history", []):
        m = ANSWER.match(h.get("event", ""))
        if not m:
            continue
        aid, qids, how = m.group(1), [q.strip() for q in m.group(2).split(",")], m.group(3)
        matches = how == "仮決定どおり"
        plan_change = bool((answers.get(aid) or {}).get("changed"))
        for qid in qids:
            q = questions.get(qid, {})
            asked = q.get("asked") or h["at"]
            events.append({
                "at": h["at"], "stage": stage_at(trans, asked), "kind": "confirm" if matches else "change",
                "wait_sec": seconds(asked, h["at"]), "plan_change": plan_change and not matches,
                "ref": f"{qid}→{aid}", "task": q.get("task"), "blocking": bool(q.get("blocking")),
                "detail": "仮決定どおり" if matches else how,
            })

    # needs-human・human-review から人が動かしたもの。needs-human に入るのは、job の段階の移り（approver の ESCALATE・
    # 受け入れの BLOCKED 等）か、タスクの blocked（「task X: … → blocked（job を needs-human へ）」）
    entered = None  # (at, 止まった工程, 理由)
    review_since = None
    stage = "building"
    for h in job.get("history", []):
        ev, at = h.get("event", ""), h["at"]
        blocked = TASK_BLOCKED.match(ev)
        m = TRANSITION.match(ev)
        if blocked:
            entered = (at, stage, f"{blocked.group(1)} が blocked")
            continue
        if not m:
            continue
        old, new, note = m.group(1), m.group(2), m.group(3) or ""
        if new == "needs-human" and old != "needs-human":
            entered = (at, old, note)
        if new == "human-review":
            review_since = at
        if old == "needs-human" and new != "abandoned":
            start, from_stage, why = entered or (None, "building", "")
            events.append({
                "at": at, "stage": from_stage if from_stage in STAGES else "building", "kind": "unblock",
                "wait_sec": seconds(start, at), "plan_change": bool(SPEC_BUMP.search(note)),
                "ref": FEEDBACK.search(note).group(0) if FEEDBACK.search(note) else f"needs-human → {new}",
                "task": None, "blocking": True,
                "detail": feedback_line(jd, note) or first_line(why) or note,
                "why": first_line(why),
            })
            entered = None
        elif old == "human-review" and new == "building":  # → done は承認なので数えない
            tasks = TASK_REWORK.search(note)
            events.append({
                "at": at, "stage": "human-review", "kind": "rework", "wait_sec": seconds(review_since, at),
                "plan_change": bool(SPEC_BUMP.search(note)),
                "ref": FEEDBACK.search(note).group(0) if FEEDBACK.search(note) else "feedback",
                "task": tasks.group(1) if tasks else None, "blocking": False,  # PR レビューの待ちは予定どおりの待ち
                "detail": feedback_line(jd, note) or note,
            })
        stage = new

    for e in events:
        e["heavy"] = e["kind"] in HEAVY
    return sorted(events, key=lambda e: e["at"])


def auto_rework(job):
    """自律の手戻り（人の指示ではない差し戻し）の工程ごとの回数。"""
    counts = {s: 0 for s in STAGES}
    for _at, old, new, _note in transitions(normalized(job)):
        if new == "building" and old in ("integrating", "accepting", "reviewing", "approving"):
            counts[old] += 1
    return counts


def union_sec(intervals):
    """重なる区間をまとめた長さ（同時に開いていた問いを二重に数えない）。"""
    total, cur_s, cur_e = 0, None, None
    for s, e in sorted(intervals):
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += (cur_e - cur_s).total_seconds()
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        total += (cur_e - cur_s).total_seconds()
    return int(total)


def summarize(job, jd=None):
    """job 1 つの集計。by_stage は工程ごとの {light, heavy, wait_sec, auto_rework}。

    totals.wait_sec は人を待った時間の和集合（同時に待った区間は 1 回）。autonomy は、job の経過時間のうち
    人を待たず、止まってもいなかった割合。stall_sec は止まっていた時間（factory/lib/stall.py）のうち、wait_sec と
    重ならない分（足すと、自律でなかった時間になる）。stalls はその区間。"""
    import stall  # stall はこのモジュールの読み取りを使うので、読み込みの輪を避けて中で読む
    job = normalized(job)
    events = events_of(job, jd)
    by_stage = {s: {"light": 0, "heavy": 0, "wait_sec": 0, "auto_rework": 0} for s in STAGES}
    for s, n in auto_rework(job).items():
        by_stage[s]["auto_rework"] = n
    for e in events:
        cell = by_stage.setdefault(e["stage"], {"light": 0, "heavy": 0, "wait_sec": 0, "auto_rework": 0})
        cell["heavy" if e["heavy"] else "light"] += 1
        cell["wait_sec"] += e["wait_sec"]
    end = job.get("ended") or (job.get("history") or [{}])[-1].get("at")
    elapsed = seconds(job.get("created"), end)
    waits = [(ts(e["at"]) - timedelta(seconds=e["wait_sec"]), ts(e["at"])) for e in events if e["wait_sec"]]
    wait = union_sec(waits)
    stalled, stall_list = stall.stalled_sec(job, waits)
    return {
        "id": job["id"], "product": job.get("product"), "stage": job.get("stage"), "practice": bool(job.get("practice")),
        "created": job.get("created"), "ended": job.get("ended"), "elapsed_sec": elapsed,
        "events": events, "by_stage": by_stage, "stalls": stall_list,
        "totals": {
            "light": sum(1 for e in events if not e["heavy"]), "heavy": sum(1 for e in events if e["heavy"]),
            "wait_sec": wait, "stall_sec": stalled, "plan_changes": sum(1 for e in events if e["plan_change"]),
            "spec_version": job.get("spec_version", 1),
            "autonomy": round(max(0.0, 1 - (wait + stalled) / elapsed), 3) if elapsed else None,
        },
    }


# ---- 改善の種（複数の job にまたがる傾向） -----------------------------------

REPEAT = 2           # 同じ工程・同じ種類の重い介入がこの回数を超えたら種にする（2 回目からセンサーを考える）
CONFIRM_PER_JOB = 5  # 1 job の「仮決定どおり」がこれ以上なら、問いの出し過ぎを疑う
WAIT_SEC = 4 * 3600  # blocking の問い・止まりが、これより長く人を待たせた


def findings(summaries):
    """改善の種。[{fp, title, kind, stage, count, jobs, evidence: [{job, at, text}], hint}]。

    fp（fingerprint）は同じ種を見分ける鍵。GitHub Issues の本文に埋め、同じ種が再び出たら同じ Issue に足す。"""
    out = []
    by_key = {}
    for s in summaries:
        for e in s["events"]:
            if not e["heavy"]:
                continue
            by_key.setdefault((e["kind"], e["stage"]), []).append((s["id"], e))
    hints = {
        "unblock": "止まった原因（環境・判断の材料）を先回りして塞ぐ",
        "change": "その種類の論点を plan で先に決めさせる",
        "rework": "その観点をレビュアーか受け入れ観点に足す",
    }
    for (kind, stage), items in sorted(by_key.items()):
        if len(items) < REPEAT:
            continue
        jobs = sorted({j for j, _ in items})
        out.append({
            "fp": f"{kind}:{stage}", "kind": kind, "stage": stage, "count": len(items), "jobs": jobs,
            "title": f"{STAGE_LABELS.get(stage, stage)}で「{KIND_LABELS[kind]}」が {len(items)} 回（{len(jobs)} job）",
            "evidence": [{"job": j, "at": e["at"], "text": first_line(e["detail"], 240)} for j, e in items],
            "hint": hints[kind],
        })
    many = [(s["id"], s["totals"]["light"]) for s in summaries if s["totals"]["light"] >= CONFIRM_PER_JOB]
    if many:
        out.append({
            "fp": "confirm:many", "kind": "confirm", "stage": "building", "count": sum(n for _, n in many),
            "jobs": [j for j, _ in many],
            "title": f"仮決定どおりの答えが多い job が {len(many)} 件（1 job あたり {CONFIRM_PER_JOB} 件以上）",
            "evidence": [{"job": j, "at": "", "text": f"仮決定どおり {n} 件"} for j, n in many],
            "hint": "問いにする基準を絞るか、plan で先に決める",
        })
    slow = [(s["id"], e) for s in summaries for e in s["events"] if e["blocking"] and e["wait_sec"] >= WAIT_SEC]
    if len(slow) >= REPEAT:
        out.append({
            "fp": "wait:blocking", "kind": "wait", "stage": "-", "count": len(slow), "jobs": sorted({j for j, _ in slow}),
            "title": f"人の返事を {WAIT_SEC // 3600} 時間以上待った止まりが {len(slow)} 回",
            "evidence": [{"job": j, "at": e["at"], "text": f"{KIND_LABELS[e['kind']]}・{e['wait_sec'] // 3600} 時間・{e['ref']}"}
                         for j, e in slow],
            "hint": "通知するか、待たずに進める形にする",
        })
    return out
