#!/usr/bin/env python3
"""pr-review のレビューページをローカルで配信し、書き込みをディスクに保存する。

  python3 serve-review-page.py pr1344-review.html [--port 0]

起動すると stdout に 2 行出す。

  READY http://127.0.0.1:<port>/
  STATE /path/to/pr1344-review.state.json

ページが書いた内容は state ファイルに入る。

  {
    "lines":     {"<step id>_<行 index>": {step, idx, label, file, line, side, code, text, updatedAt}},
    "notes":     {"<step id>":            {step, file, text, done, updatedAt}},
    "ai":        {"<AI の指摘 id>":       {fid, decision, badge, text, updatedAt}},
    "submit":    {"main":                 {event, body, updatedAt}}
  }

lines は人の行コメント、notes はファイルごとの自分用メモ (投稿しない)、ai は AI の指摘への採否と
直した本文 (decision: accept / reject)、submit は投稿の種類と全体コメント。

投稿に成功したら、投稿した lines・ai・submit を state から外し、"archived" に退避する
（[{head, url, at, lines, ai, submit}]。ページは読まない）。state は再ビルドで消えないので、残すと
作り直したページの次の投稿に前の行コメントが混ざり、AI の指摘の採否も同じ id の新しい指摘に付いてしまう。

投稿: ページの「PR に投稿する」ボタンが POST /post を呼ぶと、state から PR のレビューを組み立てて
gh api で投稿する (SKILL.md の Phase 4 と同じ組み立て)。投稿の前に head が変わっていないかと、
ページが見せた件数と組み立てた件数が合うかを確かめる。差分に無い行への行コメント
（作り直しで消えたファイル・行など。GitHub が 422 で断る）があれば投稿せず、409 と stale（消せる一覧）を返す。結果は <html>.posted.json に追記し、
GET /posted で返す。定期タスクはこのファイルを見て Jira のステータスを進める。記録には投稿した原文
（review: 全体コメントと行コメント）と「このあと」（intent: fix = 直してもらう / fix_next = next も直してもらう / ok = OK）も残す。
factory の job のページ（meta.json の factory_job）は、Comment のとき intent を選ばないと投稿させない
（factory/bin/job take-review が記録を読んで、作り直し（feedback）か OK かを決める）。
保存と投稿の組み立ては review_store.py にあり、factory のダッシュボードも同じものを使う。

ラウンド: 投稿に成功するとそのページのラウンドを <html>.rounds.json に確定する（review_store.finalize_round）。
確定したページは GET /head の finalized で知らせ、行コメント・AI の指摘の採否・全体コメントの保存を 409 で断る
（自分用メモは残せる）。PR が確定したラウンドの head から変わったら、ページは rebuild_url（ランチャー）へ移り、
次のラウンドを作らせる。

HTML はリクエストごとに読み直すので、再ビルドしてもサーバを再起動する必要はない
（ブラウザのリロードで反映される）。state は HTML とは別ファイルなので再ビルドで消えない。

計測: ビルドが書いた <html>.meta.json があれば、ページの操作 (開いた・操作中の心拍・タブ移動・
AI の指摘の採否・行コメント) を POST /event と /save から metrics.py の SQLite に記録する。

登録: meta.json に repo と pr があれば、起動中は ~/.claude/pr-review/pages/<owner>__<repo>__<pr>.json に
{repo, pr, url, pid, html, started_at} を書き、止まるときに消す。factory のダッシュボードがこれを読んで、
PR レビューのカードからこのページへリンクする。

ループバック専用。認証は持たないので 127.0.0.1 以外へはバインドしない。
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import pathlib
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).parent))
# 保存・投稿の組み立ては factory のダッシュボードと共通（review_store.py）
from review_store import KINDS, MAX_BODY, PostError, State, build_review, loopback_host, parse_save, read_posts, stale_lines  # noqa: E402,F401
import review_store  # noqa: E402

try:
    import metrics  # 同梱の計測モジュール
except Exception:  # noqa: BLE001  計測が壊れていてもレビューはできるようにする
    metrics = None
EVENT_KINDS = ("open", "heartbeat", "tab", "line", "submit", "hidden")


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    html_path: pathlib.Path
    state: State
    meta: dict | None = None
    meta_mtime: float = 0.0
    rebuild_url: str | None = None
    _head_cache: tuple[float, str | None] = (0.0, None)
    _head_lock = threading.Lock()

    def _refresh_meta(self) -> None:
        """作り直し（rebase-review.py）で meta が変わったら読み直す。サーバを起動し直さなくても head が新しくなる"""
        meta_path = self.html_path.with_suffix(".meta.json")
        try:
            mtime = meta_path.stat().st_mtime
            if mtime != Handler.meta_mtime:
                Handler.meta = json.loads(meta_path.read_text(encoding="utf-8"))
                Handler.meta_mtime = mtime
        except (OSError, ValueError):
            pass

    def _head_now(self) -> str | None:
        """PR の今の head。ページは数分おきに聞くので、gh は 60 秒に 1 回までにする"""
        with Handler._head_lock:
            at, head = Handler._head_cache
            if time.time() - at < 60:
                return head
            head = None
            meta = self.meta or {}
            if meta.get("repo") and meta.get("pr"):
                out = subprocess.run(["gh", "pr", "view", str(meta["pr"]), "-R", meta["repo"], "--json", "headRefOid",
                                      "--jq", ".headRefOid"], capture_output=True, text=True, timeout=30)
                head = (out.stdout.strip() or None) if out.returncode == 0 else None
            Handler._head_cache = (time.time(), head)
            return head

    def _metric(self, kind: str, detail: dict | None = None, files: list[str] | None = None) -> None:
        if metrics is None or not self.meta:
            return
        try:
            metrics.record_page_event(self.meta["repo"], int(self.meta["pr"]), kind, detail, files)
        except Exception as e:  # noqa: BLE001
            print(f"WARN: 計測を記録できません: {e}", file=sys.stderr)

    def do_GET(self) -> None:
        self._refresh_meta()
        if self.path == "/health":
            # ランチャーが「PR の更新を知らせる版のサーバか」を確かめる（古い版は 404）
            self._send_json(200, {"ok": True, "rebuild_url": self.rebuild_url})
            return
        if self.path.split("?")[0] == "/head":
            if "fresh=1" in self.path:
                Handler._head_cache = (0.0, None)
            # ページを作った後に PR が更新されたか。更新されていれば、ページは rebuild_url（ランチャー）へ移って作り直させる
            built = (self.meta or {}).get("head")
            now = self._head_now()
            self._send_json(200, {"built": built, "now": now, "changed": bool(built and now and built != now),
                                  "rebuild_url": self.rebuild_url,
                                  "finalized": review_store.finalized_round(self.meta, self.html_path)})
            return
        if self.path in ("/", "/index.html"):
            try:
                body = self.html_path.read_bytes()
            except OSError as e:
                self._send(500, b"text/plain; charset=utf-8", str(e).encode("utf-8"))
                return
            self._send(200, b"text/html; charset=utf-8", body, no_store=True)
        elif self.path == "/state":
            self._send_json(200, self.state.snapshot())
        elif self.path == "/posted":
            self._send_json(200, {"posts": self._posts()})
        else:
            self._send(404, b"text/plain; charset=utf-8", b"not found")

    def do_POST(self) -> None:
        self._refresh_meta()
        if self.path not in ("/save", "/event", "/post"):
            self._send(404, b"text/plain; charset=utf-8", b"not found")
            return

        # 認証を持たないので、他サイトのページからの書き込みはここで止める。application/json は
        # HTML フォームでは送れず、fetch で送るとプリフライトが要る (許可しないので通らない)
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._send_json(415, {"error": "Content-Type must be application/json"})
            return

        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._send_json(400, {"error": "bad content-length"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            self._send_json(400, {"error": f"bad json: {e}"})
            return

        if not isinstance(payload, dict):
            self._send_json(400, {"error": "body must be an object"})
            return
        if self.path == "/post":
            self._post(payload)
            return
        if self.path == "/event":
            kind = payload.get("kind")
            detail = payload.get("detail") if isinstance(payload.get("detail"), dict) else {}
            if kind not in EVENT_KINDS:
                self._send_json(400, {"error": f"kind must be one of {EVENT_KINDS}"})
                return
            clean = {k: v for k, v in detail.items() if isinstance(v, (str, int, bool)) and len(str(v)) < 200}
            # 心拍は、そのとき読んでいた step のファイルに実働時間を割り振る
            files = ((self.meta or {}).get("step_files") or {}).get(clean.get("step") or "") if kind == "heartbeat" else None
            self._metric(kind, clean, files)
            self._send_json(200, {"ok": True})
            return
        try:
            kind, doc_id, value = parse_save(payload)
        except PostError as e:
            self._send_json(e.code, {"error": str(e)})
            return

        if kind != "notes":
            done = review_store.finalized_round(self.meta, self.html_path)
            if done:
                self._send_json(409, {"error": f"ラウンド {done['round']} は投稿して確定しています（このページは読み取り専用です）",
                                      "finalized": done})
                return
        try:
            self.state.put(kind, doc_id, value)
        except OSError as e:
            print(f"ERROR: state を保存できません: {e}", file=sys.stderr)
            self._send_json(500, {"error": str(e)})
            return
        if kind == "ai" and value is not None:
            base = {f["id"]: f for f in (self.meta or {}).get("findings", [])}.get(doc_id, {})
            self._metric("ai", {"fid": doc_id, "decision": value.get("decision"), "badge": value.get("badge"),
                                "edited": bool(base) and value.get("text") != base.get("body")})
        elif kind == "lines":
            self._metric("line", {"id": doc_id, "file": (value or {}).get("file") or "", "badge": (value or {}).get("badge") or "",
                                  "has_text": bool(value and (value.get("text") or "").strip())})
        self._send_json(200, {"ok": True})

    def _posts(self) -> list[dict]:
        return read_posts(self.html_path.with_suffix(".posted.json"))

    def _post(self, req: dict) -> None:
        """「PR に投稿する」ボタン。組み立て・確かめ・投稿・記録は review_store.post"""
        if not loopback_host(self.headers.get("Host")):
            self._send_json(403, {"error": "loopback only"})
            return
        try:
            rec = review_store.post(self.meta, self.state, req, self.html_path, metrics)
            self._send_json(200, {"ok": True, **rec})
        except PostError as e:
            self._send_json(e.code, {"error": str(e), **e.extra})
        except Exception as e:  # noqa: BLE001
            self._send_json(500, {"error": str(e)})

    def _send(self, code: int, ctype: bytes, body: bytes, no_store: bool = False) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype.decode("ascii"))
        self.send_header("Content-Length", str(len(body)))
        if no_store:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, obj: dict) -> None:
        self._send(code, b"application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False).encode("utf-8"), no_store=True)

    def log_message(self, fmt: str, *args) -> None:
        # 1 リクエスト 1 行のアクセスログはバックグラウンド起動の出力を埋めるだけなので落とす
        pass


PAGES_DIR = pathlib.Path.home() / ".claude" / "pr-review" / "pages"


def register_page(meta: dict | None, url: str, html_path: pathlib.Path) -> pathlib.Path | None:
    """起動中のページを登録する（factory のダッシュボードが読む）。repo と pr が無ければ登録しない。"""
    if not meta or not meta.get("repo") or not meta.get("pr"):
        return None
    try:
        PAGES_DIR.mkdir(parents=True, exist_ok=True)
        path = PAGES_DIR / f"{meta['repo'].replace('/', '__')}__{int(meta['pr'])}.json"
        path.write_text(json.dumps({"repo": meta["repo"], "pr": int(meta["pr"]), "url": url, "pid": os.getpid(),
                                    "html": str(html_path), "started_at": datetime.now(timezone.utc).isoformat()},
                                   ensure_ascii=False), encoding="utf-8")
        return path
    except OSError as e:  # 登録できなくてもレビューはできる
        print(f"WARN: ページを登録できない: {e}", file=sys.stderr)
        return None


def unregister_page(path: pathlib.Path | None) -> None:
    """自分が書いた登録だけを消す（同じ PR を別のサーバが開き直していたら残す）。"""
    try:
        if path and json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
            path.unlink()
    except (OSError, ValueError):
        pass


def _stop(*_: object) -> None:
    raise KeyboardInterrupt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("html", type=pathlib.Path)
    ap.add_argument("--port", type=int, default=0, help="0 なら空きポートを自動で選ぶ")
    ap.add_argument("--rebuild-url", help="PR が更新されたときにページが移る URL（ランチャーの /open。作り直してページへ戻す）")
    args = ap.parse_args()

    html_path = args.html.expanduser().resolve()
    if not html_path.exists():
        print(f"ERROR: HTML がありません: {html_path}", file=sys.stderr)
        return 1

    Handler.html_path = html_path
    Handler.rebuild_url = args.rebuild_url
    Handler.state = State(html_path.with_suffix(".state.json"))
    meta_path = html_path.with_suffix(".meta.json")
    if meta_path.exists():
        try:
            Handler.meta = json.loads(meta_path.read_text(encoding="utf-8"))
            Handler.meta_mtime = meta_path.stat().st_mtime
        except (OSError, ValueError) as e:
            print(f"WARN: {meta_path} を読めないので計測しません: {e}", file=sys.stderr)

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    port = httpd.server_address[1]
    print(f"READY http://127.0.0.1:{port}/", flush=True)
    print(f"STATE {Handler.state.path}", flush=True)
    registered = register_page(Handler.meta, f"http://127.0.0.1:{port}/", html_path)
    signal.signal(signal.SIGTERM, _stop)  # kill（TaskStop）でも finally を通して登録を消す
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        unregister_page(registered)
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
