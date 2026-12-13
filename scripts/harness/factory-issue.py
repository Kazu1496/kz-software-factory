#!/usr/bin/env python3
"""factory の課題（失敗の記録・介入の計測から見えた改善の種）を、このワークスペースの GitHub Issues に書く。

同じ課題は fingerprint（fp）で見分け、Issue を重ねて作らない。本文に `<!-- factory-fp: <fp> -->` を埋める。

  scripts/harness/factory-issue.py labels                         ラベルをそろえる（無いものだけ作る）
  scripts/harness/factory-issue.py upsert --fp <fp> --title <t> --body-file <f> [--kind incident|metrics]
                                          [--fix sensor|guide] [--auto-pr] [--dry-run]
      fp の Issue が無ければ作る。開いていれば本文を「再発」のコメントで足し、recurring を付ける。
      閉じていれば（塞いだはずが再発した）開き直してコメントし、recurring を付ける。
      --auto-pr は auto-pr ラベルを付ける（.github/workflows/factory-improve.yml が改善 PR を作る）
  scripts/harness/factory-issue.py list [--json]                  factory の Issue の一覧（fp・状態・URL）

`gh` はワークスペースのルートで動かす（origin のリポに書く）。
作った Issue の fp と番号は `.dev/factory-issues.json`（環境変数 FACTORY_ISSUE_CACHE で変えられる）にも書く。
`gh issue list` は作った直後の Issue を返さないことがあり、find() は一覧とキャッシュの両方を見る。
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FP = re.compile(r"<!-- factory-fp: (\S+) -->")
LABELS = {
    "factory": ("0e8a16", "factory・ハーネスの課題"),
    "kind:incident": ("d93f0b", "エージェントの逸脱・手戻り・人の訂正（旧 incidents.md）"),
    "kind:metrics": ("1d76db", "介入の計測（factory/bin/insights）から見えた改善の種"),
    "fix:sensor": ("5319e7", "スクリプト・hook・テストで塞ぐ"),
    "fix:guide": ("c5def5", "スキル・エージェント定義・ルールの指示で塞ぐ"),
    "auto-pr": ("fbca04", "付けると Actions（factory-improve）が改善 PR を作る"),
    "recurring": ("b60205", "同じ fingerprint の課題が 2 回以上起きた（センサーを優先する）"),
}


def gh(*args, input=None, check=True):
    r = subprocess.run(["gh", *args], cwd=ROOT, input=input, capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.exit(f"gh {' '.join(args[:3])} が失敗: {r.stderr.strip()}")
    return r.stdout


def ensure_labels():
    have = {d["name"] for d in json.loads(gh("label", "list", "--limit", "200", "--json", "name"))}
    made = []
    for name, (color, desc) in LABELS.items():
        if name not in have:
            gh("label", "create", name, "--color", color, "--description", desc)
            made.append(name)
    return made


def issues():
    raw = gh("issue", "list", "--label", "factory", "--state", "all", "--limit", "500",
             "--json", "number,title,state,url,body,labels,comments")
    out = []
    for d in json.loads(raw):
        m = FP.search(d.get("body") or "")
        out.append({"number": d["number"], "title": d["title"], "state": d["state"], "url": d["url"],
                    "fp": m.group(1) if m else None, "labels": [lb["name"] for lb in d["labels"]],
                    "comments": len(d.get("comments") or [])})
    return out


def cache_path():
    return Path(os.environ.get("FACTORY_ISSUE_CACHE") or ROOT / ".dev" / "factory-issues.json")


def cache_load():
    try:
        d = json.loads(cache_path().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def cache_put(fp, number):
    d = cache_load()
    d[fp] = number
    p = cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n")


def view(number):
    """番号から Issue を 1 件読む（一覧に出ないあいだも読める）。読めなければ None。"""
    r = subprocess.run(["gh", "issue", "view", str(number), "--json", "number,title,state,url,body,labels,comments"],
                       cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        return None
    d = json.loads(r.stdout)
    m = FP.search(d.get("body") or "")
    return {"number": d["number"], "title": d["title"], "state": d["state"], "url": d["url"],
            "fp": m.group(1) if m else None, "labels": [lb["name"] for lb in d["labels"]],
            "comments": len(d.get("comments") or [])}


def find(fp):
    hits = [i for i in issues() if i["fp"] == fp]
    cached = cache_load().get(fp)
    if cached is not None and all(i["number"] != cached for i in hits):
        v = view(cached)  # 一覧の反映が遅れているあいだの Issue
        if v and v["fp"] == fp:
            hits.append(v)
    hits.sort(key=lambda i: (i["state"] != "OPEN", -i["number"]))  # 開いているもの、新しいものを先に
    return hits[0] if hits else None


def upsert(fp, title, body, kind, fix, auto_pr, dry_run):
    if not re.fullmatch(r"[a-z0-9][a-z0-9:._-]{2,80}", fp):
        sys.exit(f"fp は英小文字・数字・:._- で: {fp!r}")
    labels = ["factory", f"kind:{kind}"] + ([f"fix:{fix}"] if fix else []) + (["auto-pr"] if auto_pr else [])
    hit = find(fp)
    if hit is None:
        full = f"{body.rstrip()}\n\n<!-- factory-fp: {fp} -->\n"
        if dry_run:
            return f"作る（dry-run）: {title} [{', '.join(labels)}]"
        url = gh("issue", "create", "--title", title, "--body-file", "-", *sum((["--label", lb] for lb in labels), []),
                 input=full).strip()
        number = int(url.rstrip("/").rsplit("/", 1)[-1])
        cache_put(fp, number)
        v = view(number)  # 作った直後に本文の fp を確かめる
        if v is None or v["fp"] != fp:
            sys.exit(f"作った Issue #{number} の本文で fp {fp} を確かめられなかった: {url}")
        return f"作った: {url}"
    reopened = hit["state"] != "OPEN"
    note = ("**再発**（閉じたあとに同じ種が起きた。塞ぎ方が効いていない）" if reopened else "**再発**（同じ種がもう一度起きた）")
    comment = f"{note}\n\n{body.strip()}\n"
    if dry_run:
        return f"{'開き直して' if reopened else ''}コメントする（dry-run）: #{hit['number']} {hit['title']}"
    if reopened:
        gh("issue", "reopen", str(hit["number"]))
    gh("issue", "comment", str(hit["number"]), "--body-file", "-", input=comment)
    add = ["recurring"] + [lb for lb in labels if lb not in hit["labels"] and lb.startswith(("fix:", "auto-pr"))]
    gh("issue", "edit", str(hit["number"]), *sum((["--add-label", lb] for lb in add), []))
    return f"{'開き直して' if reopened else ''}再発を足した: {hit['url']}"


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("labels")
    up = sub.add_parser("upsert")
    up.add_argument("--fp", required=True)
    up.add_argument("--title", required=True)
    up.add_argument("--body-file", required=True)
    up.add_argument("--kind", choices=["incident", "metrics"], default="incident")
    up.add_argument("--fix", choices=["sensor", "guide"])
    up.add_argument("--auto-pr", action="store_true")
    up.add_argument("--dry-run", action="store_true")
    ls = sub.add_parser("list")
    ls.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "labels":
        made = ensure_labels()
        print(f"作ったラベル: {', '.join(made)}" if made else "ラベルはそろっている")
    elif a.cmd == "upsert":
        body = Path(a.body_file).read_text() if a.body_file != "-" else sys.stdin.read()
        if not body.strip():
            sys.exit("本文が空")
        if not a.dry_run:
            ensure_labels()
        print(upsert(a.fp, a.title, body, a.kind, a.fix, a.auto_pr, a.dry_run))
    else:
        found = issues()
        if a.json:
            print(json.dumps([{k: v for k, v in i.items()} for i in found], ensure_ascii=False, indent=2))
        else:
            for i in found:
                print(f"#{i['number']} {i['state']:6} {i['fp'] or '-':40} {i['title']}")


if __name__ == "__main__":
    main(sys.argv[1:])
