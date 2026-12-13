"""人の PR レビュー（行コメント）と factory の作り直しを結び付け、対応をスレッドに返信する（factory/bin/job が使う）。

流れ:
  1. `job feedback <job> --from-review <PR の URL> [<review id>]` が GitHub から行コメントを取り、
     原文を feedback-<k>.md にし、コメントの ID・スレッド・PR を job.json の review_threads に残す
  2. builder が build.md の「## 指摘への対応」に、コメントごとに 対応 / 見送り と体言止めの箇条書きを書く
     （`task <task> gate` が、返信していないスレッドの対応が揃っているかを確かめる）
  3. 作り直した分を push するとき（`advance human-review`・`resolve`）に、各スレッドへ対応を返信し、返信済みを残す

ここには gh を呼ばない部分（選ぶ・組み立てる・読む・確かめる）だけを置く。gh を呼ぶのは factory/bin/job。
"""

import re

HEADING = "指摘への対応"
KINDS = ("対応", "見送り")
# 体言止めでない終わり方（文末の句点・です／ます・動詞や形容詞の終止形の代表）。ゆるい目安で、言い切りの名詞を通す
NOT_TAIGEN = re.compile(r"(。|\.|です|ます|ない|[たるだ])$")
ENTRY = re.compile(r"^### C-(\d+)\s*(\S*)\s*$")


# ---- GitHub のコメントから feedback を作る 00000000-0000-4000-8000-000000000001


def select_comments(comments, review_id=None, linked=()):
    """スレッドの先頭の行コメントのうち、まだ job に結び付けていないものを選ぶ。

    review_id を省くと、未リンクのコメントがある最新のレビュー（pull_request_review_id が最大）を採る。
    返り値: (review_id, [コメント])。コメントは GitHub の review comment（id・path・line・body・…）。
    """
    linked = {str(c) for c in linked}
    tops = [c for c in comments if not c.get("in_reply_to_id") and str(c["id"]) not in linked]
    if review_id is None:
        ids = [c.get("pull_request_review_id") for c in tops if c.get("pull_request_review_id")]
        if not ids:
            return None, []
        review_id = max(ids)
    picked = [c for c in tops if str(c.get("pull_request_review_id")) == str(review_id)]
    return int(review_id), sorted(picked, key=lambda c: (c.get("path") or "", c.get("line") or c.get("original_line") or 0, c["id"]))


def where(c):
    line = c.get("line") or c.get("original_line")
    return f"{c.get('path')}:{line}" if line else str(c.get("path"))


def feedback_text(pr_url, review_id, review_body, comments, note=""):
    """feedback-<k>.md の本文。原文は書き換えず、コメントごとに C-<id> の見出しを付ける。"""
    out = [f"# 人の PR レビュー（{pr_url} の review {review_id}）", "",
           "コメントごとに直すか見送るかを決め、build.md の「## 指摘への対応」に `### C-<id> 対応`（か `見送り`）と、"
           "したこと（見送りは理由）を体言止めの箇条書きで書く。factory が PR を push したあと、その内容を各スレッドに返信する。", ""]
    if (review_body or "").strip():
        out += ["## 全体コメント", "", review_body.strip(), ""]
    for c in comments:
        out += [f"## C-{c['id']} `{where(c)}`", "", (c.get("body") or "").strip(), ""]
    if note.strip():
        out += ["## 補足（設計セッション）", "", note.strip(), ""]
    return "\n".join(out)


def thread_record(tid, pr_url, review_id, c, feedback, at):
    return {"task": tid, "pr": pr_url, "review": review_id, "path": c.get("path"), "line": c.get("line") or c.get("original_line"),
            "url": c.get("html_url"), "feedback": feedback, "linked": at, "replied": None}


# ---- build.md の「## 指摘への対応」 00000000-0000-4000-8000-000000000001--------


def parse_responses(build_md):
    """build.md の「## 指摘への対応」を {コメント ID: {"kind": 対応|見送り|そのほかの文字, "items": [...]}} にする。"""
    m = re.search(rf"^## {HEADING}\s*$(.*?)(?=^## |\Z)", build_md or "", re.M | re.S)
    if not m:
        return {}
    out, cur = {}, None
    for line in m.group(1).splitlines():
        e = ENTRY.match(line.strip())
        if e:
            cur = out.setdefault(e.group(1), {"kind": e.group(2), "items": []})
            continue
        s = line.strip()
        if cur is not None and s.startswith("- "):
            cur["items"].append(s[2:].strip())
    return out


def not_taigen(item):
    return bool(NOT_TAIGEN.search(item.rstrip()))


def problems(threads, build_md):
    """返信していないスレッドについて、build.md の対応が揃っているか。直すことの一覧（無ければ空）。"""
    resp = parse_responses(build_md)
    out = []
    for cid, th in sorted(threads.items(), key=lambda x: int(x[0])):
        r = resp.get(cid)
        label = f"C-{cid}（{th.get('path')}:{th.get('line')}）"
        if r is None:
            out.append(f"{label} の対応が build.md の「## {HEADING}」に無い（`### C-{cid} 対応` か `### C-{cid} 見送り`）")
            continue
        if r["kind"] not in KINDS:
            out.append(f"{label}: 見出しの「{r['kind']}」は 対応 / 見送り のどちらかにする")
        if not r["items"]:
            out.append(f"{label}: したこと（見送りは理由）を `- ` の箇条書きで書く")
        for item in r["items"]:
            if not_taigen(item):
                out.append(f"{label}: 体言止めにする（「…を変更」「…のため見送り」の形）: {item}")
    return out


def reply_body(resp):
    """スレッドへの返信の本文。体言止めの箇条書き。見送りは 1 点目に「見送り: 」を付ける。"""
    lines = []
    for i, item in enumerate(resp["items"]):
        prefix = "見送り: " if resp["kind"] == "見送り" and i == 0 else ""
        lines.append(f"- {prefix}{item}")
    return "\n".join(lines) + "\n"


def defers_to_ticket(resp, ticket_patterns):
    """別のチケット（サブタスク）に回した見送りか: 見送りで、箇条書きにチケットのキーがある。返信のあと resolve する。

    対応したもの・理由だけの見送りは resolve しない（人が見て決める）。
    """
    if resp.get("kind") != "見送り":
        return False
    keys = [re.compile(rf"(?<![A-Za-z0-9])(?:{p})(?![0-9])") for p in ticket_patterns]
    return any(k.search(item) for item in resp["items"] for k in keys)


def pending_replies(threads, build_md, ticket_patterns=()):
    """返信するもの: [(コメント ID, 本文, resolve するか)]。返信済み・対応の無いものは含めない。"""
    resp = parse_responses(build_md)
    out = []
    for cid, th in sorted(threads.items(), key=lambda x: int(x[0])):
        r = resp.get(cid)
        if th.get("replied") or not r or r["kind"] not in KINDS or not r["items"]:
            continue
        out.append((cid, reply_body(r), defers_to_ticket(r, ticket_patterns)))
    return out


def to_resolve(threads):
    """返信済みで resolve すると決めたのに、まだ resolve していないもの。[コメント ID]"""
    return [cid for cid, th in sorted(threads.items(), key=lambda x: int(x[0]))
            if (th.get("replied") or {}).get("resolve") and not th.get("resolved")]
