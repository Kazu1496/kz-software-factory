"""human-review の job から、pr-review のレビューページの材料を作る（factory/bin/job が使う）。

pr-review の Phase 0（要件を集める）を、Jira・Confluence を集め直さずに job に固定したものから作る:
  - requirements: spec（spec-v<N>/plan-*.md）の「やること（要約）」「受け入れ条件（タスクの AC）」「やらないこと」、
    問いの答え（answers/A-*.md）、台帳（open-questions.md の確定の行）。requirements_source は factory_spec
  - seeds: Phase 1-a（AI の指摘）の種。最後の round のレビュアーの Findings・Notes と approver の判断のパス、判断の記録（decisions.tsv）のパス

ページの作業フォルダは <job>/review-page/<task>/（content.json・review.data.json・meta・state・posted）。
ビルド（build-review-page.py --data-only）が書いた review.data.json を、ダッシュボードのレビュー画面が読む
（PR ごとのサーバは立てない）。移行前の job で pr-review の serve-review-page.py が配信しているページは
~/.claude/pr-review/pages/ の登録を読んで止める。
"""

import html
import json
import os
import re
import signal
from pathlib import Path

PR_URL = re.compile(r"github\.com/([^/]+/[^/]+)/pull/(\d+)")
NONE_MARKS = {"", "-", "—", "なし", "特になし"}


def pages_dir():
    override = os.environ.get("PR_REVIEW_PAGES_DIR")  # テスト用
    return Path(override) if override else Path.home() / ".claude" / "pr-review" / "pages"


def parse_pr(url):
    """PR の URL から (owner/repo, 番号)。dry-run など PR でなければ None。"""
    m = PR_URL.search(str(url or ""))
    return (m.group(1), int(m.group(2))) if m else None


def page_dir(job_dir, tid):
    return Path(job_dir) / "review-page" / tid


def page_data(job_dir, tid):
    """ダッシュボードのレビュー画面のデータ（ビルドが書く）。"""
    return page_dir(job_dir, tid) / "review.data.json"


# ---- Markdown の小さな読み取り 00000000-0000-4000-8000-000000000001----------


def sections(text):
    """見出し（## / ###）→ 本文。同じ見出しが 2 回あれば最初を採る。"""
    out, name, buf = {}, None, []
    for line in text.splitlines():
        m = re.match(r"^#{2,3}\s+(.+?)\s*$", line)
        if m:
            if name is not None and name not in out:
                out[name] = "\n".join(buf).strip()
            name, buf = m.group(1), []
        elif name is not None:
            buf.append(line)
    if name is not None and name not in out:
        out[name] = "\n".join(buf).strip()
    return out


def find_section(secs, *prefixes):
    for p in prefixes:
        for k, v in secs.items():
            if k.startswith(p):
                return v
    return None


def whole_section(text, prefix):
    """prefix で始まる見出し（## / ###）から、同じか浅い次の見出しまで。無ければ空。
    `##` なら ### の小見出しの中も含む（job・gate が plan を読むときと同じ範囲）。"""
    m = re.search(rf"^(#{{2,3}})[ \t]+{re.escape(prefix)}.*$", text, re.M)
    if not m:
        return ""
    body = text[m.end():]
    end = re.search(rf"^#{{2,{len(m.group(1))}}}[ \t]", body, re.M)
    return body[:end.start()] if end else body


def bullets(body):
    """トップレベルの箇条書き（- / * / 1.）を、続きの行を足した 1 件ずつに。"""
    items = []
    for line in (body or "").splitlines():
        m = re.match(r"^(?:[-*]|\d+\.)\s+(.*)$", line)
        if m:
            items.append(m.group(1).strip())
        elif items and line.startswith((" ", "\t")) and line.strip():
            items[-1] += " " + line.strip()
    return [i for i in items if i not in NONE_MARKS]


def table_rows(body):
    """Markdown の表の行（見出し・区切りを除く）をセルのリストで。"""
    rows = []
    for line in (body or "").splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
            continue
        rows.append(cells)
    return rows


def first_paragraph(body):
    para = []
    for line in (body or "").splitlines():
        if not line.strip():
            if para:
                break
            continue
        if line.startswith(("```", "|", "#")):
            if para:
                break
            continue
        para.append(line.strip())
    return " ".join(para)


def md_inline(text):
    """ページの要件欄はインライン HTML を受けるので、エスケープしてから `code`・**強調**・[リンク](url) だけ戻す。"""
    s = html.escape(text, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r"\1", s)  # ローカルの相対パスに飛ばさない
    return s


# ---- requirements 00000000-0000-4000-8000-000000000001-----------------------


def plan_requirements(plan_name, plan_text, acs):
    """plan 1 つから goal・done（タスクの AC だけ。受け入れ条件の表が無い refactor の plan は不変条件）・not_doing。"""
    secs = sections(plan_text)
    goal = first_paragraph(find_section(secs, "やること", "目的", "背景") or "")
    stem = Path(plan_name).stem
    done = []
    ac_rows = table_rows(whole_section(plan_text, "受け入れ条件"))
    for cells in ac_rows:
        if len(cells) >= 2 and cells[0] in acs:
            done.append({"text": md_inline(cells[1]), "src": f"{stem} {cells[0]}"})
    if not ac_rows:
        done = [{"text": md_inline(b), "src": f"{stem} 不変条件"}
                for b in bullets(whole_section(plan_text, "不変条件"))]
    not_doing = [md_inline(b) for b in bullets(whole_section(plan_text, "やらないこと"))]
    return goal, done, not_doing


def answer_context(answers_dir):
    out = []
    for path in sorted(Path(answers_dir).glob("A-*.md"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0)):
        text = path.read_text()
        qs = re.search(r"^QUESTIONS:\s*(.+)$", text, re.M)
        body = first_paragraph(sections(text).get("答え", ""))
        if body:
            out.append({"text": md_inline(body), "src": f"{path.stem}（{qs.group(1).strip() if qs else '問い'}）"})
    return out


def ledger_quotes(ledger_text):
    """台帳の「確定」の行を、要件タブの折りたたみ（quotes）に。"""
    rows = table_rows(ledger_text)
    if not rows:
        return []
    head = rows[0]
    try:
        i_id, i_q, i_state, i_dec = head.index("ID"), head.index("問い"), head.index("状態"), head.index("決定")
    except ValueError:
        return []
    out = []
    for cells in rows[1:]:
        if len(cells) != len(head) or cells[i_state] != "確定":
            continue
        out.append({"label": md_inline(f"台帳 {cells[i_id]}「{cells[i_q]}」"), "text": md_inline(cells[i_dec])})
    return out


def requirements(job, tid, job_dir, work_dir, fallback_goal=""):
    """タスクの PR の requirements（pr-review の content.json の形）。"""
    t = job["tasks"][tid]
    spec = Path(job_dir) / f"spec-v{job['spec_version']}"
    plan = spec / t["plan"]
    goal, done, not_doing = plan_requirements(t["plan"], plan.read_text() if plan.exists() else "", set(t["ac"]))
    ledger = Path(work_dir) / "open-questions.md"
    return {
        "goal": md_inline(goal or fallback_goal),
        "done": done,
        "not_doing": not_doing,
        "context": answer_context(Path(job_dir) / "answers"),
        "quotes": ledger_quotes(ledger.read_text()) if ledger.exists() else [],
    }


# ---- seeds（AI の指摘の種） 00000000-0000-4000-8000-000000000001----------


def first_line(path):
    try:
        with open(path) as f:
            return f.readline().strip()
    except OSError:
        return None


def seeds(job, tid, job_dir, approver_enabled):
    jd = Path(job_dir)
    rnd = job["review_round"]
    reviews, missing = [], []
    carried = job.get("review_carried") or {}
    carried = carried.get("by", {}) if carried.get("round") == rnd else {}
    for r in job["reviewers"]:
        path = jd / "review" / f"round-{carried.get(r, rnd)}" / f"review-{r}.md"
        if not path.exists():
            missing.append(r)
            continue
        secs = sections(path.read_text())
        reviews.append({"reviewer": r, "path": str(path), "verdict": first_line(path),
                        "findings": bullets(secs.get("Findings")), "notes": bullets(secs.get("Notes")),
                        "blast_radius": bullets(secs.get("波及の範囲"))})
    approve = jd / "approve" / f"round-{rnd}" / "decision.md"
    if not approve.exists() and (job.get("verified") or {}).get("approve"):  # 作り直しで APPROVE を引き継いだ
        approve = jd / "approve" / f"round-{job['verified']['approve']['round']}" / "decision.md"
    accept = sorted((jd / "acceptance").glob("round-*/result.md"), key=lambda p: int(p.parent.name.split("-")[1]))
    own = posts(jd, tid)
    previous_head = own[-1]["head"] if own else last_head_of_pr(jd, job["tasks"][tid].get("pr"))
    return {
        "review_round": rnd,
        "reviews": reviews,
        "missing_reviews": missing,
        # レビューの結果が揃っていないと種が足りない。そのときだけ差分全体から指摘を出す（pr-review の 1-a）
        "full_pass": bool(missing) or not reviews,
        "approve": {"path": str(approve), "decision": first_line(approve)} if approver_enabled and approve.exists() else None,
        "build": str(jd / "tasks" / tid / "build.md"),
        "pr_body": str(jd / "tasks" / tid / "pr-body.md"),
        "acceptance": str(accept[-1]) if accept else None,
        "feedback": [str(p) for p in sorted(jd.glob("feedback-*.md"))],
        "previous_head": previous_head,
        # 判断の記録（builder のタスクの分と approver の分）。ある分だけ
        "decisions": [str(d) for d in (jd / "tasks" / tid / "decisions.tsv", approve.parent / "decisions.tsv")
                      if d.exists()],
    }


# ---- 配信中のページ 00000000-0000-4000-8000-000000000001---------------------


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def registered(job_dir):
    """この job のページ（html が job フォルダの中）で、プロセスが生きている登録。[(登録のパス, 中身)]"""
    root = Path(job_dir).resolve()
    out = []
    d = pages_dir()
    if not d.is_dir():
        return out
    for path in d.glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        html_path = Path(str(data.get("html") or ""))
        if root in html_path.resolve().parents and _alive(data.get("pid")):
            out.append((path, data))
    return out


def stop_pages(job_dir, tid=None):
    """この job（tid を渡せばそのタスク）のページのサーバを止める。止めた PR の一覧を返す。

    serve-review-page.py は SIGTERM で登録を消して終わる。人が別に /pr-review で開いたページ（html が job の外）は止めない。
    """
    target = (page_dir(job_dir, tid) / "review.html").resolve() if tid else None
    stopped = []
    for path, d in registered(job_dir):
        if target and Path(d["html"]).resolve() != target:
            continue
        try:
            os.kill(int(d["pid"]), signal.SIGTERM)
        except (OSError, ValueError):
            continue
        stopped.append(f"{d.get('repo')}#{d.get('pr')}")
    return stopped


# ---- 投稿（pr-review のページの「PR に投稿する」の結果） --------------------

EVENT_LABELS = {"COMMENT": "Comment", "APPROVE": "Approve", "REQUEST_CHANGES": "Request changes"}
VERDICT_LABELS = {"fix": "直す", "ok": "OK", None: "未選択"}
BADGE_IMAGE = re.compile(r"^!\[[^\]]*\]\(https://img\.shields\.io/badge/review-([a-z]+)-[^)]*\)\s*")
# 人の指摘の直し方（feedback に添える）。next は次回以降でよいので直さない
FIX_RULES = ("must・imo・nits は直す。ask はコードで答える（直す）か、直さない理由を build.md に書く。next は直さない（次回以降）。"
             "担当パスの外を変えないと直せないなら、変えずに STATUS: BLOCKED にして、触りたいパスを理由に書く"
             "（設計セッションが plan の担当パスを広げて戻す）")
FIX_RULES_NEXT_TOO = FIX_RULES.replace("next は直さない（次回以降）", "next も直す（人が決めた）")


def posts(job_dir, tid):
    """review.posted.json の投稿（古い順）。"""
    path = page_dir(job_dir, tid) / "review.posted.json"
    try:
        out = json.loads(path.read_text()).get("posts", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [p for p in out if isinstance(p, dict) and p.get("head")]


def last_head_of_pr(job_dir, pr_url):
    """同じ work 置き場のほかの job が、同じ PR に最後に投稿した head。既存の PR に積む job の再レビューの起点。"""
    pr = parse_pr(pr_url)
    if not pr:
        return None
    found = []
    for path in Path(job_dir).parent.parent.glob("*/job/review-page/*/review.posted.json"):
        for post in posts(path.parent.parent.parent, path.parent.name):
            if parse_pr(post.get("url")) == pr:
                found.append(post)
    return max(found, key=lambda p: p.get("at") or "")["head"] if found else None


def post_key(post):
    return f"{post['head'][:12]}@{post.get('at', '')}"


def verdict_of(post):
    """fix（直してもらう。next も直すもの含む）/ ok / None（Comment で「このあと」が選ばれていない。人に聞く）。"""
    if post.get("intent") in ("fix", "fix_next", "ok"):
        return "fix" if post["intent"] == "fix_next" else post["intent"]
    return {"APPROVE": "ok", "REQUEST_CHANGES": "fix"}.get(post.get("event"))


def badge_of(body):
    """投稿した本文の 1 行目のバッジ画像から (バッジ, 残りの本文)。"""
    m = BADGE_IMAGE.match(body or "")
    if not m:
        return None, (body or "").strip()
    return m.group(1), (body or "")[m.end():].strip()


def post_summary(post, verdict=None):
    """1 行の要約: 種類（判定）とバッジの数。"""
    badges = post.get("badges") or {}
    counts = " / ".join(f"{k} {badges[k]}" for k in ("must", "ask", "nits", "imo", "next") if badges.get(k))
    v = verdict or verdict_of(post)
    return (f"{EVENT_LABELS.get(post.get('event'), post.get('event'))}（{VERDICT_LABELS.get(v, v)}）"
            + (f": {counts}" if counts else ""))


def comment_paths(post):
    return sorted({c["path"] for c in (post.get("review") or {}).get("comments", []) if c.get("path")})


def outside_owned(post, owned):
    """行コメントのファイルのうち、担当パスの外のもの。"""
    import fnmatch
    return [p for p in comment_paths(post) if not any(fnmatch.fnmatch(p, pat) for pat in owned)]


def needs_next_choice(post):
    """「直す」の投稿で、next も直すのかが決まっていないもの。バッジが next だけか、バッジの記録が無い
    （古いページ。next だけかを確かめられない）。「next も直してもらう」（fix_next）を選んだ投稿は決まっている。"""
    if verdict_of(post) != "fix" or post.get("intent") == "fix_next":
        return False
    badges = post.get("badges")
    if not badges:
        return True
    return bool(badges.get("next")) and not any(badges.get(k) for k in ("must", "ask", "nits", "imo"))


def feedback_text(tid, pr_url, post, owned, next_too=False):
    """投稿した原文を、そのタスクへの作り直しの指摘（feedback-<k>.md の 1 節）にする。本文は書き換えない。
    next_too: 人が next も直すと決めた（ページの「next も直してもらう」か、take-review の <task>=fix）。"""
    review = post.get("review")
    rules = FIX_RULES_NEXT_TOO if next_too or post.get("intent") == "fix_next" else FIX_RULES
    lines = [f"## {tid}: PR レビューの指摘（{post_summary(post, 'fix')}）", "",
             f"- PR: {pr_url}", f"- 投稿: {post.get('url') or '（URL なし）'}（head {post['head'][:7]}・{post.get('at', '')}）",
             f"- 担当パス: {', '.join(owned)}", "", f"直し方: {rules}", ""]
    if review is None:
        lines += ["投稿の原文が記録に無い（ページが原文を残す前の版で投稿した）。投稿の URL を開いて読む。", ""]
        return "\n".join(lines)
    body = (review.get("body") or "").strip()
    if body:
        lines += ["### 全体コメント", "", body, ""]
    for c in review.get("comments") or []:
        badge, text = badge_of(c.get("body"))
        span = f"{c['start_line']}-{c['line']}" if c.get("start_line") else f"{c['line']}"
        side = "（変更前）" if c.get("side") == "LEFT" else ""
        lines += [f"### [{badge or 'imo'}] {c['path']}:{span}{side}", "", text, ""]
    if not body and not review.get("comments"):
        lines += ["（本文なし）", ""]
    return "\n".join(lines)
