"""PR に載せる、前と後のスクリーンショット（rules/pr-screenshots.md）。

撮るのは factory-pr-shots（accepting の最後）。job フォルダの shots/round-<N>/ に PNG と shots.json を置く。ここは shots.json を確かめ、
PR の本文の節に表を差し込み、gh に渡す画像と、上がった画像の URL の使い回しを決める。gh は呼ばない（呼ぶのは factory/bin/job）。

shots.json の形:
  {"tasks": {"<タスク>": {"rows": [{"screen": "契約一覧（1440px・ライト）", "before": "list-before.png", "after": "list-after.png"}]},
             "<タスク>": {"none": "見た目が変わらない理由"}}}
  新しい画面は before を null、消した画面は after を null にする。
  撮れないときは {"blocked": "理由"} だけを書く（人の判断を待つ）。
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from pathlib import Path

MANIFEST = "shots.json"
DEFAULT_SECTION = "画面の変更"
MAX_IMAGES = 50           # gh の --attach は 1 回に 50 ファイルまで
MAX_BYTES = 10 * 1024 * 1024  # GitHub の画像の上限
SIDES = (("before", "前"), ("after", "後"))
PNG_NAME = re.compile(r"[A-Za-z0-9][\w.-]*\.png", re.A)
EMPTY_TEXT = re.compile(r"(?:なし|特になし|[-—ー]|N/A)?[。.]?", re.I)


def png_size(path: Path) -> tuple[int, int] | None:
    """PNG の (幅, 高さ)。PNG でなければ None。"""
    with path.open("rb") as f:
        head = f.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", head[16:24])


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(directory: Path) -> dict | None:
    """shots.json の中身。無ければ None。読めなければ ValueError。"""
    path = directory / MANIFEST
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError("一番外がオブジェクトではない")
    return data


def status(directory: Path, tasks) -> tuple[str, list[str]]:
    """撮影の結果: ("missing", []) / ("blocked", [理由]) / ("invalid", [直すところ]) / ("ok", [])。"""
    try:
        data = load(directory)
    except (ValueError, OSError) as e:
        return "invalid", [f"{MANIFEST} を読めない: {e}"]
    if data is None:
        return "missing", []
    if "blocked" in data:
        reason = str(data["blocked"] or "").strip()
        return ("blocked", [reason]) if reason else ("invalid", ["blocked に理由が無い"])
    found = problems(directory, data, tasks)
    return ("invalid", found) if found else ("ok", [])


def problems(directory: Path, data: dict, tasks) -> list[str]:
    entries = data.get("tasks")
    if not isinstance(entries, dict):
        return ['"tasks" が無い（{"tasks": {"<タスク>": {"rows": [...]} か {"none": "理由"}}}）']
    errors = [f"{tid}: 撮る対象のタスクではない" for tid in entries if tid not in tasks]
    for tid in tasks:
        entry = entries.get(tid)
        if not isinstance(entry, dict):
            errors.append(f"{tid}: 記録が無い（rows か none を書く）")
            continue
        if "none" in entry:
            if entry.get("rows"):
                errors.append(f"{tid}: rows と none の両方がある（どちらか 1 つ）")
            if not isinstance(entry["none"], str) or not entry["none"].strip():
                errors.append(f"{tid}: none に、見た目が変わらない理由が無い")
            continue
        errors += [f"{tid}: {e}" for e in _row_problems(directory, entry.get("rows"))]
    return errors


def _row_problems(directory: Path, rows) -> list[str]:
    if not isinstance(rows, list) or not rows:
        return ["rows が空（見た目が変わらないなら none に理由を書く）"]
    errors, seen, images = [], set(), 0
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            errors.append(f"{i} 行目がオブジェクトではない")
            continue
        screen = row.get("screen")
        if not isinstance(screen, str) or not screen.strip() or re.search(r"[|\[\]<>`\\\n]", screen):
            errors.append(f"{i} 行目の screen が空か、表を壊す文字（| [ ] < > ` \\ 改行）がある: {screen!r}")
        elif screen in seen:
            errors.append(f"{i} 行目の screen が重なっている: {screen}（状態や幅を書いて分ける）")
        else:
            seen.add(screen)
        files = {}
        for side, label in SIDES:
            if side not in row:
                errors.append(f"{i} 行目に {side} が無い（{label}の画面が無いなら null）")
                continue
            name = row[side]
            if name is None:
                continue
            path = directory / str(name)
            if not PNG_NAME.fullmatch(str(name)):
                errors.append(f"{i} 行目の {side} は、同じフォルダの PNG の名前（英数字）で書く: {name!r}")
            elif not path.is_file() or path.is_symlink():
                errors.append(f"{i} 行目の {side} の画像が無い: {name}")
            elif png_size(path) is None:
                errors.append(f"{i} 行目の {side} が PNG ではない: {name}")
            elif path.stat().st_size > MAX_BYTES:
                errors.append(f"{i} 行目の {side} が 10 MB を超えている: {name}（変わった所に切り抜く）")
            else:
                files[side] = path
        images += len(files)
        if row.get("before", "") is None and row.get("after", "") is None:
            errors.append(f"{i} 行目は前も後も無い")
        if len(files) == 2:
            (bw, _), (aw, _) = png_size(files["before"]), png_size(files["after"])
            if bw != aw:
                errors.append(f"{i} 行目の前と後で画像の幅が違う（{bw}px と {aw}px）。同じ幅で撮る")
            elif sha(files["before"]) == sha(files["after"]):
                errors.append(f"{i} 行目の前と後が同じ画像。変わった所が写るように撮り直すか、行を消す")
    if images > MAX_IMAGES:
        errors.append(f"画像が {images} 枚ある（1 つの PR に {MAX_IMAGES} 枚まで）。変わった画面に絞る")
    return errors


# ---- PR の本文 ---------------------------------------------------------------


def alt(row: dict, label: str) -> str:
    """画像の代替テキスト。画面の名前は PR の中で重ならないので、上がった URL をこれで引ける。"""
    return f"{label}: {row['screen'].strip()}"


def images(entry: dict, directory: Path) -> list[tuple[str, Path]]:
    """表に載せる画像の [(代替テキスト, ファイル)]。"""
    return [(alt(row, label), directory / row[side]) for row in entry.get("rows") or [] for side, label in SIDES if row[side]]


def table(entry: dict, directory: Path, uploaded: dict[str, str]) -> str:
    """前後の表。上げたことのある画像は URL（uploaded は中身のハッシュ → URL）、まだなら gh が置き換える相対パスで参照する。"""
    lines = ["| 画面 | 前 | 後 |", "|---|---|---|"]
    for row in entry["rows"]:
        cells = [row["screen"].strip()]
        for side, label in SIDES:
            name = row[side]
            cells.append(f"![{alt(row, label)}]({uploaded.get(sha(directory / name)) or './' + name})" if name else "なし")
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def pending(entry: dict, directory: Path, uploaded: dict[str, str]) -> list[str]:
    """これから上げる画像の名前（中身が前に上げたものと同じなら上げない）。"""
    return list(dict.fromkeys(p.name for _, p in images(entry, directory) if sha(p) not in uploaded))


def harvest(entry: dict, directory: Path, body: str, known=()) -> dict[str, str]:
    """GitHub にある PR の本文から、上がった画像の URL を読む（中身のハッシュ → URL）。
    known（前に上げた画像の URL）は読まない。上げるのに失敗すると本文は前の表のままで、同じ名前の画面の古い画像を指しているため。"""
    found, known = {}, set(known)
    for text, path in images(entry, directory):
        m = re.search(r"!\[" + re.escape(text) + r"\]\((https://[^)\s]+)\)", body)
        if m and m.group(1) not in known:
            found[sha(path)] = m.group(1)
    return found


def _is_empty(text: str) -> bool:
    """節の中身が、書かれていないのと同じか（空・「なし」・セルが空の表）。"""
    rows = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if rows and all(ln.startswith("|") for ln in rows):
        return all(not c.strip() for ln in rows[2:] for c in ln.strip("|").split("|"))
    return EMPTY_TEXT.fullmatch("".join(rows)) is not None


def image_lines(body: str, section: str, ignore=()) -> str:
    """本文の section の節にある、画像と表の行（人が PR に貼ったもの）。画像が無ければ空。
    ignore の URL がある行は除く（factory が前に入れた表の、もう古い画像）。"""
    m = re.search(r"^#+\s+" + re.escape(section) + r".*\n((?:(?!#+\s).*(?:\n|\Z))*)", body.replace("\r\n", "\n"), re.M)
    lines = [ln for ln in (m.group(1) if m else "").splitlines() if ln.startswith("|") or "![" in ln or "<img" in ln]
    lines = [ln for ln in lines if not any(url in ln for url in ignore)]
    return "\n".join(lines) if re.search(r"!\[|<img", "\n".join(lines)) else ""


def insert(body: str, section: str, block: str, keep_text: bool = False) -> str:
    """本文の section で始まる見出しの直下（次の見出しの手前）に block を入れる。「なし」や空の表は置き換え、
    書いてある文は残してその下に足す。見出しが無ければ末尾に足す。keep_text なら、文が書いてある節には入れない。"""
    lines = body.rstrip("\n").splitlines()
    start = end = None
    fence = False
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        m = None if fence else re.match(r"#+\s+(.*)", line)
        if not m:
            continue
        if start is not None:
            end = i
            break
        if m.group(1).startswith(section):
            start = i
    if start is None:
        return "\n".join([*lines, "", f"## {section}", "", block]) + "\n"
    end = len(lines) if end is None else end
    own = "\n".join(lines[start + 1:end]).strip("\n")
    if _is_empty(own):
        own = ""
    elif keep_text:
        return body
    middle = ["", *([own, ""] if own else []), block]
    return "\n".join([*lines[:start + 1], *middle, *([""] if end < len(lines) else []), *lines[end:]]) + "\n"
