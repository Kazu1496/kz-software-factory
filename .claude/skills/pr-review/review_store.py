"""pr-review のレビューページの保存と投稿（serve-review-page.py と factory のダッシュボードが使う）。

ページの作業フォルダの <name>.html を基準に、隣のファイルを読み書きする（html そのものは無くてよい）。

  <name>.state.json   ページの書き込み（lines・notes・ai・submit。投稿したものは archived へ退避）
  <name>.meta.json    ビルドが書く要約（repo・pr・head・findings・files・diff_lines 等）
  <name>.posted.json  投稿の記録（{"posts": [...]}。factory の job take-review が読む）
  <name>.rounds.json  確定したラウンド（{"rounds": [{round, head, previous_head, event, url, at, comments, badges}]}）
  review-payload.json 最後に投稿した gh api の payload

state の形:

  {
    "lines":     {"<step id>_<行 index>": {step, idx, label, file, line, side, code, badge, text, updatedAt}},
    "notes":     {"<step id>":            {step, file, text, done, updatedAt}},
    "ai":        {"<AI の指摘 id>":       {fid, decision, badge, text, updatedAt}},
    "submit":    {"main":                 {event, intent, body, updatedAt}}
  }

lines は人の行コメント、notes はファイルごとの自分用メモ (投稿しない)、ai は AI の指摘への採否と
直した本文 (decision: accept / reject)、submit は投稿の種類と全体コメント。

投稿（post）は state から PR のレビューを組み立てて gh api で投稿する (SKILL.md の Phase 4 と同じ組み立て)。
投稿の前に head が変わっていないかと、ページが見せた件数と組み立てた件数が合うかを確かめる。差分に無い行への
行コメント（作り直しで消えたファイル・行など。GitHub が 422 で断る）があれば投稿せず、409 と stale（消せる一覧）を返す。
結果は posted.json に追記する。記録には投稿した原文（review: 全体コメントと行コメント）と「このあと」
（intent: fix = 直してもらう / fix_next = next も直してもらう / ok = OK）も残す。factory の job のページ（meta の factory_job）は、Comment のとき
intent を選ばないと投稿させない。投稿したものは state から外して archived に退避する（[{head, url, at, lines, ai, submit}]）。
state は再ビルドで消えないので、残すと作り直したページの次の投稿に前の行コメントが混ざり、AI の指摘の採否も
同じ id の新しい指摘に付いてしまう。

ラウンド: 投稿に成功した時点で、そのページ（meta の head）のラウンドを rounds.json に確定する。確定したページは
読み取り専用になり（行コメント・採否・全体コメントは保存しない）、PR の head がそのラウンドの head から変わったら
次のラウンド（previous_head = 確定したラウンドの head）としてページを作り直す。投稿したかどうかは、ランチャー・
定期タスク・ボードも rounds.json だけを見る（rounds.json の無い前のページは posted.json から起こす）。
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone

KINDS = ("lines", "notes", "ai", "submit")
ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,200}$")
MAX_BODY = 256 * 1024
BADGE_MD = {
    "must": "![must](https://img.shields.io/badge/review-must-red.svg)",
    "ask": "![ask-badge](https://img.shields.io/badge/review-ask-yellowgreen.svg)",
    "nits": "![nits-badge](https://img.shields.io/badge/review-nits-green.svg)",
    "imo": "![imo-badge](https://img.shields.io/badge/review-imo-orange.svg)",
    "next": "![next-badge](https://img.shields.io/badge/review-next-blueviolet)",
}
EVENTS = ("COMMENT", "APPROVE", "REQUEST_CHANGES")
INTENTS = ("fix", "fix_next", "ok")  # factory の job のページの「このあと」: 直してもらう / next も直してもらう / OK
_post_lock = threading.Lock()
MISMATCH = "ページの表示と保存済みの内容が合いません。保存が終わるのを待つか、リロードしてから投稿してください"


class PostError(Exception):
    def __init__(self, code: int, message: str, extra: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.extra = extra or {}


def _badged(badge: str | None, text: str) -> str:
    return f"{BADGE_MD.get(badge or 'imo', BADGE_MD['imo'])}\n\n{text.strip()}"


def build_review(meta: dict, state: dict) -> dict:
    """state から PR のレビュー (gh api の payload) を組み立てる。本文は書き換えない (前後の空白だけ落とす)"""
    comments, general = [], []
    for f in meta.get("findings") or []:
        rec = (state.get("ai") or {}).get(f["id"]) or {}
        text = rec.get("text") if isinstance(rec.get("text"), str) else f.get("body") or ""
        if rec.get("decision") != "accept" or not text.strip():
            continue
        body = _badged(rec.get("badge") or f.get("badge"), text)
        if not f.get("path"):
            general.append(body)
            continue
        if not f.get("line"):
            raise PostError(409, "このページは投稿ボタンより前のビルドです。ページを作り直してから投稿してください")
        side = "LEFT" if f.get("side") == "L" else "RIGHT"
        c = {"path": f["path"], "line": f["line"], "side": side, "body": body}
        if f.get("start_line"):
            c.update(start_line=f["start_line"], start_side=side)
        comments.append(c)
    for v in (state.get("lines") or {}).values():
        if not isinstance(v, dict) or not (v.get("text") or "").strip():
            continue
        comments.append({"path": v["file"], "line": v["line"], "side": "LEFT" if v.get("side") == "L" else "RIGHT",
                         "body": _badged(v.get("badge"), v["text"])})
    sub = (state.get("submit") or {}).get("main") or {}
    event = sub.get("event") if sub.get("event") in EVENTS else "COMMENT"
    if meta.get("self_pr"):
        event = "COMMENT"
    body = "\n\n".join(x for x in [(sub.get("body") or "").strip(), *general] if x)
    payload = {"commit_id": meta["head"], "event": event, "body": body, "comments": comments}
    # 「このあと」。Approve は OK、Request changes は直してもらう。Comment は factory のページでだけ人が選ぶ
    if event == "APPROVE":
        intent = "ok"
    elif event == "REQUEST_CHANGES":
        intent = "fix"
    else:
        intent = sub.get("intent") if meta.get("factory_job") and sub.get("intent") in INTENTS else None
    undecided = sum(1 for f in meta.get("findings") or [] if not ((state.get("ai") or {}).get(f["id"]) or {}).get("decision"))
    badges: dict[str, int] = {}
    for body_md in [c["body"] for c in comments] + general:
        name = next((k for k, v in BADGE_MD.items() if body_md.startswith(v)), "imo")
        badges[name] = badges.get(name, 0) + 1
    return {"payload": payload, "general": len(general), "undecided": undecided, "badges": badges, "intent": intent}


def stale_lines(meta: dict, state: dict) -> list[dict]:
    """差分に無い行への行コメント（GitHub が 422 で断るもの）。meta の files・diff_lines（ビルドが書く）と照らす。
    diff_lines が無い古いビルドのページは、ファイルが差分にあるかだけを見る"""
    files = set(meta.get("files") or [])
    diff_lines = meta.get("diff_lines")
    out = []
    for key, v in (state.get("lines") or {}).items():
        if not isinstance(v, dict) or not (v.get("text") or "").strip():
            continue
        side = "L" if v.get("side") == "L" else "R"
        if v.get("unmapped"):
            reason = "PR の更新でその行が変わりました（ページの作り直しで付け替えられなかったコメント）"
        elif v.get("file") not in files:
            reason = "ファイルが PR の差分にありません（作り直しで消えた・前のラウンドのコメント）"
        elif isinstance(diff_lines, dict) and v.get("line") not in ((diff_lines.get(v["file"]) or {}).get(side) or []):
            reason = "行が PR の差分にありません（作り直しで行が変わった・前のラウンドのコメント）"
        else:
            continue
        out.append({"id": key, "file": v.get("file"), "line": v.get("line"), "side": side, "badge": v.get("badge") or "imo",
                    "text": v.get("text"), "reason": reason})
    return out


class State:
    """state ファイルの読み書き。書き込みは一時ファイル + os.replace で差し替える。"""

    def __init__(self, path: pathlib.Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict[str, dict]:
        empty: dict[str, dict] = {k: {} for k in KINDS}
        if not self.path.exists():
            return empty
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            # 壊れた state を黙って空で上書きすると人の書き込みが消えるので、退避して知らせる
            backup = self.path.with_suffix(".json.broken")
            try:
                os.replace(self.path, backup)
                print(f"WARN: state を読めないので {backup} へ退避しました: {e}", file=sys.stderr)
            except OSError as move_err:
                print(f"ERROR: 壊れた state を退避できません: {move_err}", file=sys.stderr)
            return empty
        if not isinstance(loaded, dict):
            return empty
        data = {k: loaded.get(k) if isinstance(loaded.get(k), dict) else {} for k in KINDS}
        if isinstance(loaded.get("archived"), list):
            data["archived"] = loaded["archived"]
        return data

    def snapshot(self) -> dict[str, dict]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def put(self, kind: str, doc_id: str, value: dict | None) -> None:
        with self._lock:
            if value is None:
                self._data[kind].pop(doc_id, None)
            else:
                self._data[kind][doc_id] = value
            self._flush()

    def archive_posted(self, rec: dict, posted: dict[str, dict]) -> None:
        """投稿したもの（posted = 投稿を組み立てた state。行コメント・AI の指摘の採否・全体コメント）を外して
        archived に退避する。投稿中に書き換わったものは投稿していないので残す。自分用メモ（notes）も残す"""
        with self._lock:
            moved: dict[str, dict] = {}
            for kind in ("lines", "ai", "submit"):
                moved[kind] = {}
                for key, value in (posted.get(kind) or {}).items():
                    if self._data[kind].get(key) == value:
                        moved[kind][key] = self._data[kind].pop(key)
            self._data.setdefault("archived", []).append(
                {"head": rec.get("head"), "url": rec.get("url"), "at": rec.get("at"), **moved})
            self._flush()

    def _flush(self) -> None:
        tmp = self.path.with_suffix(f".json.tmp{os.getpid()}")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)


def parse_save(payload: object) -> tuple[str, str, dict | None]:
    """保存のリクエスト {kind, id, value} を確かめて (kind, id, value)。だめなら PostError(400)"""
    if not isinstance(payload, dict):
        raise PostError(400, "body must be an object")
    kind, doc_id, value = payload.get("kind"), payload.get("id"), payload.get("value")
    if kind not in KINDS:
        raise PostError(400, f"kind must be one of {KINDS}")
    if not isinstance(doc_id, str) or not ID_RE.match(doc_id):
        raise PostError(400, "id must match [A-Za-z0-9_.-]{1,200}")
    if value is not None and not isinstance(value, dict):
        raise PostError(400, "value must be an object or null")
    return kind, doc_id, value


def read_posts(posted_path: pathlib.Path) -> list[dict]:
    try:
        return json.loads(posted_path.read_text(encoding="utf-8")).get("posts", [])
    except (OSError, ValueError, AttributeError):
        return []


def _round_from_post(n: int, post: dict, previous_head: str | None) -> dict:
    return {"round": n, "head": post.get("head"), "previous_head": previous_head, "event": post.get("event"),
            "url": post.get("url"), "at": post.get("at"), "comments": post.get("comments"), "badges": post.get("badges")}


def read_rounds(html_path: pathlib.Path) -> list[dict]:
    """確定したラウンド（古い順）。rounds.json に無い head の投稿（rounds.json の無い前のページや、posted.json だけを
    書く古いサーバの投稿）は posted.json から後ろに足す（同じ head は 1 ラウンド）"""
    out: list[dict] = []
    try:
        rounds = json.loads(html_path.with_suffix(".rounds.json").read_text(encoding="utf-8")).get("rounds")
        if isinstance(rounds, list):
            out = [r for r in rounds if isinstance(r, dict) and r.get("head")]
    except (OSError, ValueError, AttributeError):
        pass
    for post in read_posts(html_path.with_suffix(".posted.json")):
        if not post.get("head") or any(r["head"] == post["head"] for r in out):
            continue
        out.append(_round_from_post(len(out) + 1, post, out[-1]["head"] if out else None))
    return out


def finalized_round(meta: dict | None, html_path: pathlib.Path) -> dict | None:
    """今のページ（meta の head）が確定済みなら、そのラウンド"""
    head = (meta or {}).get("head")
    return next((r for r in read_rounds(html_path) if head and r.get("head") == head), None)


def finalize_round(meta: dict, post: dict, html_path: pathlib.Path) -> dict:
    """投稿したページのラウンドを確定して返す。同じ head が確定済みなら、それを返す"""
    path = html_path.with_suffix(".rounds.json")
    rounds = read_rounds(html_path)  # rounds.json が無ければ posted.json から（今の投稿も入っている）
    rnd = next((r for r in rounds if r.get("head") == post.get("head")), None)
    if not rnd:
        previous = meta.get("previous_head") or (rounds[-1]["head"] if rounds else None)
        rnd = _round_from_post(len(rounds) + 1, post, previous)
        rounds = rounds + [rnd]
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"rounds": rounds}, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return rnd


def _payload_badges(payload: dict) -> dict:
    """投稿した本文の先頭のバッジ画像から数える（会話からの投稿で、state と違う中身を投稿したときのため）"""
    counts: dict = {}
    bodies = [c.get("body") or "" for c in payload.get("comments") or []] + [payload.get("body") or ""]
    for body in bodies:
        for badge, md in BADGE_MD.items():
            n = body.count(md)
            if n:
                counts[badge] = counts.get(badge, 0) + n
    return counts


def record_manual_post(meta: dict, state: "State", event: str, url: str, html_path: pathlib.Path,
                       payload: dict | None = None) -> dict:
    """ページのボタンを通さずに投稿したとき（SKILL.md の Phase 4）の記録。posted.json に足し、ラウンドを確定し、
    投稿したものを state から外す（ボタンで投稿したときと同じ後始末）。件数とバッジは、投稿した payload
    （review-payload.json）があればそこから数える（state から組み立て直すと、投稿で変えた分が記録とずれる）"""
    snapshot = state.snapshot()
    built = build_review(meta, snapshot)
    sent = payload or built["payload"]
    rec = {"head": meta["head"], "event": event, "url": url, "comments": len(sent.get("comments") or []),
           "general": built["general"], "has_body": bool(sent.get("body")), "undecided": built["undecided"],
           "badges": _payload_badges(sent) if payload else built["badges"],
           "at": datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds"),
           "jira_done": False, "self_pr": bool(meta.get("self_pr")), "factory_job": meta.get("factory_job"),
           "intent": built["intent"], "review": {"body": sent.get("body"), "comments": sent.get("comments") or []},
           "via": "manual"}
    posted_path = html_path.with_suffix(".posted.json")
    posts = read_posts(posted_path) + [rec]
    tmp = posted_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"posts": posts}, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, posted_path)
    rnd = finalize_round(meta, rec, html_path)
    state.archive_posted(rec, snapshot)
    return {**rec, "round": rnd["round"]}


def loopback_host(host_header: str | None) -> bool:
    """DNS リバインディングで他サイトから叩かれないよう、Host がループバックのときだけ投稿を受ける"""
    return (host_header or "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")


def post(meta: dict | None, state: State, req: dict, html_path: pathlib.Path, metrics=None) -> dict:
    """「PR に投稿する」。GitHub に書くので、ページが見せた内容と同じものだけを 1 回投稿する。
    成功したら投稿の記録を返す。止めるときは PostError（code・message・extra）"""
    if not _post_lock.acquire(blocking=False):
        raise PostError(409, "投稿中です")
    try:
        return _post(meta or {}, state, req, html_path, metrics)
    finally:
        _post_lock.release()


def _post(meta: dict, state: State, req: dict, html_path: pathlib.Path, metrics) -> dict:
    if not meta.get("repo") or not meta.get("head"):
        raise PostError(409, "ページの要約 (meta.json) が無いので投稿できません。ページを作り直してください")
    snapshot = state.snapshot()
    stale = stale_lines(meta, snapshot)
    if stale:
        raise PostError(409, f"PR の差分に無い行への行コメントが {len(stale)} 件あります（GitHub が受け付けません）。"
                             "下の一覧から消してから投稿してください", {"stale": stale})
    built = build_review(meta, snapshot)
    p = built["payload"]
    if req.get("event") != p["event"] or req.get("comments") != len(p["comments"]) or bool(req.get("body")) != bool(p["body"]):
        raise PostError(409, MISMATCH)
    if not p["comments"] and not p["body"] and p["event"] != "APPROVE":
        raise PostError(400, "投稿する内容がありません")
    if meta.get("factory_job") and p["event"] == "COMMENT":
        if built["intent"] is None:
            raise PostError(400, "「このあと」（直してもらう / next も直してもらう / OK）を選んでから投稿してください")
        if req.get("intent") != built["intent"]:
            raise PostError(409, MISMATCH)
        badges = built["badges"]
        if built["intent"] == "fix" and badges.get("next") and not any(badges.get(k) for k in ("must", "ask", "nits", "imo")):
            # next は「次回以降」の印なので、next だけを「直してもらう」と、直すのかが決まらない
            raise PostError(400, "投稿するコメントが next だけです。「next も直してもらう」か「OK」を選んでから投稿してください")
    posted_path = html_path.with_suffix(".posted.json")
    done = finalized_round(meta, html_path)
    # 同じ head（確定したラウンド）には、force（「同じ内容をもう一度投稿する」）のときだけ投稿し直す
    if not req.get("force") and (done or any(x.get("head") == meta["head"] for x in read_posts(posted_path))):
        raise PostError(409, "この head にはもう投稿しています" + (f"（ラウンド {done['round']} は確定済み）" if done else ""),
                        {"finalized": done})
    out = subprocess.run(["gh", "pr", "view", str(meta["pr"]), "-R", meta["repo"], "--json", "headRefOid,state", "--jq", ".headRefOid + \" \" + .state"],
                         capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise PostError(502, f"PR を読めません: {out.stderr.strip()[:300]}")
    head, pr_state = (out.stdout.strip().split(" ") + [""])[:2]
    if pr_state != "OPEN":
        raise PostError(409, f"PR が open ではありません ({pr_state})")
    if head != meta["head"]:
        raise PostError(409, "ページを作った後に PR が更新されました（行がずれうるので投稿しません）。ページを作り直してください", {"head_changed": True, "head": head})
    payload_path = html_path.with_name("review-payload.json")
    payload_path.write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf-8")
    out = subprocess.run(["gh", "api", "--method", "POST", f"repos/{meta['repo']}/pulls/{meta['pr']}/reviews",
                          "--input", str(payload_path), "--jq", ".html_url"], capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise PostError(502, f"GitHub が投稿を受け付けませんでした: {out.stderr.strip()[:500]}")
    url = out.stdout.strip()
    rec = {"head": meta["head"], "event": p["event"], "url": url, "comments": len(p["comments"]),
           "general": built["general"], "has_body": bool(p["body"]), "undecided": built["undecided"], "badges": built["badges"],
           "at": datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds"), "jira_done": False,
           "self_pr": bool(meta.get("self_pr")), "factory_job": meta.get("factory_job"), "intent": built["intent"],
           # 投稿した原文（factory が作り直しの指摘にする）。本文は書き換えない
           "review": {"body": p["body"], "comments": p["comments"]}}
    posts = read_posts(posted_path) + [rec]
    tmp = posted_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"posts": posts}, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, posted_path)
    # 投稿できたので、このページのラウンドを確定する（以後このページは読み取り専用）
    try:
        rec = {**rec, "round": finalize_round(meta, rec, html_path)["round"]}
    except OSError as e:
        print(f"ERROR: ラウンドを確定できません: {e}", file=sys.stderr)
    if metrics is not None:
        try:
            metrics.record_posted(meta, snapshot, p["event"], url)
        except Exception as e:  # noqa: BLE001
            print(f"WARN: 計測を記録できません: {e}", file=sys.stderr)
    # 投稿したものは state から外す。残すと作り直したページの次の投稿に混ざる
    try:
        state.archive_posted(rec, snapshot)
    except OSError as e:
        print(f"ERROR: 投稿済みの内容を state から外せません: {e}", file=sys.stderr)
    return rec


def _main(argv: list[str]) -> int:
    """python3 review_store.py record-post <review.html> --event <EVENT> --url <html_url>
    ページのボタンを通さずに投稿したあと（Phase 4）に、投稿の記録とラウンドの確定を行う"""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["record-post"])
    ap.add_argument("html", type=pathlib.Path)
    ap.add_argument("--event", required=True, choices=EVENTS)
    ap.add_argument("--url", required=True)
    a = ap.parse_args(argv)
    html_path = a.html.expanduser().resolve()
    meta = json.loads(html_path.with_suffix(".meta.json").read_text(encoding="utf-8"))
    payload = None
    try:  # Phase 4 が投稿に使った payload（同じフォルダの review-payload.json）
        payload = json.loads((html_path.parent / "review-payload.json").read_text(encoding="utf-8"))
        if payload.get("commit_id") != meta.get("head"):
            payload = None  # 前の投稿の残り
    except (OSError, ValueError, AttributeError):
        payload = None
    rec = record_manual_post(meta, State(html_path.with_suffix(".state.json")), a.event, a.url, html_path, payload)
    print(f"ROUND {rec['round']} {rec['head'][:7]} {rec['event']}")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
