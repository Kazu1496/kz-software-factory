#!/usr/bin/env python3
"""仕様の変更が、関係する文書（PRD・SRS・DD・Jira・PR の説明・操作マニュアル・plan）に行き渡ったかを機械判定する（センサー）。

仕様が変わるたびに直す場所が多く、どこかに古い記述が残る（TASK-6524 で PRD・SRS と実装がずれ、
後から一括で直す回が要った）。変更ごとに 1 行、文書ごとに「済 / 不要 / 未」を書き、「未」が残れば NG にする。

使い方: scripts/harness/spec-sync.py <spec-changes.md> [--work <slug>]
  --work を付けると、work の列がある行は、その work（と、work が空の DD 全体の行）だけを判定する。
  ほかの work の行の「未」は警告として表示するだけで NG にしない（#326）。work の列が無い表・値が無い行は全体で見る。
  factory-design で work を閉じる前、仕様の変更を反映し終えたと言う前に実行する。factory/bin/job advance done も流す。
  ファイルが無ければ「変更なし」として OK。

spec-changes.md の「## 変更ログ」の表:
  | 日付 | 変更 | 根拠 | <文書 1> | <文書 2> | ... |
  - 文書の列の値は「済」「不要」「未」のどれかで始める（「済 v29」「不要（記述なし）」のように後ろに補足を書いてよい）
  - 空欄は「未」と同じに扱う（書き忘れを通さない）
  - 任意の列「work」（文書の列ではない）に work の slug を書く（複数は , か 、 区切り。空は DD 全体の変更）

終了コード: 0 = 未反映なし / 1 = 未反映あり（一覧を表示）/ 2 = 引数・書式エラー
"""

import re
import sys

STATES = ("済", "不要", "未")


def work_names(cell):
    return [w.rsplit("/", 1)[-1] for w in re.split(r"[,、\s]+", cell) if w]


def main():
    args = sys.argv[1:]
    work = None
    if len(args) == 3 and args[1] == "--work":
        work = args[2]
        args = args[:1]
    if len(args) != 1:
        print(__doc__.split("\n\n")[2], file=sys.stderr)
        return 2
    path = args[0]
    try:
        text = open(path, encoding="utf-8").read()
    except FileNotFoundError:
        print(f"OK: 仕様の変更の記録が無い（変更なし）: {path}")
        return 0

    m = re.search(r"^## 変更ログ\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        print(f"NG: 「## 変更ログ」の節が無い: {path}", file=sys.stderr)
        return 2
    rows = [l for l in m.group(1).splitlines() if l.startswith("|")]
    rows = [r for r in rows if not re.fullmatch(r"\|[\s:|-]+\|?", r)]
    if not rows:
        print(f"OK: 変更ログに行が無い: {path}")
        return 0
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    header, body = cells[0], cells[1:]
    if header[:3] != ["日付", "変更", "根拠"] or len(header) < 4:
        print("NG: 表の見出しは「| 日付 | 変更 | 根拠 | <文書>... |」にする", file=sys.stderr)
        return 2
    work_col = header.index("work") if "work" in header[3:] else None
    docs = [(i, d) for i, d in enumerate(header) if i >= 3 and i != work_col]
    if not docs:
        print("NG: 表に文書の列が無い", file=sys.stderr)
        return 2

    pending, others, bad = [], [], []
    for row in body:
        if len(row) != len(header):
            bad.append(f"列の数が見出しと違う: | {' | '.join(row)} |")
            continue
        owners = work_names(row[work_col]) if work_col is not None else []
        foreign = work is not None and bool(owners) and work not in owners
        for i, doc in docs:
            value = row[i]
            state = next((s for s in STATES if value.startswith(s)), None)
            label = f"{row[0]} {row[1]} → {doc}"
            if value == "" or state == "未":
                if foreign:
                    others.append(f"{label}（work: {row[work_col]}）")
                else:
                    pending.append(label)
            elif state is None and not foreign:
                bad.append(f"{row[0]} {row[1]} の「{doc}」が「済 / 不要 / 未」で始まっていない: {value}")

    if others:
        print(f"WARN: ほかの work の行に反映が済んでいない文書がある（{len(others)} 件。この job の done は止めない）:")
        for o in others:
            print(f"  - {o}")
    for b in bad:
        print(f"NG: {b}")
    if pending:
        print(f"NG: 反映が済んでいない文書がある（{len(pending)} 件）:")
        for p in pending:
            print(f"  - {p}")
    if bad or pending:
        return 1
    print(f"OK: {len(body)} 件の変更が、{len(docs)} 種類の文書すべてに反映済み（または不要）: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
