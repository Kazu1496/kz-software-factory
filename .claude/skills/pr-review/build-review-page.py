#!/usr/bin/env python3
"""Generic regression contract; fixtures are fictional."""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.parse

TEMPLATE = pathlib.Path(__file__).with_name("template.html")


def _repo_flag(repo: str) -> list[str]:
    # リポジトリ外（scratchpad 等）から実行しても gh が対象を見失わないように -R を付ける
    return ["-R", repo]


def gh_json(pr: int, fields: str, repo: str) -> dict:
    out = subprocess.run(
        ["gh", "pr", "view", str(pr), *_repo_flag(repo), "--json", fields],
        check=True, capture_output=True, text=True,
    ).stdout
    return json.loads(out)


def gh_diff(pr: int, repo: str) -> str:
    return subprocess.run(
        ["gh", "pr", "diff", str(pr), *_repo_flag(repo)], check=True, capture_output=True, text=True,
    ).stdout


def split_diff(diff: str) -> dict[str, str]:
    """ファイルパス -> そのファイルの diff 全文（diff --git 行を含む）"""
    parts: dict[str, str] = {}
    current: list[str] = []
    path: str | None = None
    for line in diff.split("\n"):
        m = re.match(r"^diff --git a/(.+?) b/(.+)$", line)
        if m:
            if path is not None:
                parts[path] = "\n".join(current)
            path = m.group(2)
            current = [line]
        else:
            current.append(line)
    if path is not None:
        parts[path] = "\n".join(current)
    return parts


def gh_file_at(repo: str, path: str, ref: str) -> str:
    """PR の head 時点のファイル全文。Markdown を差分ではなく整形して読ませるために使う"""
    return subprocess.run(
        ["gh", "api", "-H", "Accept: application/vnd.github.raw",
         f"repos/{repo}/contents/{urllib.parse.quote(path)}?ref={ref}"],
        check=True, capture_output=True, text=True,
    ).stdout


def split_title(title: str) -> tuple[str, str]:
    """PR タイトルを (先頭の [n/m] 表記, 本文) に分ける。Conventional Commits の type(scope): は落とす"""
    m = re.match(r"^\s*(\[[^\]]+\])?\s*(?:[a-z]+(?:\([^)]*\))?!?:\s*)?(.*)$", title)
    return (m.group(1) or ""), (m.group(2) or title).strip()


def common_dir(paths: list[str]) -> str:
    dirs = [os.path.dirname(p) for p in paths]
    prefix = os.path.commonpath(dirs) if len(dirs) > 1 else dirs[0]
    return prefix + "/" if prefix else ""


def escape_html(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def escape_script_close(s: str) -> str:
    """text/plain のスクリプトブロックを閉じてしまう </script を逃がす (タグ名は大文字小文字を区別しない)。JS 側で戻す"""
    return re.sub(r"</(script)", r"<\\/\1", s, flags=re.IGNORECASE)


class ContentError(Exception):
    pass


def _expect(cond: bool, msg: str) -> None:
    if not cond:
        raise ContentError(msg)


def _str_list(v: object, where: str) -> None:
    _expect(isinstance(v, list) and all(isinstance(x, str) for x in v), f"{where} は文字列の配列にしてください")


def _keys(d: object, allowed: set[str], required: set[str], where: str) -> None:
    _expect(isinstance(d, dict), f"{where} はオブジェクトにしてください")
    unknown = set(d) - allowed  # type: ignore[arg-type]
    _expect(not unknown, f"{where} に未知のキーがあります: {sorted(unknown)} (使えるのは {sorted(allowed)})")
    missing = required - set(d)  # type: ignore[arg-type]
    _expect(not missing, f"{where} に必須のキーがありません: {sorted(missing)}")


def validate_requirements(req: object) -> None:
    """キーの打ち間違いや型違いを黙って描くと「記載なし」等の誤った表示になるので、描く前に止める"""
    _keys(req, {"goal", "done", "not_doing", "context", "quotes"}, {"goal", "done", "not_doing"}, "requirements")
    assert isinstance(req, dict)
    _expect(isinstance(req["goal"], str) and req["goal"].strip() != "", "requirements.goal は空でない文字列にしてください")
    _expect(isinstance(req["done"], list) and len(req["done"]) > 0, "requirements.done は 1 件以上の配列にしてください")
    for i, d in enumerate(req["done"]):
        _keys(d, {"text", "src"}, {"text"}, f"requirements.done[{i}]")
    _str_list(req["not_doing"], "requirements.not_doing")
    for i, c in enumerate(req.get("context", [])):
        _keys(c, {"text", "src"}, {"text"}, f"requirements.context[{i}]")
    for i, q in enumerate(req.get("quotes", [])):
        _keys(q, {"label", "text"}, {"label", "text"}, f"requirements.quotes[{i}]")


def validate_trace(trace: object, done_count: int) -> None:
    _keys(trace, {"rows", "unlisted", "conflicts"}, {"rows", "conflicts"}, "trace")
    assert isinstance(trace, dict)
    _expect(isinstance(trace["rows"], list) and len(trace["rows"]) > 0, "trace.rows は 1 件以上の配列にしてください")
    for i, r in enumerate(trace["rows"]):
        where = f"trace.rows[{i}]"
        required = {"done", "where", "check", "status"}
        _keys(r, {"done", "req", "where", "check", "status", "status_note"}, required, where)
        _expect(isinstance(r["done"], int) and 1 <= r["done"] <= done_count,
                f"{where}.done は requirements.done の番号 (1〜{done_count}) にしてください: {r['done']!r}")
        _expect(r["status"] in TRACE_STATUS, f"{where}.status が不正です: {r['status']!r} (使えるのは {', '.join(TRACE_STATUS)})")
        _str_list(r["where"], f"{where}.where")
        _expect(isinstance(r["check"], str), f"{where}.check は文字列にしてください")
    _str_list(trace.get("unlisted", []), "trace.unlisted")
    _str_list(trace["conflicts"], "trace.conflicts")


def render_src(src: str | None) -> str:
    return f' <span class="src">{escape_html(src)}</span>' if src else ""


def render_trace_cells(r: dict | None, part: str) -> str:
    if r is None:
        return '<td class="ai none" colspan="3">AI のトレースなし</td>'
    where = "".join(f"<code>{escape_html(w)}</code>" for w in r["where"]) or "—"
    note = f'<p class="tr-note">{r["status_note"]}</p>' if r.get("status_note") else ""
    return (
        f'<td class="ai where">{part}{where}</td><td class="ai">{r["check"] or "—"}</td>'
        f'<td class="ai st"><span class="chip">{TRACE_STATUS[r["status"]]}</span>{note}</td>'
    )


def render_trace_extras(trace: dict) -> str:
    out = []
    if trace.get("unlisted"):
        items = "".join(f"<li>{x}</li>" for x in trace["unlisted"])
        out.append(f'<div class="tr-extra"><h3>要件に書かれていない変更</h3><ul>{items}</ul></div>')
    conflicts = "".join(f"<li>{x}</li>" for x in trace["conflicts"]) or '<li class="none">なし</li>'
    out.append(f'<div class="tr-extra"><h3>やらないことへの抵触</h3><ul>{conflicts}</ul></div>')
    return "".join(out)


def render_requirements(req: dict, trace: dict | None) -> str:
    """要件を「目的 1 文 → 完了条件の表 (AI のトレース付き) | やらないこと・前提・原文」の決まった型で描く。
    完了条件とトレースを別々に出すと同じ条件が 2 回並ぶので、trace の行は done 番号で完了条件の行に寄せる"""
    rows_by_done: dict[int, list[dict]] = {}
    for r in (trace or {}).get("rows", []):
        rows_by_done.setdefault(r["done"], []).append(r)
    body = []
    for i, d in enumerate(req["done"], start=1):
        rows = rows_by_done.get(i) or [None]
        span = f' rowspan="{len(rows)}"' if len(rows) > 1 else ""
        for k, r in enumerate(rows):
            part = f'<span class="part">{r["req"]}</span>' if r and r.get("req") and len(rows) > 1 else ""
            lead = (f'<td class="n"{span}>{i}</td><td class="cond"{span}>{d["text"]}{render_src(d.get("src"))}</td>'
                    if k == 0 else "")
            body.append(f"<tr>{lead}{render_trace_cells(r, part) if trace else ''}</tr>")
    head_ai = ('<th class="ai">実装箇所</th><th class="ai">確認方法</th><th class="ai">状態</th>' if trace else "")
    group = ('<tr class="grp"><th colspan="2"></th><th colspan="3" class="ai">AI が独立に追った対応</th></tr>' if trace else "")
    table = (f'<div class="tbl-wrap"><table class="req-table"><thead>{group}<tr><th class="n">#</th><th>完了条件</th>{head_ai}</tr></thead>'
             f'<tbody>{"".join(body)}</tbody></table></div>')
    main = table + (render_trace_extras(trace) if trace else "")

    not_doing = "".join(f"<li>{x}</li>" for x in req["not_doing"]) or '<li class="none">記載なし</li>'
    side = [f'<div class="req-box"><h3>やらないこと</h3><ul>{not_doing}</ul></div>']
    if req.get("context"):
        items = "".join(f'<li>{c["text"]}{render_src(c.get("src"))}</li>' for c in req["context"])
        side.append(f'<div class="req-box"><h3>前提</h3><ul class="ctx">{items}</ul></div>')
    for q in req.get("quotes", []):
        side.append(
            f'<details class="quote"><summary>原文: {escape_html(q["label"])}</summary>'
            f'<blockquote>{q["text"]}</blockquote></details>'
        )
    return (f'<p class="goal">{req["goal"]}</p>'
            f'<div class="req-layout"><div class="req-main">{main}</div><div class="req-side">{"".join(side)}</div></div>')


TRACE_STATUS = {
    "ok": "実装あり・テストあり",
    "no_test": "実装あり・テストなし",
    "missing": "対応なし",
    "ask": "要求元確認",
    "out_of_scope": "PR の範囲外",
}


CHANGE_KIND = {"add": "追加", "modify": "変更", "remove": "削除"}
DIAGRAM_KIND = {"container": "Container 図", "component": "Component 図", "dynamic": "Dynamic 図"}


def _step_refs(v: object, where: str, step_count: int) -> None:
    _expect(isinstance(v, list) and all(isinstance(n, int) and 1 <= n <= step_count for n in v),
            f"{where} は steps の番号 (1〜{step_count}) の配列にしてください")


def validate_overview(ov: object, step_count: int, done_count: int) -> None:
    _keys(ov, {"request", "agreement", "approach", "alternatives", "diagrams", "data", "interfaces"},
          {"request", "agreement", "approach", "diagrams", "data", "interfaces"}, "overview")
    assert isinstance(ov, dict)
    _keys(ov["request"], {"text", "src"}, {"text"}, "overview.request")
    _keys(ov["agreement"], {"text", "done"}, {"text"}, "overview.agreement")
    if "done" in ov["agreement"]:
        refs = ov["agreement"]["done"]
        _expect(isinstance(refs, list) and all(isinstance(n, int) and 1 <= n <= done_count for n in refs),
                f"overview.agreement.done は requirements.done の番号 (1〜{done_count}) の配列にしてください")
    _expect(isinstance(ov["approach"], list) and len(ov["approach"]) > 0, "overview.approach は 1 件以上の配列にしてください")
    for i, a in enumerate(ov["approach"]):
        _keys(a, {"text", "steps"}, {"text", "steps"}, f"overview.approach[{i}]")
        _step_refs(a["steps"], f"overview.approach[{i}].steps", step_count)
    for i, a in enumerate(ov.get("alternatives", [])):
        _keys(a, {"text", "reason", "src"}, {"text", "reason"}, f"overview.alternatives[{i}]")
    _expect(isinstance(ov["diagrams"], list), "overview.diagrams は配列にしてください")
    for i, d in enumerate(ov["diagrams"]):
        _keys(d, {"kind", "title", "mermaid"}, {"kind", "title", "mermaid"}, f"overview.diagrams[{i}]")
        _expect(d["kind"] in DIAGRAM_KIND, f"overview.diagrams[{i}].kind が不正です: {d['kind']!r} (使えるのは {', '.join(DIAGRAM_KIND)})")
    _expect(isinstance(ov["data"], list), "overview.data は配列にしてください (変更が無ければ [])")
    for i, d in enumerate(ov["data"]):
        _keys(d, {"table", "column", "change", "type", "nullable", "default", "migration", "existing"},
              {"table", "change"}, f"overview.data[{i}]")
        _expect(d["change"] in CHANGE_KIND, f"overview.data[{i}].change は {', '.join(CHANGE_KIND)} のどれかにしてください")
    _expect(isinstance(ov["interfaces"], list), "overview.interfaces は配列にしてください (変更が無ければ [])")
    for i, x in enumerate(ov["interfaces"]):
        _keys(x, {"kind", "name", "change", "detail", "steps"}, {"kind", "name", "change"}, f"overview.interfaces[{i}]")
        _expect(x["change"] in CHANGE_KIND, f"overview.interfaces[{i}].change は {', '.join(CHANGE_KIND)} のどれかにしてください")
        if "steps" in x:
            _step_refs(x["steps"], f"overview.interfaces[{i}].steps", step_count)


def render_step_links(nums: list[int], labels: list[str]) -> str:
    return "".join(
        f'<a class="steplink" href="#s{n:02d}" data-step="s{n:02d}"><span class="n">{n:02d}</span>{escape_html(labels[n - 1])}</a>'
        for n in nums
    )


def render_overview(ov: dict, labels: list[str], order_note: str) -> str:
    """全体像を「要求 → 合意 → 方針 → 構造 → データ → 外部との約束事 → 読む順番」の順に描く。
    なぜの説明を先に、何を変えたかを後に置く (コードを読めば何をしているかは分かるが、なぜかは分からない)"""
    def section(n: int, title: str, body: str) -> str:
        return (f'<section class="ov-sec"><h3 class="ov-h"><span class="ov-n">{n}</span>{title}</h3>'
                f'<div class="ov-body">{body}</div></section>')

    out = [section(1, "要求", f'<p class="ov-lead">{ov["request"]["text"]}{render_src(ov["request"].get("src"))}</p>')]

    agree = f'<p>{ov["agreement"]["text"]}</p>'
    if ov["agreement"].get("done"):
        refs = "・".join(str(n) for n in ov["agreement"]["done"])
        agree += f'<p class="ov-refs">要件タブの完了条件 <a href="#" data-goto="req">{refs}</a></p>'
    out.append(section(2, "合意", agree))

    items = "".join(f'<li><p>{a["text"]}</p><div class="ov-steps">{render_step_links(a["steps"], labels)}</div></li>'
                    for a in ov["approach"])
    approach = f'<ol class="ov-approach">{items}</ol>'
    if ov.get("alternatives"):
        alts = "".join(f'<li><strong>{a["text"]}</strong>: {a["reason"]}{render_src(a.get("src"))}</li>' for a in ov["alternatives"])
        approach += f'<div class="ov-alt"><h4>採らなかった案</h4><ul>{alts}</ul></div>'
    out.append(section(3, "方針", approach))

    figs = []
    for d in ov["diagrams"]:
        c4 = d["kind"] != "dynamic"
        legend = ('<ul class="legend"><li><span class="sw added"></span>追加</li><li><span class="sw changed"></span>変更</li>'
                  '<li><span class="sw removed"></span>削除</li><li><span class="sw same"></span>変更なし</li>'
                  '<li class="hint">[ ] は C4 の要素の種類</li></ul>') if c4 else ""
        figs.append(f'<figure class="ov-fig"><figcaption><span class="kind">{DIAGRAM_KIND[d["kind"]]}</span>{escape_html(d["title"])}</figcaption>'
                    f'<div class="diagram"><pre class="mermaid"{" data-c4" if c4 else ""}>{d["mermaid"]}</pre></div>{legend}</figure>')
    out.append(section(4, "構造の変化", "".join(figs) or '<p class="none">構造の変化なし</p>'))

    if ov["data"]:
        rows = "".join(
            f'<tr><td><code>{escape_html(d["table"])}</code></td><td><code>{escape_html(d.get("column", "—"))}</code></td>'
            f'<td><span class="chg {d["change"]}">{CHANGE_KIND[d["change"]]}</span></td><td><code>{escape_html(d.get("type", "—"))}</code></td>'
            f'<td>{"可" if d.get("nullable") else "不可" if "nullable" in d else "—"}</td><td><code>{escape_html(str(d.get("default", "—")))}</code></td>'
            f'<td>{"<code>" + escape_html(d["migration"]) + "</code>" if d.get("migration") else "—"}</td><td>{d.get("existing", "—")}</td></tr>'
            for d in ov["data"])
        data = ('<div class="tbl-wrap"><table><thead><tr><th>テーブル</th><th>カラム</th><th>変更</th><th>型</th><th>NULL</th>'
                f'<th>既定値</th><th>migration</th><th>既存データへの影響</th></tr></thead><tbody>{rows}</tbody></table></div>')
    else:
        data = '<p class="none">データの変更なし</p>'
    out.append(section(5, "データの変化", data))

    if ov["interfaces"]:
        rows = "".join(
            f'<tr><td>{escape_html(x["kind"])}</td><td><code>{escape_html(x["name"])}</code></td>'
            f'<td><span class="chg {x["change"]}">{CHANGE_KIND[x["change"]]}</span></td><td>{x.get("detail", "")}</td>'
            f'<td>{render_step_links(x.get("steps", []), labels)}</td></tr>'
            for x in ov["interfaces"])
        ifs = ('<div class="tbl-wrap"><table><thead><tr><th>種類</th><th>名前</th><th>変更</th><th>内容</th><th>step</th></tr></thead>'
               f'<tbody>{rows}</tbody></table></div>')
    else:
        ifs = '<p class="none">外部との約束事の変更なし</p>'
    out.append(section(6, "外部との約束事の変化", ifs))

    out.append(section(7, "読む順番", f'<p>{order_note}</p><button type="button" class="btn primary" data-goto="files">ファイルを読み始める</button>'))
    return "".join(out)


BADGES = {
    "must": "修正必須",
    "ask": "質問・確認",
    "nits": "細かい指摘",
    "imo": "意見・提案",
    "next": "次回以降",
}


CATEGORIES = {
    "requirement": "要件の過不足",
    "rule": "業務ルール・ドメイン知識",
    "bug": "バグ・データ不整合",
    "permission": "権限・セキュリティ",
    "impact": "既存の呼び出し元への影響",
    "failure": "失敗時の振る舞い",
    "test": "テスト",
    "consistency": "既存実装との食い違い",
    "readability": "命名・可読性",
    "other": "その他",
}

UNCERTAINTY = {
    "business_rule": "業務ルールがコード・ドキュメントから読み取れない",
    "requirement_gap": "要件に書かれていない",
    "runtime_data": "実データ・設定に依る",
    "external": "外部システム・他リポの振る舞いに依る",
    "intent": "作者の意図が読み取れない",
    "other": "その他",
}


def commentable_lines(diff: str) -> dict[str, set[int]]:
    """1 ファイルの diff から、GitHub がレビューコメントを受け付ける行を side ごとに返す。
    R = 変更後 (追加行・文脈行) / L = 変更前 (削除行・文脈行)。テンプレートの renderDiff と同じ規則で数える"""
    out: dict[str, set[int]] = {"R": set(), "L": set()}
    old = new = 0
    in_hunk = False
    for line in diff.split("\n"):
        m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
        if m:
            old, new, in_hunk = int(m.group(1)), int(m.group(2)), True
            continue
        if not in_hunk or line == "" or line.startswith("diff --git "):
            in_hunk = False
            continue
        c = line[0]
        if c == "+":
            out["R"].add(new); new += 1
        elif c == "-":
            out["L"].add(old); old += 1
        elif c == " ":
            out["R"].add(new); out["L"].add(old); new += 1; old += 1
    return out


def validate_ai_findings(items: object, by_path: dict[str, str]) -> None:
    _expect(isinstance(items, list), "ai_findings は配列にしてください (指摘が無ければ [])")
    assert isinstance(items, list)
    cache: dict[str, dict[str, set[int]]] = {}
    for i, f in enumerate(items):
        where = f"ai_findings[{i}]"
        _keys(f, {"path", "line", "side", "start_line", "badge", "confidence", "category", "domain", "uncertainty",
                  "title", "body", "why_html"},
              {"badge", "confidence", "category", "title", "body"}, where)
        _expect(f["category"] in CATEGORIES, f"{where}.category が不正です: {f['category']!r} (使えるのは {', '.join(CATEGORIES)})")
        _expect("domain" not in f or (isinstance(f["domain"], str) and 0 < len(f["domain"]) <= 30),
                f"{where}.domain は 30 文字以内の文字列にしてください")
        _expect(isinstance(f["confidence"], int) and 1 <= f["confidence"] <= 5,
                f"{where}.confidence は 1〜5 の整数にしてください (1 = 確信なし・人に見てほしい / 5 = コードで裏付けた): {f.get('confidence')!r}")
        if f["confidence"] <= 2:
            _expect(f.get("uncertainty") in UNCERTAINTY,
                    f"{where}: confidence が 2 以下のときは uncertainty に迷いの理由を付けてください (使えるのは {', '.join(UNCERTAINTY)})")
        _expect(f["badge"] in BADGES, f"{where}.badge が不正です: {f['badge']!r} (使えるのは {', '.join(BADGES)})")
        _expect(isinstance(f["title"], str) and f["title"].strip() != "", f"{where}.title は空でない文字列にしてください")
        _expect(isinstance(f["body"], str) and f["body"].strip() != "", f"{where}.body は空でない文字列にしてください")
        if "path" not in f:
            _expect("line" not in f and "start_line" not in f, f"{where}: line を付けるときは path も付けてください")
            continue
        _expect("line" in f, f"{where}: path を付けるときは line も付けてください (PR 全体への指摘なら両方省く)")
        _expect(f["path"] in by_path, f"{where}.path が差分にありません: {f['path']!r}")
        side = f.get("side", "R")
        _expect(side in ("R", "L"), f"{where}.side は R か L にしてください")
        lines = cache.setdefault(f["path"], commentable_lines(by_path[f["path"]]))[side]
        _expect(isinstance(f["line"], int) and f["line"] in lines,
                f"{where}: {f['path']}:{f['line']} ({side}) は差分に含まれない行です。差分の行に付け直すか、path / line を省いて PR 全体への指摘にしてください")
        if "start_line" in f:
            _expect(isinstance(f["start_line"], int) and f["start_line"] < f["line"] and f["start_line"] in lines,
                    f"{where}.start_line は line より前の、差分に含まれる行にしてください")


def ai_findings_out(items: list) -> list[dict]:
    """ページへ渡す形。id は state のキーになるので並び順で振る (再ビルドで指摘を足すときは末尾に足す)"""
    out = []
    for i, f in enumerate(items, start=1):
        out.append({
            "id": f"a{i:02d}", "path": f.get("path"), "line": f.get("line"), "side": f.get("side", "R"),
            "start_line": f.get("start_line"), "badge": f["badge"], "confidence": f["confidence"],
            "category": f["category"], "domain": f.get("domain"), "uncertainty": f.get("uncertainty"),
            "title": f["title"], "body": f["body"],
            "why": f.get("why_html", ""),
        })
    return out

def changed_old_lines(diff: str) -> dict[str, list[tuple[int, int]]]:
    """compare の diff から、ファイルごとに「前回の head 側で書き換わった行の範囲」を返す (hunk の変更前の範囲)"""
    out: dict[str, list[tuple[int, int]]] = {}
    for path, text in split_diff(diff).items():
        for m in re.finditer(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@", text, flags=re.M):
            start, count = int(m.group(1)), int(m.group(2) or 1)
            out.setdefault(path, []).append((start, start + max(count, 1) - 1))
    return out


def build_rereview(repo: str, pr: int, prev: str, head: str) -> dict:
    """再レビュー用。前回の head からの差分と、前回までに自分が付けた行コメントがどうなったか"""
    result: dict = {"previous": prev, "head": head, "diff": "", "error": "", "comments": [], "stats": {}}
    try:
        result["diff"] = subprocess.run(
            ["gh", "api", "-H", "Accept: application/vnd.github.diff", f"repos/{repo}/compare/{prev}...{head}"],
            check=True, capture_output=True, text=True).stdout
    except subprocess.CalledProcessError:
        result["error"] = "前回の head が今のブランチの履歴に無いため、前回からの差分を出せません (force push や rebase の後)。ファイルのタブで全体を読んでください。"
    me = subprocess.run(["gh", "api", "user", "--jq", ".login"], check=True, capture_output=True, text=True).stdout.strip()
    raw = json.loads(subprocess.run(["gh", "api", "--paginate", "--slurp", f"repos/{repo}/pulls/{pr}/comments"],
                                    check=True, capture_output=True, text=True).stdout)
    comments = [c for page in raw for c in page] if raw and isinstance(raw[0], list) else raw
    replies: dict[int, list[dict]] = {}
    for c in comments:
        if c.get("in_reply_to_id"):
            replies.setdefault(c["in_reply_to_id"], []).append(c)
    changed = changed_old_lines(result["diff"])
    files_changed = set(split_diff(result["diff"]))
    for c in comments:
        if c.get("in_reply_to_id") or (c.get("user") or {}).get("login") != me:
            continue
        line = c.get("original_line") or c.get("line")
        near = any(a - 3 <= (line or 0) <= b + 3 for a, b in changed.get(c["path"], []))
        if c.get("line") is None:
            status = "outdated"
        elif near:
            status = "changed"
        elif c["path"] in files_changed:
            status = "file"
        else:
            status = "same"
        result["comments"].append({
            "path": c["path"], "line": line, "url": c["html_url"], "body": c["body"], "status": status,
            "at": c["created_at"],
            "replies": [{"who": (r.get("user") or {}).get("login", ""), "body": r["body"], "at": r["created_at"]}
                        for r in sorted(replies.get(c["id"], []), key=lambda r: r["created_at"])],
        })
    st: dict[str, int] = {}
    for c in result["comments"]:
        st[c["status"]] = st.get(c["status"], 0) + 1
    result["stats"] = st
    result["files"] = sorted(files_changed)
    return result


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    data_only = "--data-only" in args
    args = [a for a in args if a != "--data-only"]
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    content_path = pathlib.Path(args[0])
    content = json.loads(content_path.read_text(encoding="utf-8"))
    factory_path = content_path.with_name("factory.json")
    if factory_path.exists():  # factory が組み立てるページ: factory が入れた欄（pr・requirements など）を上に重ねる
        content = {**content, **json.loads(factory_path.read_text(encoding="utf-8"))}
    out_path = pathlib.Path(args[1])
    pr = int(content["pr"])
    repo = content["repo"]

    meta = gh_json(pr, "title,author,baseRefName,additions,deletions,files,url,headRefOid", repo)
    by_path = split_diff(gh_diff(pr, repo))
    stats = {f["path"]: (f["additions"], f["deletions"]) for f in meta["files"]}

    try:
        validate_requirements(content["requirements"])
        done_count = len(content["requirements"]["done"])
        if "trace" in content:
            validate_trace(content["trace"], done_count)
        validate_overview(content["overview"], len(content["steps"]), done_count)
        validate_ai_findings(content.get("ai_findings", []), by_path)
    except (ContentError, KeyError) as e:
        print(f"ERROR: content.json: {e}", file=sys.stderr)
        return 1
    findings = ai_findings_out(content.get("ai_findings", []))
    rereview = build_rereview(repo, pr, content["previous_head"], meta["headRefOid"]) if content.get("previous_head") else None
    md_with_findings = {f["path"] for f in findings if f["path"] and f["path"].endswith(".md")}

    steps_out = []
    blocks = []
    raw: dict[str, str] = {}  # 差分・.md の原文（data.json 用。html は script ブロックに埋め込む）
    covered: set[str] = set()
    for i, step in enumerate(content["steps"], start=1):
        n = f"{i:02d}"
        files = step["files"]
        texts = []
        add = dele = 0
        for f in files:
            if f not in by_path:
                print(f"ERROR: 差分に無いパスです: {f}", file=sys.stderr)
                return 1
            texts.append(by_path[f])
            a, d = stats.get(f, (0, 0))
            add += a
            dele += d
            covered.add(f)
        raw[f"d{n}"] = "\n\n".join(texts)
        # text/plain のスクリプトブロックを閉じてしまう唯一の並びを逃がす（JS 側で戻す）
        body = escape_script_close(raw[f"d{n}"])
        blocks.append(f'<script type="text/plain" id="d{n}">\n{body}\n</script>')
        # .md は head の全文も埋め込み、テンプレート側で整形表示を既定にする（.md 以外は差分のまま）
        md = []
        for k, f in enumerate(files, start=1):
            if f.endswith(".md") and "\ndeleted file mode" not in by_path[f]:
                raw[f"m{n}_{k}"] = gh_file_at(repo, f, meta["headRefOid"])
                src = escape_script_close(raw[f"m{n}_{k}"])
                blocks.append(f'<script type="text/plain" id="m{n}_{k}">\n{src}\n</script>')
                md.append({"id": f"m{n}_{k}", "file": f, "isNew": "\nnew file mode" in by_path[f]})
        steps_out.append({
            "id": f"s{n}", "diff": f"d{n}", "label": step["label"],
            "dir": common_dir(files),
            "names": " + ".join(os.path.relpath(f, common_dir(files) or ".") for f in files),
            "add": add, "del": dele, "md": md,
            # AI の指摘は差分の行に出すので、指摘が付いた .md は差分表示で開く
            "mdDiffFirst": any(f in md_with_findings for f in files),
            "summary": step.get("summary_html", ""),
        })

    uncovered = sorted(set(by_path) - covered)
    for f in uncovered:
        print(f"WARN: どの step にも入っていない変更ファイル: {f}", file=sys.stderr)
    orphan = [f["id"] for f in findings if f["path"] and f["path"] not in covered]
    if orphan:
        print(f"ERROR: どの step にも入っていないファイルへの AI の指摘: {orphan}", file=sys.stderr)
        return 1

    tag, h1 = split_title(meta["title"])
    eyebrow = " · ".join(x for x in [f"PR #{pr}", tag, content.get("ticket", "")] if x)
    asks = content.get("author_asks_html", "").strip()
    labels = [st["label"] for st in content["steps"]]
    overview = render_overview(content["overview"], labels, content.get("order_note_html", ""))
    requirements = render_requirements(content["requirements"], content.get("trace"))
    page = {
        "pr": pr, "repo": repo, "url": meta["url"], "author": meta["author"]["login"],
        "selfPr": bool(content.get("self_pr")), "badges": BADGES, "head": meta["headRefOid"],
        "factoryJob": content.get("factory_job") or None,
        "categories": CATEGORIES, "uncertainty": UNCERTAINTY,
    }

    # 画面用のデータ（factory のダッシュボードのレビュー画面）。テンプレートに流し込むものと同じ中身
    data = {
        "title": content["title"], "eyebrow": eyebrow, "h1": h1, "pr_url": meta["url"], "author": meta["author"]["login"],
        "base": meta["baseRefName"], "additions": meta["additions"], "deletions": meta["deletions"], "file_count": len(meta["files"]),
        "requirements_html": requirements, "overview_html": overview, "author_asks_html": asks,
        "page": page, "steps": steps_out, "findings": findings, "rereview": rereview, "texts": raw,
    }
    data_path = out_path.with_suffix(".data.json")
    tmp = data_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, data_path)

    html = TEMPLATE.read_text(encoding="utf-8")
    replacements = {
        "{{TITLE}}": escape_html(content["title"]),
        "{{EYEBROW}}": escape_html(eyebrow),
        "{{H1}}": escape_html(h1),
        "{{PR_URL}}": meta["url"],
        "{{AUTHOR}}": escape_html(meta["author"]["login"]),
        "{{BASE}}": escape_html(meta["baseRefName"]),
        "{{ADDITIONS}}": str(meta["additions"]),
        "{{DELETIONS}}": str(meta["deletions"]),
        "{{FILE_COUNT}}": str(len(meta["files"])),
        "{{REQUIREMENTS}}": requirements,
        "{{AUTHOR_ASKS}}": asks,
        "{{AUTHOR_ASKS_HIDDEN}}": "" if asks else "hidden",
        "{{OVERVIEW}}": overview,
        "{{DIFF_BLOCKS}}": "\n\n".join(blocks),
        "{{STEPS_JSON}}": json.dumps(steps_out, ensure_ascii=False).replace("</", "<\\/"),
        "{{FINDINGS_JSON}}": json.dumps(findings, ensure_ascii=False).replace("</", "<\\/"),
        "{{PAGE_JSON}}": json.dumps(page, ensure_ascii=False).replace("</", "<\\/"),
        "{{REREVIEW_JSON}}": json.dumps(rereview, ensure_ascii=False).replace("</", "<\\/"),
    }
    # 1 回で置き換える。順に置き換えると、差し込んだ差分や要件の中の {{...}} まで後のキーで置き換わる
    leftover = sorted(set(re.findall(r"\{\{[A-Z0-9_]+\}\}", html)) - set(replacements))
    html = re.sub(r"\{\{[A-Z0-9_]+\}\}", lambda m: replacements.get(m.group(0), m.group(0)), html)
    if leftover:
        print(f"ERROR: 置換されなかったプレースホルダ: {leftover}", file=sys.stderr)
        return 1

    if not data_only:
        out_path.write_text(html, encoding="utf-8")

    # 計測: ページの要約を隣に書き、SQLite にラウンドを記録する (失敗してもページは使えるので止めない)
    run_meta = {
        "repo": repo, "pr": pr, "ticket": content.get("ticket"), "author": meta["author"]["login"],
        "head": meta["headRefOid"], "previous_head": content.get("previous_head"), "self_pr": bool(content.get("self_pr")),
        "factory_job": content.get("factory_job") or None,
        "additions": meta["additions"], "deletions": meta["deletions"], "files": [f["path"] for f in meta["files"]],
        "steps": len(steps_out),
        "step_files": {st["id"]: step["files"] for st, step in zip(steps_out, content["steps"])},
        # 行コメントを付けられる行（side ごと）。投稿の前に、差分に無い行へのコメントを止めるのに使う
        "diff_lines": {path: {side: sorted(nums) for side, nums in commentable_lines(text).items()}
                       for path, text in by_path.items()},
        "file_details": [{"path": f["path"], "additions": f["additions"], "deletions": f["deletions"],
                          "is_new": "\nnew file mode" in by_path.get(f["path"], "")} for f in meta["files"]],
        "requirements_source": content.get("requirements_source"),
        "done_count": len(content["requirements"]["done"]),
        "trace_gaps": sum(1 for r in (content.get("trace") or {}).get("rows", []) if r["status"] in ("missing", "ask", "no_test")),
        "findings": [{"id": f["id"], "badge": f["badge"], "confidence": f["confidence"], "path": f["path"],
                      "line": f["line"], "side": f["side"], "start_line": f["start_line"],
                      "category": f["category"], "domain": f["domain"], "uncertainty": f["uncertainty"],
                      "body": f["body"], "body_len": len(f["body"])} for f in findings],
    }
    meta_path = out_path.with_suffix(".meta.json")
    try:
        sys.path.insert(0, str(pathlib.Path(__file__).parent))
        import metrics  # noqa: E402  (同梱の計測モジュール)
        run_meta["built_at"] = metrics.now()
        run_meta["round"] = metrics.record_build(run_meta)
    except Exception as e:  # noqa: BLE001
        print(f"WARN: 計測を記録できませんでした: {e}", file=sys.stderr)
    meta_path.write_text(json.dumps(run_meta, ensure_ascii=False, indent=2), encoding="utf-8")
    written = data_path if data_only else out_path
    print(f"{written}: steps={len(steps_out)} files={len(covered)}/{len(by_path)} ai_findings={len(findings)} bytes={written.stat().st_size}")
    return 1 if uncovered else 0


if __name__ == "__main__":
    sys.exit(main())
