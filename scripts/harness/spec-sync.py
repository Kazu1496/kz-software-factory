#!/usr/bin/env python3
"""Generic regression contract; fixtures are fictional."""

import re
import sys

STATES = ("済", "不要", "未")


def main():
    if len(sys.argv) != 2:
        print("Usage: scripts/harness/spec-sync.py <spec-changes.md>", file=sys.stderr)
        sys.exit(2)
    path = sys.argv[1]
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
    docs = header[3:]

    pending, bad = [], []
    for row in body:
        if len(row) != len(header):
            bad.append(f"列の数が見出しと違う: | {' | '.join(row)} |")
            continue
        for doc, value in zip(docs, row[3:]):
            state = next((s for s in STATES if value.startswith(s)), None)
            if value == "" or state == "未":
                pending.append(f"{row[0]} {row[1]} → {doc}")
            elif state is None:
                bad.append(f"{row[0]} {row[1]} の「{doc}」が「済 / 不要 / 未」で始まっていない: {value}")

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
