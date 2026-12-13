#!/usr/bin/env python3
"""notes（知識）の量を測る。ファイルごとの文字数と上限、合計、壊れた相対リンクを出す。

使い方: scripts/harness/notes-size.py [--markdown]
  --markdown: PR の本文に貼れる表で出す
終了コード: 0 = 上限内でリンク切れなし / 1 = 上限超過かリンク切れがある

_archive/ と design-docs/ は数えない（エージェントが普段読まない・コミットされない）。
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOTES = ROOT / "notes"
# 1 ファイルの上限（文字数）。超えたら分けるか削る
FILE_LIMIT = 6000
FILE_LIMIT_OVERRIDES = {"notes/harness/README.md": 8000}
# notes 全体（_archive を除く）の上限
TOTAL_LIMIT = 60000
LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")


def targets():
    for p in sorted(NOTES.rglob("*.md")):
        rel = p.relative_to(ROOT).as_posix()
        if "/_archive/" in rel or "/design-docs/" in rel or "/runs/" in rel:
            continue
        yield p, rel


def main():
    markdown = "--markdown" in sys.argv[1:]
    rows, broken, total = [], [], 0
    for p, rel in targets():
        text = p.read_text(encoding="utf-8")
        n = len(text)
        total += n
        limit = FILE_LIMIT_OVERRIDES.get(rel, FILE_LIMIT)
        rows.append((rel, n, limit))
        for m in LINK.finditer(text):
            target = m.group(1)
            if re.match(r"^[a-z]+:", target):
                continue
            if not (p.parent / target).resolve().exists():
                broken.append(f"{rel} → {target}")
    over = [r for r in rows if r[1] > r[2]]

    if markdown:
        print(f"| 合計（_archive 除く） | {total:,} 字 / 上限 {TOTAL_LIMIT:,} 字 |")
        print("|---|---|")
        for rel, n, limit in sorted(rows, key=lambda r: -r[1])[:10]:
            mark = " ⚠️ 上限超過" if n > limit else ""
            print(f"| `{rel}` | {n:,} 字 / {limit:,}{mark} |")
        if broken:
            print("\nリンク切れ:\n" + "\n".join(f"- `{b}`" for b in broken))
    else:
        for rel, n, limit in sorted(rows, key=lambda r: -r[1]):
            print(f"{n:7,} / {limit:,}  {rel}{'  ← 上限超過' if n > limit else ''}")
        print(f"--- 合計 {total:,} / {TOTAL_LIMIT:,} 字（{len(rows)} ファイル。_archive・design-docs を除く）")
        if broken:
            print("--- リンク切れ")
            for b in broken:
                print(f"    {b}")
    return 1 if over or broken or total > TOTAL_LIMIT else 0


if __name__ == "__main__":
    sys.exit(main())
