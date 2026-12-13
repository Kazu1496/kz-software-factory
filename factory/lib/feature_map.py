#!/usr/bin/env python3
"""パックの受け入れの機能マップ（products/<名前>/acceptance/features/）の書式を確かめる。

書式の正は products/acceptance-map.md。ここでは機械で見られることだけを見る:
- 索引（README.md）のリンクと、機能のファイルが 1 対 1（漏れ・余り・重複・切れたリンクが無い）
- 機能のファイルは H1 → 説明の段落 → 決まった 4 つの H2 がこの順
- 「## 動かし方」は「前提:」で始まる

使い方: python3 factory/lib/feature_map.py <features のディレクトリ>...
問題が無ければ 0、あれば 1 と stderr に 1 行ずつ。
"""
import re
import sys
from pathlib import Path

SECTIONS = ["中身", "行き方（利用者の目線）", "動かし方", "注意"]
LINK = re.compile(r"\]\(\./([^)#]+\.md)\)")


def check_feature(path):
    errors = []
    lines = path.read_text().splitlines()
    body = [l for l in lines if l.strip()]
    if not body or not body[0].startswith("# "):
        return [f"{path}: 1 行目が H1（# 機能名）でない"]
    if len(body) < 2 or body[1].startswith("#"):
        errors.append(f"{path}: H1 の下に、利用者から見た振る舞いの段落が無い")
    heads = [l[3:].strip() for l in lines if l.startswith("## ")]
    if heads != SECTIONS:
        errors.append(f"{path}: H2 が {' / '.join(SECTIONS)} の順でない（今: {' / '.join(heads) or 'なし'}）")
    if "動かし方" in heads:
        i = lines.index("## 動かし方")
        rest = [l for l in lines[i + 1:] if l.strip()]
        if not rest or not rest[0].startswith("前提:"):
            errors.append(f"{path}: 「## 動かし方」が「前提:」で始まっていない")
    return errors


def check_dir(d):
    d = Path(d)
    index = d / "README.md"
    if not index.exists():
        return [f"{d}: 索引の README.md が無い"]
    links = LINK.findall(index.read_text())
    errors = []
    seen = set()
    for name in links:
        if name in seen:
            errors.append(f"{index}: 索引に重複: {name}")
        seen.add(name)
        if not (d / name).exists():
            errors.append(f"{index}: 切れたリンク: {name}")
    files = {p.name for p in d.glob("*.md") if p.name != "README.md"}
    for name in sorted(files - seen):
        errors.append(f"{index}: 索引に無い機能のファイル: {name}")
    for name in sorted(files):
        errors.extend(check_feature(d / name))
    return errors


def main(argv):
    if not argv:
        print(__doc__.strip().splitlines()[-2], file=sys.stderr)
        return 2
    errors = [e for d in argv for e in check_dir(d)]
    for e in errors:
        print(e, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
