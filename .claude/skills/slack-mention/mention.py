#!/usr/bin/env python3
"""slack-mention の状態と判定。AI が読んだ結果を受け取り、次にやることを機械で決めて返す。

  start                     重なりの確認。検索を始める時刻・結果を確かめる下書き・調べ残した質問を返す
  new --links <url,...>     検索に出たリンクのうち、まだ仕分けていないものを返す。確認の質問をしたスレッドの続きには、前の調査を付ける
  triage --file <json>      仕分けを記録し、付けるスタンプと調査するものを返す。どちらも無ければ digest の文も返す
  stamped --ids <id,...>    スタンプを付けたことを記録する
  snapshot <リポ> ...       本番ブランチの写しを作り、場所を返す
  record --file <json>      調査と検証の結果・下書きを記録する。自動で返せる条件を満たすかも残す
  delivered --id <id> --as draft|dm
                            下書きをどこに置いたかを記録する
  replies                   自動応答モードの間に、まだ送っていない自動の返信を返す
  replied --ids <id,...>    自動の返信を送れたことを記録する
  digest                    自分の DM に送る文を返す
  done [--digest-sent]      この回を終える
  score --id <id> (--reply-file <path> | --no-reply)
                            実際に送った返信と下書きを比べる
  report                    採用率を集計する

出力は JSON（report だけ Markdown）。triage と record に渡す JSON の形は SKILL.md。
"""

import argparse
import contextlib
import difflib
import fcntl
import functools
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

JST = timezone(timedelta(hours=9))
RUNNING_LIMIT = 60 * 60
SEARCH_OVERLAP = 60 * 60
FIRST_LOOKBACK = 24 * 60 * 60
UNUSED_AFTER = 5 * 24 * 60 * 60
KEEP = 60 * 24 * 60 * 60
AUTO_ASKS = 3  # 自動で確認の質問を送るのは、1 スレッドにこの回数まで
WAIT_FOR_REPLY = 14 * 24 * 60 * 60  # 確認の質問をしたスレッドで、返事を待つ長さ
MESSAGE_LIMIT = 4500

NOTICE_KINDS = {"thanks": "お礼", "share": "共有", "cc": "cc"}
KINDS = {*NOTICE_KINDS, "request", "question", "skip"}
STAMPS = {"thanks": "unun", "share": "ありがとうございます_ari", "cc": "ありがとうございます_ari"}
FLAGS = {"production", "money", "contract", "pii", "security", "incident", "deadline", "approval", "decision"}
CHECKED = "checked.txt"  # 見張りの回で、確認役に渡した文。send-guard.py が書く
AUTO = "auto.json"  # 自動応答モードの期間。watch.py auto だけが書く
AUTO_PREFIX = "自動応答です。"
ANSWER_HEAD = AUTO_PREFIX + "ただいま回答できないため、取り急ぎAIで調べた内容をお送りします:bow:\n戻り次第、改めて確認します！"
ASK_HEAD = AUTO_PREFIX + "ただいま回答できないため、取り急ぎAIで確認を進めています:bow:\n正しく回答するために、先に確認させてください！"
ABSENCE = AUTO_PREFIX + "ただいま回答できないため、戻り次第確認して返信します:bow:"
AUTO_HEADS = {"answer": ANSWER_HEAD, "ask": ASK_HEAD}
VERDICTS = {"agree", "disagree", "unknown"}
CHANNEL_TYPES = {"public", "private", "dm"}

PRODUCTION_BRANCH = {
    "backend": "master",
    "web-console": "master",
    "web-app": "master",
    "web-support": "main",
    "sample-product-sam": "main",
    "aws-terraform": "main",
    "sample-secondary-backend": "main",
    "sample-secondary-web-console": "main",
    "sample-secondary-web-secondary": "main",
    "sample-board": "main",
}


# webhook の知らせが届くチャンネル（#example_watch）。自分へのメンション付きで届くので、拾うと知らせが知らせを呼んで止まらない
OWN_NOTICE_CHANNELS = {"C0000000000"}


class InputError(Exception):
    pass


def state_dir():
    return Path(os.environ.get("SLACK_MENTION_STATE", Path.home() / ".local/state/slack-mention"))


def load():
    path = state_dir() / "state.json"
    return json.loads(path.read_text()) if path.exists() else {"items": {}}


def save(state):
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = directory / "state.json.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    os.replace(tmp, directory / "state.json")


@contextlib.contextmanager
def locked():
    """読んでから書くまでを 1 つずつ通す。調査は並列に進むので、record が重なると片方の結果が消える。"""
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(directory / "lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def parse_link(link):
    """Slack のリンクから、チャンネル・投稿・スレッドの ts を取り出す。"""
    url = urlparse(link.strip())
    m = re.fullmatch(r"/archives/([A-Z0-9]+)/p(\d{10})(\d{6})", url.path)
    if not m or not (url.hostname or "").endswith(".slack.com"):
        raise InputError(f"Slack の投稿のリンクではない: {link}")
    channel, ts = m.group(1), f"{m.group(2)}.{m.group(3)}"
    thread = parse_qs(url.query).get("thread_ts", [ts])[0]
    if not re.fullmatch(r"\d{10}\.\d{6}", thread):
        raise InputError(f"thread_ts の形が違う: {link}")
    return {"id": f"{channel}:{ts}", "channel": channel, "ts": ts, "thread_ts": thread, "link": link.strip()}


def find(state, item_id):
    if item_id not in state["items"]:
        raise InputError(f"仕分けていない id: {item_id}")
    return state["items"][item_id]


def one_line(text):
    return " ".join(str(text).split())


@functools.cache
def writing_lint():
    path = Path(__file__).resolve().parents[3] / "scripts/harness/writing-lint.py"
    spec = importlib.util.spec_from_file_location("writing_lint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_texts(texts, voice=False):
    """Slack に書く直前の hook と同じ検査を先に通す。無人の回が、送る段で止まらないようにするため。"""
    found = [f"{label}: {v}" for label, text in texts.items() for v in writing_lint().lint(text, voice=voice)]
    if found:
        raise InputError("次の文を直して、もう一度渡す:\n" + "\n".join(found))


def check_fragments(texts):
    """一覧の文は体言止めか「〜した」にそろえる。1 件ずつは正しくても、まとめると文体の混在で hook に断られるため。"""
    bad = [label for label, text in texts.items() if re.search(r"。|(です|ます|ました|ません|でした|ください)[！？!?]?$", text)]
    if bad:
        raise InputError("「です・ます」と「。」を使わない 1 文にして、もう一度渡す: " + ", ".join(bad))


def need_bool(entry, key):
    if not isinstance(entry.get(key), bool):
        raise InputError(f"{key} は true か false: {entry.get('link') or entry.get('id')}")
    return entry[key]


# ---------- 自動応答モード ----------


def auto_window(now):
    """いま自動応答モードなら、その期間。"""
    path = state_dir() / AUTO
    window = json.loads(path.read_text()) if path.exists() else None
    return window if window and window["from"] <= now < window["until"] else None


def pending_replies(state, now, unanswered_too=True):
    """自動で送る返信のうち、まだ送っていないもの。条件を満たす回答か、不在の一報。文はここで決め、AI には書かせない。"""
    window = auto_window(now)
    if not window or not os.environ.get("SLACK_MENTION_SELF"):  # 送った記録を付ける send-guard.py は、見張りの回にしか無い
        return []
    out, told = [], {(it["channel"], it["thread_ts"]) for it in state["items"].values()
                     if it.get("auto_sent", {}).get("absence", 0) >= window["from"]}
    for it in sorted(state["items"].values(), key=lambda it: it["ts"]):
        if it["kind"] not in {"question", "request"} or it.get("notified") or float(it["ts"]) < window["from"]:
            continue
        if unanswered(it) and not unanswered_too:
            continue
        sent, thread = it.get("auto_sent", {}), (it["channel"], it["thread_ts"])
        if it.get("would_auto"):
            kind = "ask" if it.get("asking") else "answer"
            message = f"{AUTO_HEADS[kind]}\n\n{Path(it['draft_file']).read_text()}"
        elif thread not in told and not it.get("external") and not it["channel_name"].startswith("ext_"):
            kind, message = "absence", ABSENCE
            told.add(thread)
        else:
            continue
        if kind not in sent:
            out.append({"id": it["id"], "kind": kind, "channel_id": it["channel"], "thread_ts": it["thread_ts"], "message": message})
    return out


def cmd_replies(args, state, now):
    return {"replies": pending_replies(state, now)}


def cmd_replied(args, state, now):
    for item_id in args.ids.split(","):
        item = find(state, item_id.strip())
        if not item.get("auto_sent"):
            raise InputError(f"自動の返信を送っていない: {item_id}")
        item["auto_confirmed"] = sorted(item["auto_sent"])
    save(state)
    return {"ok": True}


# ---------- 検索と仕分け ----------


def unanswered(item):
    return item["kind"] == "question" and not item.get("verdict") and not item.get("notified")


def waiting_for_reply(state, now):
    """確認の質問をして、返事を待っているもの。スレッドごとに、いちばん新しい調査が確認の質問なら、まだ答えていない。"""
    latest = {}
    for it in sorted(state["items"].values(), key=lambda it: float(it["ts"])):
        if it.get("verdict"):
            latest[(it["channel"], it["thread_ts"])] = it
    return [it for it in latest.values() if it.get("asking") and now - it["at"] < WAIT_FOR_REPLY]


def with_previous(state, item):
    """同じスレッドで前に確認の質問をしていれば、その調査を付ける。続きの調査が、最初からやり直しにならないようにするため。"""
    before = [it for it in state["items"].values() if it.get("verdict")
              and (it["channel"], it["thread_ts"]) == (item["channel"], item["thread_ts"]) and float(it["ts"]) < float(item["ts"])]
    last = max(before, key=lambda it: float(it["ts"]), default={})
    if not last.get("asking"):
        return item
    return {**item, "previous": {**{key: last[key] for key in ("summary", "conclusion", "claims", "note")}, "asked": Path(last["draft_file"]).read_text()}}


def cmd_start(args, state, now):
    running = state.get("running_since")
    if running and now - running < RUNNING_LIMIT:
        return {"skip": True}
    state["running_since"] = now
    last = state.get("last_started")
    after = last - SEARCH_OVERLAP if last else now - FIRST_LOOKBACK
    today = datetime.fromtimestamp(now, JST).date().isoformat()
    due = []
    if state.get("last_scored") != today:
        state["last_scored"] = today
        due = [
            {"id": i, "channel": it["channel"], "thread_ts": it["thread_ts"], "after_ts": f"{it['delivered_at']}.000000"}
            for i, it in state["items"].items()
            if it.get("delivered") and not it.get("outcome")
        ]
    resume = [
        with_previous(state, {key: it[key] for key in ("id", "channel", "ts", "thread_ts", "summary")})
        for it in state["items"].values()
        if unanswered(it)
    ]
    save(state)
    return {"skip": False, "after": str(int(after)), "score_due": due, "resume": resume}


def cmd_new(args, state, now):
    found = {}
    for link in args.links.split(","):
        if link.strip():
            item = parse_link(link)
            if item["id"] not in state["items"] and item["channel"] not in OWN_NOTICE_CHANNELS:
                found[item["id"]] = with_previous(state, item)
    state["untriaged"] = sorted({*state.get("untriaged", []), *found})
    save(state)
    return {"new": list(found.values())}


def was_checked(item):
    """見張りの回では、確認役に本当に渡したかを照合する。会話から動かした回は記録が無いので、申告どおりにする"""
    if not os.environ.get("SLACK_MENTION_SELF"):
        return True
    path = state_dir() / CHECKED
    text = path.read_text() if path.exists() else ""
    return item["ts"] in text or "p" + item["ts"].replace(".", "") in text


def cmd_triage(args, state, now):
    entries = json.loads(Path(args.file).read_text())
    parsed = []
    for entry in entries:
        item = parse_link(entry["link"])
        if entry.get("kind") not in KINDS:
            raise InputError(f"kind は {'/'.join(sorted(KINDS))}: {entry['link']}")
        sure, reacted = need_bool(entry, "sure"), need_bool(entry, "already_reacted")
        if entry["kind"] not in {"request", "question"} and not need_bool(entry, "checked"):
            raise InputError(f"slack-stamp-checker で確かめてから渡す: {entry['link']}")
        if entry["kind"] not in {"request", "question"} and not was_checked(item):
            raise InputError(f"slack-stamp-checker に渡していない: {entry['link']}")
        item.update(
            kind=entry["kind"], sure=sure, reacted=reacted, at=now,
            sender=one_line(entry["from"]), channel_name=one_line(entry["channel_name"]), summary=one_line(entry["summary"]),
        )
        parsed.append(item)
    check_fragments({item["link"]: item["summary"] for item in parsed})
    check_texts({item["link"]: digest_line(item) for item in parsed})
    last = {}  # 確認の質問への返事は、何通かに分かれて届く。調査役はスレッド全体を読むので、最後の 1 件だけを調べる
    for item in sorted(parsed, key=lambda it: float(it["ts"])):
        if item["kind"] == "question" and item["id"] not in state["items"] and "previous" in with_previous(state, item):
            earlier = last.get((item["channel"], item["thread_ts"]))
            if earlier:
                earlier["kind"] = "skip"
            last[(item["channel"], item["thread_ts"])] = item
    stamps, investigate = [], []
    for item in parsed:
        if item["id"] in state["items"]:
            continue
        state["items"][item["id"]] = item
        if item["kind"] in STAMPS and item["sure"] and not item["reacted"]:
            stamps.append({"id": item["id"], "channel_id": item["channel"], "message_ts": item["ts"], "emoji": STAMPS[item["kind"]]})
        if item["kind"] == "question":
            investigate.append(item["id"])
    state["untriaged"] = [i for i in state.get("untriaged", []) if i not in state["items"]]
    save(state)
    out = {"stamp": stamps, "investigate": investigate}
    replies = pending_replies(state, now, unanswered_too=False)
    if replies:
        out["replies"] = replies
    if stamps or replies or any(unanswered(it) for it in state["items"].values()):
        return out
    return {**out, **cmd_digest(args, state, now)}


def cmd_stamped(args, state, now):
    for item_id in args.ids.split(","):
        find(state, item_id.strip())["stamped"] = True
    save(state)
    return {"ok": True}


# ---------- 本番ブランチの写し ----------


def git(repo, *args, **kw):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, **kw).stdout


def snapshot_one(root, name):
    repo, branch = root / "repos" / name, PRODUCTION_BRANCH[name]
    git(repo, "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
    sha = git(repo, "rev-parse", f"refs/remotes/origin/{branch}", text=True).strip()
    base = root / ".dev" / "slack-mention"
    target, marker = base / "repos" / name, base / f"{name}.sha"
    if not (target.is_dir() and marker.exists() and marker.read_text() == sha):
        marker.unlink(missing_ok=True)
        shutil.rmtree(target, ignore_errors=True)
        target.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", "--format=tar", sha))) as tar:
            tar.extractall(target, filter="data")
        marker.write_text(sha)
    return {"path": str(target), "branch": branch, "sha": sha[:12]}


def cmd_snapshot(args, state, now):
    root, names = Path(args.root).resolve(), list(dict.fromkeys(args.repos))
    if set(names) - set(PRODUCTION_BRANCH):
        raise InputError(f"写しを作れるリポは {', '.join(PRODUCTION_BRANCH)}")
    with ThreadPoolExecutor() as pool:
        return dict(zip(names, pool.map(lambda name: snapshot_one(root, name), names)))


# ---------- 下書き ----------


def auto_blockers(state, item, answer, draft):
    """自動で返してよい条件から外れる理由。空なら、条件をすべて満たす。"""
    reasons = []
    if item["kind"] != "question":
        reasons.append("質問ではない")
    if not answer["direct"]:
        reasons.append("自分だけに宛てた質問ではない")
    if answer["channel_type"] != "public":
        reasons.append("公開チャンネルではない")
    if answer["external"]:
        reasons.append("社外の人がいる")
    if answer["verdict"] != "agree":
        reasons.append("検証で一致していない")
    if not answer["claims"] and not answer["asking"]:
        reasons.append("根拠が無い")
    asked = sum("ask" in it.get("auto_sent", {}) for it in state["items"].values()
                if it["id"] != item["id"] and (it["channel"], it["thread_ts"]) == (item["channel"], item["thread_ts"]))
    if answer["asking"] and asked >= AUTO_ASKS:
        reasons.append(f"自動で {AUTO_ASKS} 回聞いた")
    if len(draft) + max(map(len, AUTO_HEADS.values())) > MESSAGE_LIMIT:
        reasons.append("長すぎる")
    return reasons + [f"人が決める話題: {f}" for f in sorted(answer["flags"])]


def cmd_record(args, state, now):
    answer = json.loads(Path(args.file).read_text())
    item = find(state, answer["id"])
    need_bool(answer, "direct"), need_bool(answer, "external"), need_bool(answer, "asking")
    if answer.get("channel_type") not in CHANNEL_TYPES:
        raise InputError(f"channel_type は {'/'.join(sorted(CHANNEL_TYPES))}")
    if answer.get("verdict") not in VERDICTS:
        raise InputError(f"verdict は {'/'.join(sorted(VERDICTS))}")
    if not isinstance(answer.get("claims"), list) or not isinstance(answer.get("flags"), list):
        raise InputError("claims と flags は配列")
    if not all(isinstance(c, dict) and c.get("text") and c.get("source") for c in answer["claims"]):
        raise InputError("claims の 1 件ずつに text と source が要る")
    if not answer.get("conclusion"):
        raise InputError("conclusion が無い")
    if set(answer["flags"]) - FLAGS:
        raise InputError(f"flags は {'/'.join(sorted(FLAGS))}")
    draft = (answer.get("draft") or "").strip()
    if answer["asking"] and not draft:
        raise InputError("asking が true なら、質問の文を draft に入れる")
    to = re.match(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>", draft)
    if answer["asking"] and not to:
        raise InputError("asking が true なら、draft を聞く相手へのメンション（<@U...>）で始める。返事を待つ相手になる")
    asks = "\n".join(line for line in draft.splitlines() if not line.startswith(">")).count("？")
    if answer["asking"] and asks > 1 and not all(re.search(rf"^{n}/ ", draft, re.M) for n in (1, 2)):
        raise InputError("質問が 2 つ以上なら、行の頭に 1/ 2/ の番号を付けて 1 行に 1 つずつ書く")
    check_fragments({"note": one_line(answer.get("note") or "")})
    check_texts({"draft": draft}, voice=True)
    check_texts({"note": one_line(answer.get("note") or "")})
    answer["external"] = answer["external"] or item["channel_name"].startswith("ext_")
    blockers = auto_blockers(state, item, answer, draft)
    if draft and not blockers and auto_window(now):
        check_texts({"draft": f"{AUTO_HEADS['ask' if answer['asking'] else 'answer']}\n\n{draft}"}, voice=True)
    item.update(
        topic=one_line(answer["topic"]), channel_type=answer["channel_type"], external=answer["external"],
        verdict=answer["verdict"], conclusion=one_line(answer["conclusion"]),
        claims=[{"text": one_line(c["text"]), "source": one_line(c["source"])} for c in answer["claims"]], would_auto=bool(draft) and not blockers, blockers=blockers,
        note=one_line(answer.get("note") or ""), asking=answer["asking"], asked_to=to.group(1) if answer["asking"] else None,
    )
    item.pop("draft_file", None)
    if draft:
        directory = state_dir() / "drafts"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / f"{item['id'].replace(':', '_')}.md"
        path.write_text(draft)
        item["draft_file"] = str(path)
    save(state)
    reply = next((r for r in pending_replies(state, now) if r["id"] == item["id"]), None)
    answered = reply and reply["kind"] in AUTO_HEADS
    return {
        **({"reply": reply} if reply else {}),
        "has_draft": bool(draft), "would_auto": item["would_auto"], "blockers": blockers,
        "channel_id": item["channel"], "thread_ts": item["thread_ts"],
        "deliver_as": "auto" if answered else "dm" if answer["external"] or not draft else "draft",
    }


def cmd_delivered(args, state, now):
    item = find(state, args.id)
    if not item.get("draft_file"):
        raise InputError(f"下書きが無い: {args.id}")
    item["delivered"], item["delivered_at"] = getattr(args, "as"), now
    save(state)
    return {"ok": True}


# ---------- 自分への知らせ ----------


VERDICT_LABELS = {"agree": "検証 OK", "disagree": "検証で不一致", "unknown": "未確定あり"}


def auto_state(item):
    """自動で送った返信。送ろうとして結果を確かめられなかったものは unsure。"""
    sent = item.get("auto_sent", {})
    if set(sent) - set(item.get("auto_confirmed", [])):
        return "unsure"
    return next((kind for kind in ("answer", "ask", "absence") if kind in sent), None)


def digest_line(item):
    head = f"- `{item['sender']}` `#{item['channel_name']}` {item['summary']} [開く]({item['link']})"
    if item["kind"] in NOTICE_KINDS:
        state = "スタンプ済み" if item.get("stamped") else "自分で反応済み" if item["reacted"] else "スタンプなし"
        return f"{head}（{NOTICE_KINDS[item['kind']]}・{state}）"
    where = {"draft": "スレッドに下書きあり", "dm": "文案はこの下"}.get(item.get("delivered"), "下書きなし")
    if item.get("asking"):
        where += "・相手への確認の質問"
    sent = auto_state(item)
    if sent:
        where = {"answer": "自動応答で回答", "ask": "自動応答で確認の質問を送信", "absence": f"不在の一報を送信・{where}", "unsure": "自動の返信が届いたか不明"}[sent]
    verdict = VERDICT_LABELS.get(item.get("verdict"))
    note = f"\n  - {item['note']}" if item.get("note") else ""
    return f"{head}（{'・'.join(x for x in (where, verdict) if x)}）{note}"


def pack(lines, limit=MESSAGE_LIMIT):
    out, current = [], ""
    for line in lines:
        for part in [line[i:i + limit] for i in range(0, len(line), limit)] or [""]:
            if current and len(current) + len(part) + 1 > limit:
                out.append(current)
                current = part
            else:
                current = f"{current}\n{part}" if current else part
    return out + [current] if current else out


def cmd_digest(args, state, now):
    if pending_replies(state, now):
        raise InputError("自動の返信が残っている。mention.py replies の分を送り、replied で記録してから呼ぶ")
    for it in state["items"].values():
        # 送る前に自動応答モードが終わったもの。下書きが埋もれないよう、文案を DM に載せる
        if it.get("draft_file") and it.get("would_auto") and not (it.get("notified") or it.get("delivered") or set(AUTO_HEADS) & set(it.get("auto_sent", {}))):
            it["delivered"], it["delivered_at"] = "dm", now
    waiting = sorted((it for it in state["items"].values() if not it.get("notified") and it["kind"] != "skip"), key=lambda it: it["ts"])
    reply = [it for it in waiting if it["kind"] not in NOTICE_KINDS]
    notice = [it for it in waiting if it["kind"] in NOTICE_KINDS]
    lines = []
    if reply:
        lines += ["**返信か対応が要るもの**", *map(digest_line, reply)]
    if notice:
        lines += ([""] if lines else []) + ["**来ていた連絡**", *map(digest_line, notice)]
    messages = pack(lines)
    for it in reply:
        if it.get("delivered") == "dm":
            messages += pack([f"文案: `{it['sender']}` `#{it['channel_name']}`", "", Path(it["draft_file"]).read_text()])
    state["digest_ids"] = [it["id"] for it in waiting]
    save(state)
    return {"messages": messages}


def cmd_done(args, state, now):
    if args.digest_sent:
        for item_id in state.get("digest_ids", []):
            state["items"][item_id]["notified"] = True
    state.pop("digest_ids", None)
    started = state.pop("running_since", None)
    untriaged = state.pop("untriaged", [])
    if started and not untriaged:  # 仕分けていないものがあれば、次の回も同じ時刻から検索する
        state["last_started"] = started
    for item_id, item in list(state["items"].items()):
        if now - item["at"] > KEEP:
            if item.get("draft_file"):
                Path(item["draft_file"]).unlink(missing_ok=True)
            del state["items"][item_id]
    save(state)
    return {"ok": not untriaged, "untriaged": untriaged}


# ---------- 採用率 ----------


def normalize(text):
    text = re.sub(r"<(https?://[^|>]+)(\|[^>]*)?>", r"\1", text)
    text = re.sub(r"\[[^\]]*\]\((https?://[^)]+)\)", r"\1", text)
    text = re.sub(r"<[@!][^>]*>", "", text)
    return re.sub(r"[\s*_~`>•◦\-]", "", text)


def compare(draft, reply):
    ratio = difflib.SequenceMatcher(None, normalize(draft), normalize(reply), autojunk=False).ratio()
    return ("as_is" if ratio >= 0.95 else "edited" if ratio >= 0.6 else "rewritten"), round(ratio, 2)


def cmd_score(args, state, now):
    item = find(state, args.id)
    if not item.get("delivered"):
        raise InputError(f"下書きを渡していない: {args.id}")
    if args.no_reply:
        if now - item["delivered_at"] < UNUSED_AFTER:
            return {"outcome": None}
        item["outcome"] = "unused"
    else:
        reply = Path(args.reply_file).read_text()
        if reply.lstrip().startswith(AUTO_PREFIX):
            raise InputError("自動応答の返信は、自分の返信に数えない。ほかに無ければ --no-reply で渡す")
        item["outcome"], item["similarity"] = compare(Path(item["draft_file"]).read_text(), reply)
    save(state)
    return {"outcome": item["outcome"], "similarity": item.get("similarity")}


def rate_rows(items):
    groups = {}
    for it in items:
        groups.setdefault(it.get("topic") or "（種類なし）", []).append(it)
    for topic, group in sorted(groups.items(), key=lambda g: -len(g[1])):
        n = {k: sum(it["outcome"] == k for it in group) for k in ("as_is", "edited", "rewritten", "unused")}
        ready = "はい" if len(group) >= 10 and n["as_is"] / len(group) >= 0.9 else "いいえ"
        yield f"| {topic} | {len(group)} | {n['as_is']} | {n['edited']} | {n['rewritten']} | {n['unused']} | {n['as_is'] / len(group):.0%} | {ready} |"


def cmd_report(args, state, now):
    items = list(state["items"].values())
    kinds = {k: sum(it["kind"] == k for it in items) for k in sorted(KINDS)}
    scored = [it for it in items if it.get("outcome")]
    head = ["| 種類 | 件数 | そのまま | 直した | 書き直した | 使わず | そのままの率 | 10 件以上で 9 割 |", "|---|---|---|---|---|---|---|---|"]
    out = [f"仕分け: {' / '.join(f'{k} {v}' for k, v in kinds.items())}", ""]
    for title, group in (("自動で返せる条件を満たした下書き", [it for it in scored if it["would_auto"]]), ("すべての下書き", scored)):
        out += [f"## {title}", "", *(head + list(rate_rows(group)) if group else ["まだ無い"]), ""]
    out.append(f"結果待ち: {sum(bool(it.get('delivered')) and not it.get('outcome') for it in items)} 件")
    return "\n".join(out)


def main(argv=None, now=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start")
    sub.add_parser("new").add_argument("--links", required=True)
    sub.add_parser("triage").add_argument("--file", required=True)
    sub.add_parser("stamped").add_argument("--ids", required=True)
    snap = sub.add_parser("snapshot")
    snap.add_argument("repos", nargs="+")
    snap.add_argument("--root", default=".")
    sub.add_parser("record").add_argument("--file", required=True)
    deliver = sub.add_parser("delivered")
    deliver.add_argument("--id", required=True)
    deliver.add_argument("--as", required=True, choices=["draft", "dm"])
    sub.add_parser("replies")
    sub.add_parser("replied").add_argument("--ids", required=True)
    sub.add_parser("digest")
    sub.add_parser("done").add_argument("--digest-sent", action="store_true")
    score = sub.add_parser("score")
    score.add_argument("--id", required=True)
    how = score.add_mutually_exclusive_group(required=True)
    how.add_argument("--reply-file")
    how.add_argument("--no-reply", action="store_true")
    sub.add_parser("report")
    args = p.parse_args(argv)
    try:
        with locked():
            result = globals()[f"cmd_{args.cmd}"](args, load(), int(time.time()) if now is None else now)
    except (InputError, KeyError, json.JSONDecodeError) as e:
        print(f"mention.py {args.cmd}: {e if isinstance(e, InputError) else repr(e)}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as e:
        print(f"mention.py {args.cmd}: {e.stderr if isinstance(e.stderr, str) else e.stderr.decode(errors='replace')}", file=sys.stderr)
        return 1
    print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
