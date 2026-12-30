"""job が止まっているかを判定する唯一の場所。ダッシュボード（今の止まり）と insights（過去の止まっていた時間）が使う。

job の履歴（job.json の history）を前から読み、記録と記録のあいだに「次に動く役」が誰だったかを決める（stretches）。

| role    | 次に動く役                                              | しきい値（config.json の stall） |
|---------|---------------------------------------------------------|----------------------------------|
| start   | まだ 1 つも build していない。factory を起動する人      | start_min                        |
| builder・gate・factory・accept・reviewer・ci | factory のセッションとその中の役 | idle_min・machine_min |
| wrap    | PR レビューが OK。done 前の工程を回す設計セッション     | human_min                        |
| human   | 判断待ち（needs-human）・PR レビュー                    | human_min                        |

今の止まり（judge）は、動いているセッションの状態も見る:
- セッションが利用上限・エラーで終わっていれば、しきい値を待たずに止まり
- セッションが見つかり、本人もサブエージェントも idle_min 動いていなければ止まり
- 記録が machine_min 無くても、セッションが見つからない・動いているように見えるなら「不明」（止まりと断定しない）
- gate・job ci のプロセスが生きているあいだは止まりにしない

過去の止まり（stalls）は履歴だけで決める。次の記録まで machine_min（人・未起動はそれぞれのしきい値）以上空いた区間を数える。
履歴の文言は factory/bin/job の log() が書くもの。文言を変えたら、ここと tests/test_stall.py もそろえる。
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import interventions as I

CONFIG = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text())["stall"]

ROLE_LABELS = {"start": "未起動", "builder": "builder", "gate": "gate", "factory": "factory のセッション",
               "accept": "受け入れテスト", "reviewer": "レビュアー", "ci": "CI・レビュー画面の準備",
               "wrap": "設計セッション（done 前の工程）", "human": "人"}
MACHINE = {"builder", "gate", "factory", "accept", "reviewer", "ci"}
FINISHED = ("done", "abandoned")
STAGE_ROLES = {"integrating": "gate", "accepting": "accept", "reviewing": "reviewer", "approving": "reviewer", "needs-human": "human"}

HUMAN_WAITS = {"needs-human": {"what": "判断", "next": "人: 設計セッションで判断を答える"},
               "human-review": {"what": "PR レビュー", "next": "人: PR をレビューする"},
               "wrap": {"what": "done 前の工程", "next": "設計セッション"}}

TASK_MOVE = re.compile(r"^task (\S+): (\S+) → ([a-z]+)")
ASKED = re.compile(r"^ask Q-\d+（([^、）]+)")
LIMIT_LABELS = {"five_hour": "5 時間の利用上限", "seven_day": "週の利用上限"}
ERROR_SLACK_SEC = 300  # 同じターンの中では、エラーのあとに job の記録が少し遅れて付くことがある


class _Replay:
    """履歴を 1 件ずつ読み、その時点で次に動く役を返す。"""

    def __init__(self, task_ids, light=False):
        self.light = light
        self.stage = "building"
        self.tasks = dict.fromkeys(task_ids, "queued")
        self.page = self.ok = False

    def feed(self, event):
        task, move, asked = TASK_MOVE.match(event), I.TRANSITION.match(event), ASKED.match(event)
        if task:
            self.tasks[task.group(1)] = task.group(3)
            if task.group(3) == "blocked":
                self.stage = "needs-human"
        elif move:
            self.stage = move.group(2)
            if self.stage == "human-review":
                self.page = self.ok = False
            rework = I.TASK_REWORK.search(event)
            for tid in rework.group(1).split(",") if rework else []:
                if tid.strip() in self.tasks:
                    self.tasks[tid.strip()] = "rework"
        elif asked:
            if self.tasks.get(asked.group(1), "queued") == "queued":  # 問いを出せるのは build しているタスクだけ
                self.tasks[asked.group(1)] = "build"
        elif event.startswith("review-page ") or (self.light and event.startswith("ci 通過")):  # 軽い道はレビュー画面を作らない
            self.page = True
        elif event.startswith("take-review: OK"):
            self.ok = True
        return self.role()

    def role(self):
        if self.stage in FINISHED:
            return None
        if self.stage == "building":
            stages = set(self.tasks.values())
            if stages <= {"queued"}:
                return "start"
            return "builder" if "build" in stages else "gate" if "gate" in stages else "factory"
        if self.stage == "human-review":
            return "wrap" if self.ok else "human" if self.page else "ci"
        return STAGE_ROLES.get(self.stage, "factory")


def stretches(job):
    """[{role, stage, start, end}]（時刻の順。最後の end は None）。人・未起動を待つ区間は、段階が同じあいだは
    途中に記録があっても 1 つにまとめる。
    factory が動く区間は記録のたびに切る（記録があれば動いている）。終わった job の区間は入れない。"""
    job = I.normalized(job)
    replay = _Replay(job.get("tasks") or {}, job.get("lane") == "light")
    out = []
    for h in job.get("history", []):
        if not h.get("at"):
            continue
        role = replay.feed(h.get("event", ""))
        if out and out[-1]["end"] is None:
            if (out[-1]["role"], out[-1]["stage"]) == (role, replay.stage) and role not in MACHINE:
                continue
            out[-1]["end"] = h["at"]
        if role:
            out.append({"role": role, "stage": replay.stage, "start": h["at"], "end": None})
    return out


def threshold_sec(role, conf=None):
    conf = conf or CONFIG
    return 60 * conf["start_min" if role == "start" else "machine_min" if role in MACHINE else "human_min"]


def stalls(job, conf=None):
    """終わった区間のうち、止まっていたもの [{role, stage, label, start, end, sec}]。今も続いている区間は judge が見る。"""
    out = []
    for s in stretches(job):
        sec = I.seconds(s["start"], s["end"])
        if s["end"] and sec >= threshold_sec(s["role"], conf):
            out.append({**s, "label": ROLE_LABELS[s["role"]], "sec": sec})
    return out


# ---- 今の止まり ---------------------------------------------------------------

def _epoch(at):
    t = I.ts(at)
    return t.replace(tzinfo=timezone.utc).timestamp() if t else 0


def duration(sec):
    h, m = divmod(int(sec) // 60, 60)
    return f"{h // 24} 日 {h % 24} 時間" if h >= 48 else f"{h} 時間" + (f" {m} 分" if m else "") if h else f"{m} 分"


def clock(epoch):
    d = datetime.fromtimestamp(epoch)
    return f"{d.month}/{d.day} {d:%H:%M}"


def _error_reason(err, now):
    """(理由, 上限が戻る時刻。まだ戻っていなければ epoch、それ以外は None)。"""
    if err.get("kind") != "rate_limit":
        return f"セッションがエラーで止まった: {(err.get('text') or err.get('kind') or '')[:120]}", None
    label = LIMIT_LABELS.get(err.get("limit"), "利用上限")
    resets = err.get("resets_at")
    if not resets:
        return f"{label}に当たった（戻る時刻は不明）", None
    if resets > now:
        return f"{label}に当たった。{clock(resets)} に戻る", resets
    return f"{label}に当たった。上限は {clock(resets)} に戻った", None


def _resume(session, until):
    """止まったセッションの再開のしかた（どのセッションに何を送るか）。"""
    name = f"「{session.get('name') or session['session_id'][:8]}」"
    if not session.get("live"):
        name += "（閉じている。開き直す）"
    if session.get("status") == "waiting":
        return f"人: セッション{name}の質問・許可に答える"
    if until:
        return (f"人: {clock(until)} を過ぎたら、セッション{name}に「続けて」と送る"
                "（上限のカードの Auto-continue にチェックがあれば、開いているあいだは自動で続く）")
    return f"人: セッション{name}に「続けて」と送る"


def judge(job, now, session=None, process_alive=False, owner=None, conf=None):
    """今の job が止まっているか。止まりも不明も無ければ None。

    now は epoch 秒。session は sessions.job_sessions() の値（見つからなければ None）。process_alive は gate・job ci の
    プロセスが生きているか。owner は、履歴に出ないもの（答えの無い問い・反映していない投稿など）を待っているときの
    {role: human|wrap, what: 何を待つか, next: 次に動く人, since: いつから（無ければ履歴から）}。
    返すのは {state: stalled|unknown, role, since, sec, reason, next, session, key}。key は同じ止まりなら変わらず、
    再開してまた止まれば変わる（since は job の記録の時刻なので、記録が付く前に 2 回止まると同じになる）。
    利用上限の止まりは、上限が戻ると 1 回だけ変わる（人が動けるようになった時点で、もう一度知らせるため）。"""
    conf = conf or CONFIG
    open_ = [s for s in stretches(job) if s["end"] is None]
    if not open_:
        return None
    role, since = open_[-1]["role"], open_[-1]["start"]
    if owner:
        role, since = owner["role"], I.utc(owner.get("since")) or since
    quiet = now - _epoch(since)

    def found(state, reason, nxt, *marks):
        return {"key": "/".join([since, *(str(int(m)) for m in marks if m)]), "state": state, "role": role, "since": since, "sec": int(quiet), "reason": reason, "next": nxt,
                "session": session and {k: session.get(k) for k in ("session_id", "name", "live")}}

    if role not in MACHINE and role != "start":
        if quiet < threshold_sec(role, conf):
            return None
        waiting = owner or HUMAN_WAITS.get("wrap" if role == "wrap" else job.get("stage"), HUMAN_WAITS["human-review"])
        return found("stalled", f"{waiting['what']}を {duration(quiet)} 待っている", waiting["next"])

    if process_alive:
        return None
    if session:
        active = max(session.get("active_at") or 0, _epoch(since))
        idle = now - active
        err = session.get("error")
        if err and session.get("status") != "busy" and err["at"] >= max(_epoch(since), active) - ERROR_SLACK_SEC:
            reason, until = _error_reason(err, now)
            return found("stalled", reason, _resume(session, until), err["first_at"],
                         None if until else err.get("resets_at"))
        if session.get("status") == "busy" or idle < 60 * conf["idle_min"]:
            if quiet < 60 * conf["machine_min"]:
                return None
            return found("unknown", f"セッションは動いているように見えるが、job の記録が {duration(quiet)} 無い",
                         ROLE_LABELS[role])
        why = "セッションが質問・許可の答えを待っている" if session.get("status") == "waiting" else \
              f"セッションが {duration(idle)} 動いていない"
        return found("stalled", why, _resume(session, None), active)
    if quiet < threshold_sec(role, conf):
        return None
    if role == "start":
        return found("stalled", f"作ってから {duration(quiet)}、始まっていない", f"人: 新しいセッションで /factory run {job['id']} を始める")
    return found("unknown", f"job の記録が {duration(quiet)} 無い。動かしているセッションが見つからない",
                 f"人: 動いていなければ、新しいセッションで /factory run {job['id']} を始める")


def stalled_sec(job, waits=(), conf=None):
    """(止まっていた秒数, 止まりの一覧)。waits（人を待った区間）と重なる分は、二重に数えないよう秒数から除く。
    数えるのは job の終わり（ended）まで。"""
    found = stalls(job, conf)
    spans = [(I.ts(s["start"]), I.ts(s["end"])) for s in found]
    waits = list(waits)
    return I.union_sec(waits + spans) - I.union_sec(waits), found
