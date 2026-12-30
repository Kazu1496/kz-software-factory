"""plan の「## API 契約」にある API の行を、パックの `api_contract`（リポの API の決まり）と突き合わせる（設計ゲート）。

表の形は決めない。`メソッド /パス` か、メソッドとパスのセルで始まる行だけを API の行として読み、ほかの表（項目の形・保存先・
外部のサービス）は見ない。書いてあることが決まりと食い違うときだけ挙げ、書いていないこと（例: 応答のコード）は違反にしない。
"""

import re

METHODS = ("GET", "PUT", "POST", "DELETE", "PATCH")
SUCCESS = {"GET": "200", "PUT": "200", "POST": "201", "DELETE": "204"}
NO_BODY = re.compile(r"$|[-—]$|なし|無し|.*本文(は|を)?(なし|無し|無い|取らない|不要)")
CELL_BREAK = re.compile(r"(?<!\\)\|")
ENDPOINT = re.compile(rf"({'|'.join(METHODS)})\s+(/\S*)")


def section(text):
    m = re.search(r"^## API 契約\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


def cells_of(line):
    cells = [c.replace("`", "").strip() for c in CELL_BREAK.split(line.strip())[1:]]
    return cells[:-1] if cells and not cells[-1] else cells


def endpoints(text):
    """API の行を (メソッド, パス, 入力, 出力) で返す。入力・出力の列が無い表では None。"""
    out, head = [], None
    for line in section(text).splitlines():
        if not line.strip().startswith("|"):
            head = None
            continue
        cells = cells_of(line)
        if head is None:
            head = cells
        first = " ".join(cells[:2]) if cells and cells[0] in METHODS else "".join(cells[:1])
        m = ENDPOINT.match(first)
        if m:
            row = dict(zip(head, cells))
            out.append((m[1], m[2], row.get("入力"), row.get("出力")))
    return out


def takes_body(cell):
    """入力のセルが JSON の本文を取ると書いているか。型の名前だけのときは本文とみなす。"""
    if NO_BODY.match(cell):
        return False
    return "本文" in cell or not re.match(r"(パス|クエリ)", cell)


def problems(method, path, body_in, out, verbs):
    label = f"{method} {path}"
    found = []
    if method not in SUCCESS:
        return [f"{label}: {method} は使わない（置き換えるなら PUT）"]
    code = re.match(r"(?:成功[:：]\s*)?(2\d\d)(?!\d)", out or "")
    if code and code[1] != SUCCESS[method]:
        hint = {"POST": "作ったものを返す。何も作らないなら GET か PUT にする", "DELETE": "本文なし"}.get(method, "本文あり")
        found.append(f"{label}: {method} の成功は {SUCCESS[method]}（{hint}）。plan は {code[1]}")
    if body_in is not None:
        if method in ("PUT", "POST") and not takes_body(body_in):
            found.append(f"{label}: {method} は JSON のオブジェクトを本文に取る（送る値が無い POST は `{{}}`）。plan の入力は「{body_in}」")
        if method == "DELETE" and not NO_BODY.match(body_in) and ("本文" in body_in or body_in.startswith("{")):
            found.append(f"{label}: DELETE は本文を取らない（条件はパスに入れる）。plan の入力は「{body_in}」")
    for seg in path.split("?")[0].split("/"):
        if seg.split("-")[0].lower() in verbs:
            found.append(f"{label}: パスの段を動詞で始めない（{seg}）。名詞のリソースで表す")
    return found


def check_plan(text, spec):
    """spec（パックの api_contract）の prefix の下のパスだけを確かめ、違反の文の list を返す。"""
    verbs = {v.lower() for v in spec["verbs"]}
    prefix = spec["prefix"].rstrip("/") + "/"
    return [p for method, path, body_in, out in endpoints(text)
            if path.startswith(prefix) and f"{method} {path}" not in spec["except"]
            for p in problems(method, path, body_in, out, verbs)]
