"""ローカルの検索・ページングを試す銀行/支店モック。wt.sh が起動する。

利用先が用意した架空のTSVを読み込む。実在サービスのAPI互換性は保証しない。

  python3 bank_master_server.py --port 17900 --banks banks.tsv --branches branches.tsv

TSV の列: 銀行 = code, name, name_half, name_hira, name_kana / 支店 = bank_code, code, name, name_half, name_hira, name_kana
"""
from __future__ import annotations

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

PAGE_SIZE = 100
BANK_FIELDS = ("code", "name", "name_half", "name_hira", "name_kana")
BRANCH_FIELDS = ("bank_code",) + BANK_FIELDS
SMALL_KANA = str.maketrans("ぁぃぅぇぉっゃゅょァィゥェォッャュョ", "あいうえおつやゆよアイウエオツヤユヨ")


def load(path: str, fields: tuple[str, ...]) -> list[dict[str, str]]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            values = line.rstrip("\n").split("\t")
            if len(values) == len(fields):
                rows.append(dict(zip(fields, values)))
    return rows


def matches(row: dict[str, str], keyword: str | None) -> bool:
    if not keyword:
        return True
    terms = keyword.translate(SMALL_KANA).replace("\x00", "").replace(",", " ").split()
    values = [row[k] for k in BANK_FIELDS]
    return all(any(t in v for v in values) for t in terms)


def page_of(rows: list[dict[str, str]], query: dict[str, list[str]]) -> dict:
    code = (query.get("code") or [None])[0]
    keyword = (query.get("keyword") or [None])[0]
    try:
        page = max(1, int((query.get("page") or ["1"])[0]))
    except ValueError:
        page = 1
    hits = [r for r in rows if (not code or r["code"] == code) and matches(r, keyword)]
    hits.sort(key=lambda r: r["code"])
    offset = (page - 1) * PAGE_SIZE
    return {"count": len(hits), "results": hits[offset:offset + PAGE_SIZE]}


def make_handler(banks: dict[str, dict[str, str]], branches: dict[str, list[dict[str, str]]]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            query = parse_qs(url.query)
            path = unquote(url.path).rstrip("/")
            m = re.fullmatch(r".*/banks(?:/([^/]+)(?:/branches(?:/([^/]+))?)?)?", path)
            if not m:
                return self.send(404, {"detail": "not found"})
            bank_code, branch_code = m.group(1), m.group(2)
            if bank_code is None:
                return self.send(200, page_of(list(banks.values()), query))
            if "/branches" not in path:
                bank = banks.get(bank_code)
                return self.send(200, bank) if bank else self.send(404, {"detail": "not found"})
            rows = branches.get(bank_code, [])
            if branch_code is None:
                return self.send(200, page_of(rows, query))
            hit = next((r for r in rows if r["code"] == branch_code), None)
            return self.send(200, hit) if hit else self.send(404, {"detail": "not found"})

        def send(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            pass

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=17900)
    parser.add_argument("--banks", required=True)
    parser.add_argument("--branches", required=True)
    args = parser.parse_args()
    banks = {r["code"]: r for r in load(args.banks, BANK_FIELDS)}
    branches: dict[str, list[dict[str, str]]] = {}
    for r in load(args.branches, BRANCH_FIELDS):
        branches.setdefault(r["bank_code"], []).append(r)
    print(f"bank master: {len(banks)} banks, {sum(len(v) for v in branches.values())} branches, port {args.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(banks, branches)).serve_forever()


if __name__ == "__main__":
    main()
