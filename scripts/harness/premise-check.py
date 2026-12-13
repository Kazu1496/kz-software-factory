#!/usr/bin/env python3
"""Generic workflow validation and measurement utility. See function contracts below."""

import re
import sys

EVIDENCE = re.compile(
    r"[\w./-]+\.\w+:\d+"  # file:line
    r"|\b[0-9a-f]{7,40}\b"  # commit
    r"|#\d+"  # PR / issue
    r"|https?://\S+"  # URL
    r"|`[^`]+`"  # 実行したコマンド
)


def check(path):
    try:
        text = open(path, encoding="utf-8").read()
    except FileNotFoundError:
        return [f"plan が無い: {path}"]
    m = re.search(r"^## 外部前提の確認\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        return [f"{path}: 「## 外部前提の確認」の節が無い"]
    rows = [l for l in m.group(1).splitlines() if l.startswith("|")]
    rows = [r for r in rows if not re.fullmatch(r"\|[\s:|-]+\|?", r)]
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    if not cells or cells[0][:3] != ["前提", "確かめた場所", "結果"]:
        return [f"{path}: 表の見出しは「| 前提 | 確かめた場所 | 結果 |」にする"]
    body = cells[1:]
    if not body:
        return [f"{path}: 外部前提の表に行が無い（前提が無いなら「なし」の行に理由を書く）"]
    errors = []
    for row in body:
        if len(row) < 3:
            errors.append(f"{path}: 列が足りない: {' | '.join(row)}")
            continue
        premise, where, result = row[0], row[1], row[2]
        if premise == "なし":
            if not where:
                errors.append(f"{path}: 「なし」の行に理由が無い")
            continue
        if not where:
            errors.append(f"{path}: 確かめた場所が空: {premise}")
        elif not EVIDENCE.search(where):
            errors.append(f"{path}: 確かめた場所が根拠の形になっていない（file:line・コミット・#PR・URL・`コマンド`）: {premise} → {where}")
        if not result:
            errors.append(f"{path}: 結果が空: {premise}")
    return errors


def main():
    if len(sys.argv) < 2:
        print("usage: premise-check.py <plan.md>...", file=sys.stderr)
        return 2
    errors = [e for p in sys.argv[1:] for e in check(p)]
    for e in errors:
        print(f"NG: {e}")
    if errors:
        return 1
    print(f"OK: 外部前提は確かめた場所つきで書かれている: {' '.join(sys.argv[1:])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
