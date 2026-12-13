#!/usr/bin/env python3
"""pr-review の計測を SQLite に貯める。レビューにかかった工数と AI の指摘の当たり外れを後から分析するため。

DB は既定で ~/.claude/pr-review/metrics.sqlite（環境変数 PR_REVIEW_METRICS_DB で変えられる）。
個人の手元にだけ置き、リポジトリには入れない。指摘やコメントの本文は保存しない（長さと、直したかどうかだけ）。

  python3 metrics.py seen     --repo R --pr N --ticket T [--status S]   # レビュー待ちに気付いた (定期タスク)
  python3 metrics.py precheck --repo R --pr N --head H --reason R [--comment-url U]   # CI 失敗・コンフリクトで止めた
  python3 metrics.py posted   --meta review.meta.json --state review.state.json --event E --url U
  python3 metrics.py report   [--days 30]                                # 集計を表で出す
  python3 metrics.py latest   --repo R --pr N                            # その PR の最新ラウンドを JSON で出す (ボード用)

ページの組み立て (build-review-page.py) と配信 (serve-review-page.py) からは import して使う。

テーブル:
  reviews   1 PR の 1 ラウンド (初回 = 1、更新後の再レビューで +1)。大きさ (本体 / テスト / migration / 新規ファイル)・
            要件の出どころと明確さ・時刻・指摘の数・採否の数
  files     変更ファイル 1 つごとの領域 (apps/<x> 等)・行数・テストか・そのファイルを読んでいた実働時間
  findings  AI の指摘 1 件ごとの観点 (category)・業務領域 (domain)・確信度・迷いの理由 (uncertainty)・採否・人が直したか
  human_comments  人が自分で足した行コメントの場所と領域とバッジ (AI が拾えなかった箇所を追うため。本文は持たない)
  events    ページでの操作 (開いた・タブ移動・採否・行コメント・操作中の心拍) と、定期タスクの出来事
  queue     チケットがレビュー待ちに見えた最初と最後の時刻
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sqlite3
import sys
from datetime import datetime, timezone

DB_PATH = pathlib.Path(os.environ.get("PR_REVIEW_METRICS_DB", pathlib.Path.home() / ".claude" / "pr-review" / "metrics.sqlite"))
HEARTBEAT_SEC = 30  # ページが操作中に送る心拍の間隔。実働時間 = 心拍の数 × これ

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY,
  repo TEXT NOT NULL, pr INTEGER NOT NULL, round INTEGER NOT NULL,
  ticket TEXT, author TEXT, head TEXT, previous_head TEXT, self_pr INTEGER,
  additions INTEGER, deletions INTEGER, changed_files INTEGER, file_exts TEXT,
  steps INTEGER, ai_findings INTEGER, ai_by_badge TEXT, ai_by_confidence TEXT,
  built_at TEXT, first_opened_at TEXT, last_activity_at TEXT, opens INTEGER DEFAULT 0, active_sec INTEGER DEFAULT 0,
  posted_at TEXT, event TEXT, post_url TEXT,
  accepted INTEGER, rejected INTEGER, undecided INTEGER, edited INTEGER, badge_changed INTEGER,
  human_comments INTEGER, human_by_badge TEXT, summary_len INTEGER,
  UNIQUE (repo, pr, round)
);
CREATE TABLE IF NOT EXISTS findings (
  review_id INTEGER NOT NULL REFERENCES reviews(id), fid TEXT NOT NULL,
  badge TEXT, confidence INTEGER, has_line INTEGER, path TEXT, body_len INTEGER,
  decision TEXT, final_badge TEXT, edited INTEGER, decided_at TEXT, decided_after_sec INTEGER,
  PRIMARY KEY (review_id, fid)
);
CREATE TABLE IF NOT EXISTS files (
  review_id INTEGER NOT NULL REFERENCES reviews(id), path TEXT NOT NULL, area TEXT, ext TEXT, is_test INTEGER,
  is_new INTEGER, additions INTEGER, deletions INTEGER, active_sec REAL DEFAULT 0,
  PRIMARY KEY (review_id, path)
);
CREATE TABLE IF NOT EXISTS human_comments (
  review_id INTEGER NOT NULL REFERENCES reviews(id), path TEXT, area TEXT, line INTEGER, badge TEXT, text_len INTEGER
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, review_id INTEGER, repo TEXT, pr INTEGER,
  at TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT
);
CREATE TABLE IF NOT EXISTS queue (
  repo TEXT NOT NULL, pr INTEGER NOT NULL, ticket TEXT, first_seen_at TEXT, last_seen_at TEXT, last_status TEXT,
  PRIMARY KEY (repo, pr)
);
"""


# 既存の DB に後から足した列。connect() のたびに無ければ足す
ADDED_COLUMNS = {
    "reviews": {"src_lines": "INTEGER", "test_lines": "INTEGER", "migrations": "INTEGER", "new_files": "INTEGER",
                "areas": "TEXT", "req_source": "TEXT", "done_count": "INTEGER", "trace_gaps": "INTEGER"},
    "findings": {"category": "TEXT", "domain": "TEXT", "uncertainty": "TEXT", "area": "TEXT"},
}


def area_of(path: str | None) -> str | None:
    """ファイルの領域。backend は apps/<app>、それ以外は先頭 2 階層 (例: src/app)"""
    if not path:
        return None
    parts = path.split("/")
    if parts[0] == "apps" and len(parts) > 2:
        return "/".join(parts[:2])
    if len(parts) > 3 and parts[0] in ("src", "ConsoleApp", "sample-secondary-customer"):
        return "/".join(parts[:3])
    return "/".join(parts[:2]) if len(parts) > 2 else parts[0]


def is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return "/tests/" in f"/{path}" or name.startswith("test_") or ".spec." in name or ".test." in name


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, cols in ADDED_COLUMNS.items():
        have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
        for name, typ in cols.items():
            if name not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")
    return con


def _secs(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    return int((datetime.fromisoformat(b.replace("Z", "+00:00")) - datetime.fromisoformat(a.replace("Z", "+00:00"))).total_seconds())


def record_build(meta: dict) -> int:
    """ページを組み立てたとき。同じ PR の前のラウンドが投稿済みなら次のラウンドにする (再ビルドは同じラウンドを上書き)"""
    con = connect()
    with con:
        last = con.execute("SELECT id, round, posted_at FROM reviews WHERE repo=? AND pr=? ORDER BY round DESC LIMIT 1",
                           (meta["repo"], meta["pr"])).fetchone()
        rnd = 1 if last is None else (last["round"] + 1 if last["posted_at"] else last["round"])
        exts: dict[str, int] = {}
        details = meta.get("file_details") or [{"path": f} for f in meta["files"]]
        for f in meta["files"]:
            ext = pathlib.PurePath(f).suffix or "(なし)"
            exts[ext] = exts.get(ext, 0) + 1
        lines = lambda d: (d.get("additions") or 0) + (d.get("deletions") or 0)  # noqa: E731
        test_lines = sum(lines(d) for d in details if is_test_path(d["path"]))
        src_lines = sum(lines(d) for d in details) - test_lines
        areas = sorted({area_of(d["path"]) for d in details if not is_test_path(d["path"])} - {None})
        by_badge: dict[str, int] = {}
        by_conf: dict[str, int] = {}
        for f in meta["findings"]:
            by_badge[f["badge"]] = by_badge.get(f["badge"], 0) + 1
            by_conf[str(f["confidence"])] = by_conf.get(str(f["confidence"]), 0) + 1
        row = dict(repo=meta["repo"], pr=meta["pr"], round=rnd, ticket=meta.get("ticket"), author=meta.get("author"),
                   head=meta.get("head"), previous_head=meta.get("previous_head"), self_pr=int(bool(meta.get("self_pr"))),
                   additions=meta.get("additions"), deletions=meta.get("deletions"), changed_files=len(meta["files"]),
                   file_exts=json.dumps(exts, ensure_ascii=False), steps=meta.get("steps"),
                   ai_findings=len(meta["findings"]), ai_by_badge=json.dumps(by_badge), ai_by_confidence=json.dumps(by_conf),
                   built_at=meta.get("built_at") or now(),
                   src_lines=src_lines, test_lines=test_lines,
                   migrations=sum(1 for d in details if "/migrations/" in d["path"]),
                   new_files=sum(1 for d in details if d.get("is_new")), areas=json.dumps(areas),
                   req_source=meta.get("requirements_source"), done_count=meta.get("done_count"),
                   trace_gaps=meta.get("trace_gaps"))
        cols = ", ".join(row)
        con.execute(f"INSERT INTO reviews ({cols}) VALUES ({', '.join('?' * len(row))}) "
                    f"ON CONFLICT (repo, pr, round) DO UPDATE SET {', '.join(f'{k}=excluded.{k}' for k in row if k not in ('repo', 'pr', 'round'))}",
                    tuple(row.values()))
        rid = con.execute("SELECT id FROM reviews WHERE repo=? AND pr=? AND round=?", (meta["repo"], meta["pr"], rnd)).fetchone()["id"]
        for f in meta["findings"]:
            con.execute("INSERT INTO findings (review_id, fid, badge, confidence, has_line, path, body_len, category, domain, uncertainty, area) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT (review_id, fid) DO UPDATE SET badge=excluded.badge, confidence=excluded.confidence, "
                        "has_line=excluded.has_line, path=excluded.path, body_len=excluded.body_len, category=excluded.category, "
                        "domain=excluded.domain, uncertainty=excluded.uncertainty, area=excluded.area",
                        (rid, f["id"], f["badge"], f["confidence"], int(bool(f.get("path"))), f.get("path"), f.get("body_len"),
                         f.get("category"), f.get("domain"), f.get("uncertainty"), area_of(f.get("path"))))
        for d in details:
            con.execute("INSERT INTO files (review_id, path, area, ext, is_test, is_new, additions, deletions) VALUES (?,?,?,?,?,?,?,?) "
                        "ON CONFLICT (review_id, path) DO UPDATE SET additions=excluded.additions, deletions=excluded.deletions, is_new=excluded.is_new",
                        (rid, d["path"], area_of(d["path"]), pathlib.PurePath(d["path"]).suffix, int(is_test_path(d["path"])),
                         int(bool(d.get("is_new"))), d.get("additions"), d.get("deletions")))
        con.execute("INSERT INTO events (review_id, repo, pr, at, kind, detail) VALUES (?,?,?,?,?,?)",
                    (rid, meta["repo"], meta["pr"], now(), "build", json.dumps({"round": rnd})))
    con.close()
    return rnd


def _review_id(con: sqlite3.Connection, repo: str, pr: int) -> int | None:
    r = con.execute("SELECT id FROM reviews WHERE repo=? AND pr=? ORDER BY round DESC LIMIT 1", (repo, pr)).fetchone()
    return r["id"] if r else None


def record_page_event(repo: str, pr: int, kind: str, detail: dict | None = None, files: list[str] | None = None) -> None:
    """ページからの出来事。open / heartbeat / tab / ai / line / submit。
    heartbeat の files は、そのとき読んでいた step のファイル。実働時間をファイルに等分して足す"""
    con = connect()
    t = now()
    with con:
        rid = _review_id(con, repo, pr)
        if rid is None:
            return
        con.execute("INSERT INTO events (review_id, repo, pr, at, kind, detail) VALUES (?,?,?,?,?,?)",
                    (rid, repo, pr, t, kind, json.dumps(detail or {}, ensure_ascii=False)))
        if kind == "open":
            con.execute("UPDATE reviews SET opens = opens + 1, first_opened_at = COALESCE(first_opened_at, ?), last_activity_at = ? WHERE id=?", (t, t, rid))
        elif kind == "heartbeat":
            con.execute("UPDATE reviews SET active_sec = active_sec + ?, last_activity_at = ? WHERE id=?", (HEARTBEAT_SEC, t, rid))
            for path in files or []:
                con.execute("UPDATE files SET active_sec = active_sec + ? WHERE review_id=? AND path=?", (HEARTBEAT_SEC / len(files), rid, path))
        else:
            con.execute("UPDATE reviews SET last_activity_at = ? WHERE id=?", (t, rid))
        if kind == "ai" and detail and detail.get("fid"):
            built = con.execute("SELECT first_opened_at FROM reviews WHERE id=?", (rid,)).fetchone()["first_opened_at"]
            con.execute("UPDATE findings SET decision=?, final_badge=?, edited=?, decided_at=?, decided_after_sec=? WHERE review_id=? AND fid=?",
                        (detail.get("decision"), detail.get("badge"), int(bool(detail.get("edited"))), t, _secs(built, t), rid, detail["fid"]))
    con.close()


def record_posted(meta: dict, state: dict, event: str, url: str) -> None:
    con = connect()
    t = now()
    with con:
        rid = _review_id(con, meta["repo"], meta["pr"])
        if rid is None:
            return
        ai = state.get("ai", {})
        base = {f["id"]: f for f in meta["findings"]}
        acc = sum(1 for v in ai.values() if v.get("decision") == "accept")
        rej = sum(1 for v in ai.values() if v.get("decision") == "reject")
        edited = sum(1 for k, v in ai.items() if k in base and v.get("text") is not None and v.get("text") != base[k].get("body"))
        badge_changed = sum(1 for k, v in ai.items() if k in base and v.get("badge") and v.get("badge") != base[k]["badge"])
        lines = [v for v in state.get("lines", {}).values() if (v.get("text") or "").strip()]
        hb: dict[str, int] = {}
        for v in lines:
            hb[v.get("badge") or "imo"] = hb.get(v.get("badge") or "imo", 0) + 1
        con.execute("UPDATE reviews SET posted_at=?, event=?, post_url=?, accepted=?, rejected=?, undecided=?, edited=?, badge_changed=?, "
                    "human_comments=?, human_by_badge=?, summary_len=? WHERE id=?",
                    (t, event, url, acc, rej, len(meta["findings"]) - acc - rej, edited, badge_changed,
                     len(lines), json.dumps(hb), len(((state.get("submit") or {}).get("main") or {}).get("body") or ""), rid))
        for k, v in ai.items():
            if k in base:
                con.execute("UPDATE findings SET decision=?, final_badge=?, edited=? WHERE review_id=? AND fid=?",
                            (v.get("decision"), v.get("badge"), int(v.get("text") is not None and v.get("text") != base[k].get("body")), rid, k))
        con.execute("DELETE FROM human_comments WHERE review_id=?", (rid,))
        for v in lines:
            con.execute("INSERT INTO human_comments (review_id, path, area, line, badge, text_len) VALUES (?,?,?,?,?,?)",
                        (rid, v.get("file"), area_of(v.get("file")), v.get("line"), v.get("badge") or "imo", len(v.get("text") or "")))
        con.execute("INSERT INTO events (review_id, repo, pr, at, kind, detail) VALUES (?,?,?,?,?,?)",
                    (rid, meta["repo"], meta["pr"], t, "posted", json.dumps({"event": event})))
    con.close()


def record_seen(repo: str, pr: int, ticket: str, status: str | None) -> None:
    con = connect()
    t = now()
    with con:
        con.execute("INSERT INTO queue (repo, pr, ticket, first_seen_at, last_seen_at, last_status) VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT (repo, pr) DO UPDATE SET last_seen_at=excluded.last_seen_at, last_status=excluded.last_status, ticket=excluded.ticket",
                    (repo, pr, ticket, t, t, status))
    con.close()


def record_precheck(repo: str, pr: int, head: str, reason: str, comment_url: str | None) -> None:
    con = connect()
    with con:
        con.execute("INSERT INTO events (review_id, repo, pr, at, kind, detail) VALUES (?,?,?,?,?,?)",
                    (_review_id(con, repo, pr), repo, pr, now(), "precheck",
                     json.dumps({"head": head, "reason": reason, "comment_url": comment_url})))
    con.close()


def latest(repo: str, pr: int) -> dict | None:
    """その PR の最新ラウンドと、確信度別・バッジ別・未判断の数 (ボードに出す)"""
    con = connect()
    r = con.execute("SELECT * FROM reviews WHERE repo=? AND pr=? ORDER BY round DESC LIMIT 1", (repo, pr)).fetchone()
    if r is None:
        con.close()
        return None
    fs = con.execute("SELECT badge, confidence, decision FROM findings WHERE review_id=?", (r["id"],)).fetchall()
    con.close()
    by_badge: dict[str, int] = {}
    for f in fs:
        by_badge[f["badge"]] = by_badge.get(f["badge"], 0) + 1
    return {
        "round": r["round"], "findings": len(fs), "byBadge": by_badge,
        "lowConfidence": sum(1 for f in fs if (f["confidence"] or 5) <= 2),
        "undecided": sum(1 for f in fs if not f["decision"]),
        "activeMin": round((r["active_sec"] or 0) / 60),
    }


REPORT_SQL = {
    "PR ごと (新しい順)": """
      SELECT r.repo, r.pr, r.round, r.ticket, r.additions + r.deletions AS lines, r.changed_files AS files,
             r.ai_findings AS ai, r.accepted AS acc, r.rejected AS rej, r.undecided AS und, r.human_comments AS human,
             ROUND(r.active_sec / 60.0, 1) AS active_min, r.event,
             ROUND((julianday(r.posted_at) - julianday(r.first_opened_at)) * 24, 1) AS open_to_post_h,
             ROUND((julianday(r.first_opened_at) - julianday(q.first_seen_at)) * 24, 1) AS seen_to_open_h
      FROM reviews r LEFT JOIN queue q ON q.repo = r.repo AND q.pr = r.pr
      WHERE r.built_at >= datetime('now', ?) ORDER BY r.built_at DESC""",
    "確信度ごとの採用率": """
      SELECT f.confidence, COUNT(*) AS n, SUM(f.decision = 'accept') AS acc, SUM(f.decision = 'reject') AS rej,
             ROUND(100.0 * SUM(f.decision = 'accept') / NULLIF(SUM(f.decision IS NOT NULL), 0), 0) AS acc_pct,
             ROUND(AVG(f.decided_after_sec) / 60.0, 1) AS avg_min_to_decide
      FROM findings f JOIN reviews r ON r.id = f.review_id WHERE r.built_at >= datetime('now', ?)
      GROUP BY f.confidence ORDER BY f.confidence""",
    "バッジごとの採用率": """
      SELECT f.badge, COUNT(*) AS n, SUM(f.decision = 'accept') AS acc, SUM(f.edited) AS edited,
             SUM(f.final_badge IS NOT NULL AND f.final_badge != f.badge) AS badge_changed,
             ROUND(100.0 * SUM(f.decision = 'accept') / NULLIF(SUM(f.decision IS NOT NULL), 0), 0) AS acc_pct
      FROM findings f JOIN reviews r ON r.id = f.review_id WHERE r.built_at >= datetime('now', ?)
      GROUP BY f.badge ORDER BY n DESC""",
    "大きさごとの実働時間（本体の行数で分ける）": """
      SELECT CASE WHEN src_lines < 100 THEN '1: <100' WHEN src_lines < 400 THEN '2: <400'
                  WHEN src_lines < 1000 THEN '3: <1000' ELSE '4: 1000+' END AS size,
             COUNT(*) AS reviews, ROUND(AVG(src_lines)) AS avg_src, ROUND(AVG(test_lines)) AS avg_test,
             ROUND(AVG(active_sec) / 60.0, 1) AS avg_active_min,
             ROUND(SUM(active_sec) / 60.0 / NULLIF(SUM(src_lines + test_lines), 0) * 100, 1) AS min_per_100_lines,
             ROUND(AVG(1.0 * ai_findings), 1) AS avg_ai, ROUND(AVG(1.0 * human_comments), 1) AS avg_human
      FROM reviews WHERE active_sec > 0 AND built_at >= datetime('now', ?) GROUP BY size ORDER BY size""",
    "領域ごとの実働時間（ファイルを読んでいた時間）": """
      SELECT fl.area, fl.is_test, COUNT(DISTINCT fl.review_id) AS reviews, SUM(fl.additions + fl.deletions) AS lines,
             ROUND(SUM(fl.active_sec) / 60.0, 1) AS active_min,
             ROUND(SUM(fl.active_sec) / 60.0 / NULLIF(SUM(fl.additions + fl.deletions), 0) * 100, 1) AS min_per_100_lines
      FROM files fl JOIN reviews r ON r.id = fl.review_id WHERE r.built_at >= datetime('now', ?)
      GROUP BY fl.area, fl.is_test ORDER BY active_min DESC""",
    "AI が判断しづらい領域（業務領域・ファイルの領域ごと）": """
      SELECT COALESCE(f.domain, '(なし)') AS domain, COALESCE(f.area, '(PR 全体)') AS area, COUNT(*) AS ai,
             ROUND(AVG(f.confidence), 1) AS avg_conf, SUM(f.confidence <= 2) AS low_conf,
             ROUND(100.0 * SUM(f.decision = 'accept') / NULLIF(SUM(f.decision IS NOT NULL), 0), 0) AS acc_pct,
             (SELECT COUNT(*) FROM human_comments h JOIN reviews r2 ON r2.id = h.review_id
               WHERE h.area IS f.area AND r2.built_at >= datetime('now', ?)) AS human_in_area
      FROM findings f JOIN reviews r ON r.id = f.review_id WHERE r.built_at >= datetime('now', ?)
      GROUP BY domain, area ORDER BY low_conf DESC, avg_conf""",
    "観点ごとの確信度と採用率": """
      SELECT COALESCE(f.category, '(なし)') AS category, COUNT(*) AS n, ROUND(AVG(f.confidence), 1) AS avg_conf,
             SUM(f.confidence <= 2) AS low_conf,
             ROUND(100.0 * SUM(f.decision = 'accept') / NULLIF(SUM(f.decision IS NOT NULL), 0), 0) AS acc_pct
      FROM findings f JOIN reviews r ON r.id = f.review_id WHERE r.built_at >= datetime('now', ?)
      GROUP BY category ORDER BY n DESC""",
    "確信度が低い理由": """
      SELECT f.uncertainty, COUNT(*) AS n, ROUND(100.0 * SUM(f.decision = 'accept') / NULLIF(SUM(f.decision IS NOT NULL), 0), 0) AS acc_pct
      FROM findings f JOIN reviews r ON r.id = f.review_id
      WHERE f.confidence <= 2 AND r.built_at >= datetime('now', ?) GROUP BY f.uncertainty ORDER BY n DESC""",
    "要件の出どころごと（factory_spec = factory の job が組み立てたページ）": """
      SELECT COALESCE(r.req_source, '(なし)') AS req_source, COUNT(*) AS reviews, ROUND(AVG(1.0 * r.ai_findings), 1) AS avg_ai,
             ROUND(100.0 * SUM(r.accepted) / NULLIF(SUM(r.accepted + r.rejected), 0), 0) AS acc_pct,
             ROUND(AVG(1.0 * r.human_comments), 1) AS avg_human,
             ROUND(SUM(r.active_sec) / 60.0 / NULLIF(SUM(r.src_lines + r.test_lines), 0) * 100, 1) AS min_per_100_lines
      FROM reviews r WHERE r.built_at >= datetime('now', ?) GROUP BY req_source ORDER BY reviews DESC""",
    "人が足したコメントの領域（AI が拾えなかった箇所）": """
      SELECT COALESCE(h.area, '(不明)') AS area, h.badge, COUNT(*) AS n
      FROM human_comments h JOIN reviews r ON r.id = h.review_id WHERE r.built_at >= datetime('now', ?)
      GROUP BY area, h.badge ORDER BY n DESC""",
}


def report(days: int) -> None:
    con = connect()
    span = f"-{days} days"
    for title, sql in REPORT_SQL.items():
        rows = con.execute(sql, (span,) * sql.count("datetime('now', ?)")).fetchall()
        print(f"## {title}（直近 {days} 日）")
        if not rows:
            print("(なし)\n")
            continue
        cols = rows[0].keys()
        print("| " + " | ".join(cols) + " |")
        print("|" + "---|" * len(cols))
        for r in rows:
            print("| " + " | ".join("" if r[c] is None else str(r[c]) for c in cols) + " |")
        print()
    con.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seen"); s.add_argument("--repo", required=True); s.add_argument("--pr", type=int, required=True)
    s.add_argument("--ticket", required=True); s.add_argument("--status")
    p = sub.add_parser("precheck"); p.add_argument("--repo", required=True); p.add_argument("--pr", type=int, required=True)
    p.add_argument("--head", required=True); p.add_argument("--reason", required=True); p.add_argument("--comment-url")
    o = sub.add_parser("posted"); o.add_argument("--meta", type=pathlib.Path, required=True); o.add_argument("--state", type=pathlib.Path, required=True)
    o.add_argument("--event", required=True); o.add_argument("--url", required=True)
    r = sub.add_parser("report"); r.add_argument("--days", type=int, default=30)
    lt = sub.add_parser("latest"); lt.add_argument("--repo", required=True); lt.add_argument("--pr", type=int, required=True)
    a = ap.parse_args()
    if a.cmd == "seen":
        record_seen(a.repo, a.pr, a.ticket, a.status)
    elif a.cmd == "precheck":
        record_precheck(a.repo, a.pr, a.head, a.reason, a.comment_url)
    elif a.cmd == "posted":
        state = json.loads(a.state.read_text(encoding="utf-8")) if a.state.exists() else {}
        record_posted(json.loads(a.meta.read_text(encoding="utf-8")), state, a.event, a.url)
    elif a.cmd == "report":
        report(a.days)
    elif a.cmd == "latest":
        print(json.dumps(latest(a.repo, a.pr), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
