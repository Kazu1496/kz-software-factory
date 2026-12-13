#!/usr/bin/env python3
"""投稿前に PR が更新されたレビューページを、新しい head に合わせて作り直す。

  python3 rebase-review.py <content.json> <review.html> [--to <sha>]   # --to は試すとき用（既定は PR の今の head）

ページを作った head（<html>.meta.json の head）から今の head までの差分を見て、AI の指摘の行
（path / line / start_line）を新しい head の行番号に付け替え、同じパスへ再ビルドする。
指摘の並び順は変えないので、ページで決めた採否（state の ai.a01 …）はそのまま残る。
人の行コメント（state の lines）の行も同じ差分で付け替える（付け替えられないものはそのまま残し、投稿の前に
「差分に無い行」として止まる）。更新で増えたファイルは末尾の step「更新で増えたファイル」に入れる。

state を書き換えるので、ページのサーバを止めてから呼ぶ（サーバは state を持ったまま上書きするため）。

終了コード:
  0  作り直した（または head が変わっていなかった）
  2  付け替えられない指摘がある（該当行が消えた・変わった・ファイルが消えた）。AI に読み直させる
  3  今の head が前の head の続きではない（force push・rebase）。AI に読み直させる
  4  ビルドに失敗した

変更前（削除行・side L）に付いた指摘は、base が同じなら行番号も同じなので付け替えない。
"""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def gh_json(*args: str):
    out = subprocess.run(["gh", *args], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def map_line(patch: str, n: int) -> int | None:
    """旧ファイルの n 行目が新ファイルの何行目か。行そのものが消えた・書き換わったら None"""
    offset = 0
    old = new = 0
    in_hunk = False
    for raw in patch.splitlines():
        m = HUNK_RE.match(raw)
        if m:
            if in_hunk:
                offset = new - old
            old, new = int(m.group(1)), int(m.group(2))
            if n < old:
                return n + offset
            in_hunk = True
            continue
        if not in_hunk or raw.startswith("\\"):
            continue
        tag = raw[:1]
        if tag == " ":
            if old == n:
                return new
            old += 1
            new += 1
        elif tag == "-":
            if old == n:
                return None
            old += 1
        elif tag == "+":
            new += 1
    if in_hunk:
        offset = new - old
    return n + offset


def main() -> int:
    content_path = pathlib.Path(sys.argv[1]).resolve()
    html_path = pathlib.Path(sys.argv[2]).resolve()
    meta = json.loads(html_path.with_suffix(".meta.json").read_text(encoding="utf-8"))
    repo, pr, old_head = meta["repo"], meta["pr"], meta["head"]
    if "--to" in sys.argv:
        new_head = sys.argv[sys.argv.index("--to") + 1]
    else:
        new_head = gh_json("pr", "view", str(pr), "-R", repo, "--json", "headRefOid")["headRefOid"]
    if new_head == old_head:
        print(f"UNCHANGED {old_head}")
        return 0

    cmp = gh_json("api", f"repos/{repo}/compare/{old_head}...{new_head}")
    if cmp.get("status") != "ahead":
        print(f"DIVERGED {old_head[:7]} -> {new_head[:7]} ({cmp.get('status')})")
        return 3
    files = {f["filename"]: f for f in cmp.get("files", [])}
    renamed = {f.get("previous_filename"): f for f in cmp.get("files", []) if f.get("status") == "renamed"}

    # PR の今の変更ファイル（更新で base と同じに戻ったファイルは差分から消える）
    pr_files = set(subprocess.run(["gh", "api", "--paginate", f"repos/{repo}/pulls/{pr}/files", "--jq", ".[].filename"],
                                  capture_output=True, text=True, check=True, timeout=120).stdout.split())

    content = json.loads(content_path.read_text(encoding="utf-8"))
    stuck, moved = [], []
    for i, f in enumerate(content.get("ai_findings", []), 1):
        fid = f"a{i:02d}"
        if not f.get("path") or f.get("side", "R") == "L":
            continue
        ch = files.get(f["path"]) or renamed.get(f["path"])
        if ch is None:
            continue  # このファイルは変わっていない
        if ch.get("status") == "removed" or "patch" not in ch:
            stuck.append(f"{fid} {f['path']}（ファイルが消えた・差分が大きすぎる）")
            continue
        new_line = map_line(ch["patch"], f["line"])
        new_start = map_line(ch["patch"], f["start_line"]) if f.get("start_line") else None
        if new_line is None or (f.get("start_line") and new_start is None):
            stuck.append(f"{fid} {f['path']}:{f['line']}（その行が変わった）")
            continue
        if new_line != f["line"] or ch["filename"] != f["path"]:
            moved.append(f"{fid} {f['path']}:{f['line']} -> {ch['filename']}:{new_line}")
        f["path"], f["line"] = ch["filename"], new_line
        if new_start is not None:
            f["start_line"] = new_start
    for i, f in enumerate(content.get("ai_findings", []), 1):
        if f.get("path") and f["path"] not in pr_files:
            stuck.append(f"a{i:02d} {f['path']}（PR の差分から外れた）")
    # step のファイルを更新に合わせる（名前が変わった → 付け替え、消えた → 外す、増えた → 末尾の step へ）
    steps = content.get("steps", [])
    in_steps = {p for st in steps for p in st.get("files", [])}
    for st in steps:
        new_files = []
        for p in st.get("files", []):
            ch = files.get(p) or renamed.get(p)
            if ch is not None and ch.get("status") == "removed":
                continue
            name = ch["filename"] if ch is not None else p
            if name in pr_files:
                new_files.append(name)
        if not new_files:
            stuck.append(f"step「{st.get('label')}」のファイルがすべて消えた")
        st["files"] = new_files
    now_in_steps = {p for st in steps for p in st.get("files", [])}
    added = sorted(pr_files - now_in_steps - in_steps)
    if added:
        steps.append({"label": "更新で増えたファイル", "files": added,
                      "summary_html": "<p>ページを作った後の PR の更新で増えたファイルです（AI はまだ読んでいません）。</p>"})
    if stuck:
        print(f"STUCK {old_head[:7]} -> {new_head[:7]}")
        for s in stuck:
            print("  " + s)
        return 2

    # 人の行コメントの行も付け替える（変更前の side L は base が同じなのでそのまま）
    state_path = html_path.with_suffix(".state.json")
    state = None
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        for key, rec in (state.get("lines") or {}).items():
            if not isinstance(rec, dict) or rec.get("side") == "L" or not rec.get("file"):
                continue
            ch = files.get(rec["file"]) or renamed.get(rec["file"])
            if ch is None:
                continue  # このファイルは変わっていない
            new_line = map_line(ch["patch"], rec["line"]) if ch.get("status") != "removed" and "patch" in ch else None
            if new_line is None:
                # 同じ行番号が新しい差分の別の行に当たらないよう印を付ける（投稿の前に「差分に無い行」として止まる）
                rec["unmapped"] = True
                moved.append(f"人のコメント {rec['file']}:{rec['line']} は行が変わったので付け替えない（投稿前に止まる）")
                continue
            if new_line != rec["line"] or ch["filename"] != rec["file"]:
                moved.append(f"人のコメント {rec['file']}:{rec['line']} -> {ch['filename']}:{new_line}")
            rec["file"], rec["line"] = ch["filename"], new_line

    backup = content_path.with_name(f"{content_path.stem}.before-{new_head[:7]}.json")
    backup.write_text(content_path.read_text(encoding="utf-8"), encoding="utf-8")
    content_path.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    # 別名でビルドしてから差し替える（失敗・途中で head が動いたときに今のページを壊さない）
    tmp_html = html_path.with_name(html_path.stem + ".next.html")
    build = subprocess.run([sys.executable, str(pathlib.Path(__file__).with_name("build-review-page.py")),
                            str(content_path), str(tmp_html)], capture_output=True, text=True)
    sys.stdout.write(build.stdout)
    sys.stderr.write(build.stderr)
    tmp_meta = tmp_html.with_suffix(".meta.json")
    built_head = json.loads(tmp_meta.read_text(encoding="utf-8")).get("head") if tmp_meta.exists() else None
    if not tmp_html.exists() or built_head != new_head:
        backup.replace(content_path)
        for t in (tmp_html, tmp_meta, tmp_html.with_suffix(".data.json")):
            t.unlink(missing_ok=True)
        print(f"BUILD_FAILED {old_head[:7]} -> {new_head[:7]}" + (f"（ビルド中に head が {built_head[:7]} へ動いた）" if built_head else ""))
        return 4
    if state is not None:
        state_path.with_name(state_path.name + ".before-" + new_head[:7]).write_text(
            state_path.read_text(encoding="utf-8"), encoding="utf-8")
        tmp_state = state_path.with_suffix(".json.rebase")
        tmp_state.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_state.replace(state_path)
    tmp_html.replace(html_path)
    tmp_meta.replace(html_path.with_suffix(".meta.json"))
    if tmp_html.with_suffix(".data.json").exists():
        tmp_html.with_suffix(".data.json").replace(html_path.with_suffix(".data.json"))
    print(f"REBUILT {old_head[:7]} -> {new_head[:7]}")
    for m in moved:
        print("  " + m)
    return 0


if __name__ == "__main__":
    sys.exit(main())
