#!/usr/bin/env python3
"""notes/harness/incidents.md の「まだ塞いでいないもの」の表と、「記録」のうち塞ぎ終えていないものを、
GitHub Issues（label: factory, kind:incident）に移す。一度きりの移行用。

  scripts/harness/incidents-to-issues.py [<incidents.md>]           移す候補を出すだけ（dry-run）
  scripts/harness/incidents-to-issues.py [<incidents.md>] --apply   Issue を作る（同じ fp の Issue があれば作らない）

fp は incident:<日付>-<要約の短いハッシュ>。何度流しても同じ Issue を重ねて作らない。
状態が「対応済み」「反映済み」「見送り」で始まる記録は移さない（塞いだもの）。
"""

import hashlib
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("factory_issue", ROOT / "scripts" / "harness" / "factory-issue.py")
FI = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(FI)

DONE = re.compile(r"^(対応済み|反映済み|見送り)(?!\s*/)")


def fp_of(date, title):
    return f"incident:{date}-{hashlib.sha1(title.encode()).hexdigest()[:8]}"


def fix_of(text):
    """塞ぎ方の文から、センサーかガイドかを推す（両方あればセンサー。2 回目以降はセンサーを優先する決まり）。"""
    if re.search(r"センサー|hook|\.py|pre-commit", text):
        return "sensor"
    if re.search(r"ガイド|定義|手順|スキル", text):
        return "guide"  # 「スクリプトは bash で書く（ガイド）」のように、スクリプトの話でも指示で塞ぐもの
    if re.search(r"スクリプト", text):
        return "sensor"
    return None


def parse(text):
    out = []
    table = re.search(r"^## まだ塞いでいないもの.*?\n(.*?)(?=^## )", text, re.S | re.M)
    if table:
        for line in table.group(1).splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) != 3 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[0]):
                continue
            date, what, plan = cells
            out.append({
                "fp": fp_of(date, what), "date": date, "title": what, "fix": fix_of(plan),
                "body": f"## 起きたこと\n{what}\n\n## 塞ぐ案\n{plan}\n\n"
                        f"## 出どころ\nincidents.md の「まだ塞いでいないもの」（{date}。詳細は `notes/harness/_archive/incidents-2026.md` の同じ日付）",
            })
    records = text.split("\n## 記録", 1)
    if len(records) == 2:
        for block in re.split(r"^### ", records[1], flags=re.M)[1:]:
            head, _, rest = block.partition("\n")
            m = re.match(r"(\d{4}-\d{2}-\d{2}) (.+)", head.strip())
            if not m:
                continue
            state = re.search(r"^- 状態: (.+)$", rest, re.M)
            if state and DONE.match(state.group(1).strip()):
                continue
            date, title = m.groups()
            fixline = re.search(r"^- 塞ぎ方[:：](.+)$", rest, re.M)
            out.append({
                "fp": fp_of(date, title), "date": date, "title": title,
                "fix": fix_of(fixline.group(1)) if fixline else None,
                "body": rest.strip() + f"\n\n---\n出どころ: incidents.md の記録（{date}）",
            })
    return out


def main(argv):
    apply = "--apply" in argv
    paths = [a for a in argv if not a.startswith("--")]
    path = Path(paths[0]) if paths else ROOT / "notes" / "harness" / "incidents.md"
    items = parse(path.read_text())
    have = {i["fp"] for i in FI.issues()}
    if apply:
        FI.ensure_labels()
    made = skipped = 0
    for it in items:
        title = f"{it['date']} {it['title']}"
        if len(title) > 120:
            title = title[:117] + "…"
        if it["fp"] in have:
            skipped += 1
            continue
        if apply:
            print(FI.upsert(it["fp"], title, it["body"], "incident", it["fix"], False, False))
        else:
            print(f"[{it['fix'] or '-':6}] {title}")
        made += 1
    print(f"\n{'作った' if apply else '作る候補'}: {made} 件 / もうある: {skipped} 件")


if __name__ == "__main__":
    main(sys.argv[1:])
