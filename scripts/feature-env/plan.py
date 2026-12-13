#!/usr/bin/env python3
"""案件の feature 環境に付けるラベルを、PR の事実から決めて表にする（読むだけ。ラベルは付けない）。

使い方: scripts/feature-env/plan.py [--product sample-product|sample-secondary] <案件キー> [サブタスクのキー ...] [--json]

決まり（.claude/skills/sample-feature-env/SKILL.md の手順 2）をここ 1 か所で判定する。
スキルはこの出力を人に見せ、OK のあとに付ける。決まりを変えるときはこのファイルとテストを変える。
"""

import argparse
import json
import re
import subprocess
import sys

ORG = "example"
# feature 環境を作れるブランチ名（`/` のあとが環境の名前になる）
ENV_BRANCH = re.compile(r"^(feature|release|hotfix)/[A-Z]{1,5}-[0-9]{1,6}$")
CONSOLE_WF = "deploy_feature_environments.yml"
CUSTOMER_WF = "deploy-feature.yaml"

# プロダクトごとの違い。sample-secondary は SAMPLE のリポを履歴ごとフォークしたもので、仕組みは同じ
PRODUCTS = {
    "sample-product": {
        "backend": "sample-product-backend", "console": "sample-product-web-console", "customer": "sample-product-web-app",
        # 行き着いたベース → backend のラベル（無いベースは人に聞く）
        "roots": {"develop": "[feature] backend", "master": "[feature] backend in stg"},
        # 専用 DB のラベル（ベースごと。None は人に聞く）
        "db": {"develop": "[feature] db from dev autoStart", "master": None},
        "fe_default": "master",
        # CRM の FE（backend の `apps/crm/` が API）。画面と違い、PR があるときだけ立てる。sample-secondary には無い
        "crm": "sample-product-web-support",
        "domain": "feat.example.com",
    },
    "sample-secondary": {
        "backend": "sample-secondary-backend", "console": "sample-secondary-web-console", "customer": "sample-secondary-web-secondary",
        # リポに in stg のラベルが無く、feature の PR は develop に向ける
        "roots": {"develop": "[feature] backend"},
        # 専用 DB を作るワークフローが無い（feature 環境は dev の共有 DB を見る）
        "db": {},
        "fe_default": "develop",
        "domain": "dev-feat.sample-secondary.example.com",
    },
}
PR_FIELDS = "number,title,headRefName,baseRefName,mergeStateStatus,author,labels,url"


class Gh:
    """gh への問い合わせ（テストでは偽物に差し替える）。"""

    def _json(self, args):
        r = subprocess.run(["gh", *args], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"gh {' '.join(args)}: {r.stderr.strip()}")
        return json.loads(r.stdout or "null")

    def find_prs(self, repo, key):
        found = {}
        for extra in (["--search", f"{key} in:title,body"], ["--head", f"release/{key}"], ["--head", f"feature/{key}"]):
            for pr in self._json(["pr", "list", "-R", f"{ORG}/{repo}", "--state", "open",
                                  "--json", PR_FIELDS, *extra]):
                found[pr["number"]] = pr
        return list(found.values())

    def pr_by_head(self, repo, head):
        prs = self._json(["pr", "list", "-R", f"{ORG}/{repo}", "--state", "open",
                          "--head", head, "--json", PR_FIELDS])
        return prs[0] if prs else None

    def branch_exists(self, repo, branch):
        r = subprocess.run(["gh", "api", f"repos/{ORG}/{repo}/branches/{branch}", "--silent"],
                           capture_output=True, text=True)
        return r.returncode == 0

    def added_migrations(self, repo, base, head):
        data = self._json(["api", f"repos/{ORG}/{repo}/compare/{base}...{head}"])
        return [f["filename"] for f in data.get("files", [])
                if "/migrations/" in f["filename"] and f["filename"].endswith(".py")
                and f.get("status") in ("added", "renamed")]


def labels_of(pr):
    return {lb["name"] for lb in pr.get("labels", [])}


def ref(repo, pr):
    return f"{repo}#{pr['number']}"


def trace_root(gh, cfg, pr):
    """積んだ PR のベースを辿り、ラベルの決まっているベース（SAMPLE は develop・master）に行き着けばそれを返す（行き着かなければ None）。"""
    base, seen = pr["baseRefName"], set()
    while base not in cfg["roots"]:
        if base in seen:
            return None
        seen.add(base)
        parent = gh.pr_by_head(cfg["backend"], base)
        if not parent:
            return None
        base = parent["baseRefName"]
    return base


def manual_command(screen_repo, wf, ref_branch, backend_branch, actor):
    return (f"gh workflow run {wf} -R {ORG}/{screen_repo} --ref {ref_branch} "
            f"-f backend-branch={backend_branch} -f action=deploy -f actor={actor}")


def plan(gh, keys, product="sample-product"):
    """ラベルの案を返す: {"labels": [(リポ, PR, ラベル)], "remove": [(リポ, PR, ラベル)], "warnings": [...], "manual": [...], "urls": {...}}"""
    cfg = PRODUCTS[product]
    be = cfg["backend"]
    screens = {
        cfg["console"]: {"name": "Console", "label": "[feature] console", "workflow": CONSOLE_WF, "host": "mgt"},
        cfg["customer"]: {"name": "web-app", "label": "[feature] web-app", "workflow": CUSTOMER_WF, "host": "cus"},
    }
    crm_repo = cfg.get("crm")
    repos = (be, *screens, *([crm_repo] if crm_repo else []))
    prs = {repo: [] for repo in repos}
    for repo in repos:
        seen = set()
        for key in keys:
            for pr in gh.find_prs(repo, key):
                if pr["number"] not in seen:
                    seen.add(pr["number"])
                    prs[repo].append(pr)

    labels, remove, warnings, manual = [], [], [], []

    def usable(repo):
        """環境を作れるブランチ名の PR だけ。子ブランチ等は理由を添えて外す。"""
        ok = []
        for pr in prs[repo]:
            if ENV_BRANCH.match(pr["headRefName"]):
                ok.append(pr)
            else:
                warnings.append(f"{ref(repo, pr)}（{pr['headRefName']}）はブランチ名が "
                                f"`(feature|release|hotfix)/<キー>` でないので環境を作れない。親の PR で立てる")
        # 本文でキーに触れただけの別の案件の PR より、ブランチ名がキーの PR を優先する
        own = [p for p in ok if p["headRefName"].split("/", 1)[1] in keys]
        ok = own or ok
        if len(ok) > 1:
            warnings.append(f"{repo} に環境を作れる PR が {len(ok)} つある（"
                            + "・".join(ref(repo, p) for p in ok) + "）。どれで立てるか人に聞く")
        return ok[0] if ok else None

    backend = usable(be)
    fe = {repo: usable(repo) for repo in screens}
    crm = usable(crm_repo) if crm_repo else None

    if not backend and not any(fe.values()) and not crm:
        warnings.append("案件の PR が見つからない（キーで探した。サブタスクのキーも渡す）")
        return {"labels": labels, "remove": remove, "warnings": warnings, "manual": manual, "urls": {}}

    def urls():
        """立てる環境の URL（PR のブランチ名の / のあとの小文字が環境の名前）。"""
        head = (backend or next(p for p in (*fe.values(), crm) if p))["headRefName"]
        p = head.split("/", 1)[1].lower()
        out = {screens[r]["name"]: f"https://{p}-{screens[r]['host']}.{cfg['domain']}" for r in screens}
        if backend:
            out["API"] = f"https://{p}-api.{cfg['domain']}"
        if crm:
            out["CRM"] = f"https://{p}-crm.{cfg['domain']}"
        return out

    def check_dirty(repo, pr):
        if pr.get("mergeStateStatus") == "DIRTY":
            if repo == be:
                warnings.append(f"{ref(repo, pr)} がコンフリクトしていて、ラベルを付けてもワークフローが動かない。"
                                "先にコンフリクトを解く")
            elif not backend:
                warnings.append(f"{ref(repo, pr)} がコンフリクトしていて、ラベルを付けてもワークフローが動かない。"
                                "先にコンフリクトを解く")
            else:
                warnings.append(f"{ref(repo, pr)} がコンフリクトしていて、ラベルを付けてもワークフローが動かない。"
                                "ラベルは付けたうえで手動で起動する")
                manual.append(manual_command(repo, screens[repo]["workflow"], pr["headRefName"],
                                             backend["headRefName"], pr["author"]["login"]))

    def crm_label():
        """CRM の PR のラベル。同じ案件の backend の PR があれば feature の API を向く版、無ければ dev の API を向く to dev 版。"""
        labels.append((crm_repo, crm, "[feature] crm" if backend else "[feature] crm to dev"))
        if crm.get("mergeStateStatus") == "DIRTY":
            warnings.append(f"{ref(crm_repo, crm)} がコンフリクトしていて、ラベルを付けてもワークフローが動かない。"
                            "先にコンフリクトを解く")

    if not backend:
        # FE だけの案件: feature の API が無いので、API が dev を向く to dev 版
        for repo, pr in fe.items():
            if pr:
                labels.append((repo, pr, screens[repo]["label"] + " to dev"))
                check_dirty(repo, pr)
        if crm:
            crm_label()
        return {"labels": labels, "remove": remove, "warnings": warnings, "manual": manual, "urls": urls()}

    check_dirty(be, backend)
    root = trace_root(gh, cfg, backend)
    if root:
        labels.append((be, backend, cfg["roots"][root]))
    else:
        warnings.append(f"{ref(be, backend)} のベース（{backend['baseRefName']}）を辿っても "
                        f"{'・'.join(cfg['roots'])} に行き着かない。backend のラベルを人に聞く")

    if root:
        migrations = gh.added_migrations(be, root, backend["headRefName"])
        if migrations:
            db = cfg["db"].get(root)
            if db:
                labels.append((be, backend, db))
                warnings.append("専用 DB の接続先を切り替える一時コミットと migrate が要る。人に聞く"
                                "（notes/sample-product/architecture/feature-env-dedicated-db.md）")
            elif cfg["db"]:
                warnings.append(f"マイグレーションがある（{len(migrations)} 件）。{root} 向けの専用 DB を "
                                "dev と prod のどちらから複製するかは決まっていないので、人に聞く")
            else:
                warnings.append(f"マイグレーションがある（{len(migrations)} 件）が、専用 DB の仕組みが無く、"
                                "feature 環境は dev の共有 DB を見る。立ててよいか人に聞く")

    # 画面は変更の有無にかかわらず必ず立てる。FE の PR があればそちら、無ければ backend の PR に付ける
    for repo, info in screens.items():
        pr = fe[repo]
        if pr:
            labels.append((repo, pr, info["label"]))
            check_dirty(repo, pr)
            if info["label"] in labels_of(backend):
                remove.append((be, backend, info["label"]))
                warnings.append(f"{ref(be, backend)} の {info['label']} を外し、{info['name']} の環境の削除の run が"
                                f"終わってから {ref(repo, pr)} に付ける")
            continue
        labels.append((be, backend, info["label"]))
        head, base = backend["headRefName"], backend["baseRefName"]
        if not gh.branch_exists(repo, head) and not gh.branch_exists(repo, base):
            warnings.append(f"{repo} に {head} も {base} も無いので、ラベルでは {info['name']} が立たない"
                            "（ワークフローは成功で終わるが 422）。ラベルは付けたうえで手動で起動する")
            manual.append(manual_command(repo, info["workflow"], cfg["fe_default"], head, backend["author"]["login"]))

    if crm:
        crm_label()

    return {"labels": labels, "remove": remove, "warnings": warnings, "manual": manual, "urls": urls()}


def render(result):
    out = ["| リポ | PR | ラベル | 状態 |", "|---|---|---|---|"]
    for repo, pr, label in result.get("remove", []):
        out.append(f"| {repo} | [#{pr['number']}]({pr.get('url', '')}) {pr['headRefName']} → {pr['baseRefName']} "
                   f"| `{label}` | 外す（先に） |")
    for repo, pr, label in result["labels"]:
        have = labels_of(pr) & {label, label.replace("[feature] backend", "[feature] backend-ha")}
        state = f"付いている（`{have.pop()}`）" if have else "付ける"
        out.append(f"| {repo} | [#{pr['number']}]({pr.get('url', '')}) {pr['headRefName']} → {pr['baseRefName']} "
                   f"| `{label}` | {state} |")
    if result["warnings"]:
        out += ["", "注意:"] + [f"- {w}" for w in result["warnings"]]
    if result.get("urls"):
        out += ["", "URL:"] + [f"- {k}: {v}" for k, v in result["urls"].items()]
    if result["manual"]:
        out += ["", "手動起動（ラベルで動かない画面。backend のデプロイのあとに 1 つずつ）:"]
        out += [f"    {c}" for c in result["manual"]]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("keys", nargs="+", help="案件のキー（サブタスクのキーも並べてよい）")
    ap.add_argument("--product", choices=sorted(PRODUCTS), default="sample-product")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    result = plan(Gh(), [k.upper() for k in a.keys], a.product)
    if a.json:
        rows = lambda xs: [{"repo": r, "pr": p["number"], "label": lb} for r, p, lb in xs]  # noqa: E731
        print(json.dumps({**result, "labels": rows(result["labels"]), "remove": rows(result["remove"])},
                         ensure_ascii=False, indent=1))
    else:
        print(render(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
