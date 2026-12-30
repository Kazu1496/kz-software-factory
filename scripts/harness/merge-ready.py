#!/usr/bin/env python3
"""PR が、最新の向き先を取り込んだ上で CI を通っているかを、マージの直前に確かめる（#322）。

テキストの衝突が無くても、並行の PR が先に入ると中身が食い違い、マージのあとの本線で落ちる。
使い方: merge-ready.py <PR の番号> [-R <owner/repo>] && gh pr merge <PR の番号> [-R <owner/repo>] ...
見るチェックは、パックの repos.<リポ>.ci_checks（1 つは通っていること）と ci_also。
終了コード: 0 = マージしてよい / 1 = まだ（次にやることを出す）/ 2 = 調べられない
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

PRODUCTS = Path(__file__).resolve().parents[2] / "products"


def gh(*args):
    res = subprocess.run(["gh", *args], capture_output=True, text=True, errors="replace")
    if not res.stdout.strip():  # gh pr checks は、落ちた・待っているチェックがあると 0 以外で終わる
        if "no checks reported" in res.stderr:
            return []
        print(f"gh {' '.join(args[:2])} に失敗した: {res.stderr.strip()}", file=sys.stderr)
        sys.exit(2)
    return json.loads(res.stdout)


def repo_conf(remote):
    for path in sorted(PRODUCTS.glob("*/product.json")):
        for conf in json.loads(path.read_text()).get("repos", {}).values():
            if conf.get("remote", "").lower() == remote.lower():
                return conf
    return {}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pr")
    ap.add_argument("-R", "--repo")
    a = ap.parse_args()
    pr = gh("pr", "view", a.pr, *(["-R", a.repo] if a.repo else []), "--json", "number,url,headRefOid,baseRefName")
    remote = re.search(r"github\.com/([^/]+/[^/]+)/pull/", pr["url"]).group(1)
    num, where = str(pr["number"]), f"{pr['number']} -R {remote}"

    behind = gh("api", f"repos/{remote}/compare/{pr['baseRefName']}...{pr['headRefOid']}")["behind_by"]
    if behind:
        print(f"{pr['url']} は {pr['baseRefName']} から {behind} コミット遅れている。取り込んで CI を待つ: gh pr update-branch {where}")
        return 1

    conf = repo_conf(remote)
    checks = gh("pr", "checks", num, "-R", remote, "--json", "name,bucket")
    tests = [c for c in checks if re.search(conf.get("ci_checks", ""), c["name"])]
    also = [c for c in checks if conf.get("ci_also") and re.search(conf["ci_also"], c["name"]) and c not in tests]
    bad = [c for c in tests + also if c["bucket"] not in ("pass", "skipping")]
    if bad or not any(c["bucket"] == "pass" for c in tests):
        state = ", ".join(f"{c['name']}: {c['bucket']}" for c in bad) or "テストのチェックがまだ無い"
        print(f"{pr['url']} の CI が通っていない（{state}）。終わるのを待つ: gh pr checks {where} --watch")
        return 1
    print(f"{pr['url']} は最新の {pr['baseRefName']} を含み、CI も通っている（{pr['headRefOid'][:7]}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
