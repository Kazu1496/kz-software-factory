"""work（job）の関係のグラフ。ダッシュボードの「ジョブ」が描く、チケットの木と work 間の依存。

木: 要件（SAMPLE は REQ）→ エピック → 案件・バグ → サブタスク → work（job のタスクを、PR のチケットごとにまとめたもの）。
要件は Jira の親子ではなく「implements」のリンクでエピックか案件につながるので、木の中のどれかが implements して
いる要件を、その木の根の親として置く（複数なら番号の若いもの。ほかはチケットの implements に残る）。
チケットの種類・件名・親・implements は、設計セッションが Jira（MCP）から引いて job.json の jira に記録したもの
（factory/bin/job ticket-tree）。記録が無いところは job から推定する:
  PR のチケット（ブランチの番号）が案件の欄と違えば、案件の子のサブタスク。
  job のチケットが案件とも PR のチケットとも違えば、案件の親（エピック）。
依存: 同じ job のタスクの依存列（deps）と、ほかの work の未マージの PR の上に積んだタスク（plan の起点
`origin/<ブランチ> #<PR>`。job.json の base_prs）。積んだ先が factory の work に無ければ、PR 番号だけ出す。

入力はダッシュボードが job.json から作る素の dict（build の docstring）。Jira もファイルも読まない。
"""

FINISHED = ("done", "abandoned")

# 列: 0 要件 / 1 エピック / 2 案件・バグ / 3 サブタスク。work は 4 列目
LEVELS = {"エピック": 1, "epic": 1, "サブタスク": 3, "subtask": 3, "sub-task": 3}
WORK_COL = 4


def level_of_type(kind):
    if not kind:
        return None
    return LEVELS.get(kind.lower() if kind.isascii() else kind, 2)


def build(jobs):
    """Generic regression contract; fixtures are fictional."""
    tickets = {}
    parent_recorded = set()  # Jira で親を確かめたチケット（親が無いことも含む）。推定で上書きしない

    def node(key, product=None):
        if key not in tickets:
            tickets[key] = {"key": key, "type": None, "summary": None, "parent": None, "level": None,
                            "recorded": False, "inferred_parent": False, "implements": [], "via_implements": False,
                            "product": product}
        elif product and not tickets[key]["product"]:
            tickets[key]["product"] = product
        return tickets[key]

    # 1. 記録（Jira から引いたもの）。新しい job の記録を後から上書きする
    for job in sorted(jobs, key=lambda j: j.get("created") or ""):
        for key, rec in (job.get("jira") or {}).items():
            n = node(key, job.get("product"))
            n["recorded"] = True
            for f in ("type", "summary"):
                if rec.get(f):
                    n[f] = rec[f]
            if "implements" in rec:
                n["implements"] = list(rec["implements"] or [])
            if "parent" in rec:
                parent_recorded.add(key)
                n["parent"] = rec["parent"] or None
                if rec["parent"]:
                    node(rec["parent"], job.get("product"))

    # 2. job からの推定（記録の無い親・列だけ埋める）
    guess_level = {}

    def infer_parent(child, parent):
        if not parent or child == parent:
            return
        n = tickets[child]
        if n["parent"] is None and child not in parent_recorded:
            n["parent"] = parent
            n["inferred_parent"] = True

    works = {}
    task_owner = {}  # "job::task" → (job, task)
    for job in jobs:
        prod = job.get("product")
        jt = job.get("ticket")
        groups = {}
        for t in job["tasks"]:
            attach = t.get("attach") or t.get("anken") or jt
            anken = t.get("anken") or attach
            node(attach, prod)
            node(anken, prod)
            if attach != anken:
                guess_level.setdefault(attach, 3)
                guess_level.setdefault(anken, 2)
                infer_parent(attach, anken)
            else:
                guess_level.setdefault(attach, 2)
            if jt and jt not in (attach, anken):
                node(jt, prod)
                guess_level.setdefault(jt, 1)
                infer_parent(anken, jt)
            groups.setdefault(attach, []).append(t)
            task_owner[f"{job['id']}::{t['id']}"] = (job, t)
        for attach, ts in groups.items():
            works.setdefault(attach, []).append({
                "key": f"{job['id']}@{attach}", "job": job["id"], "slug": job.get("slug"), "stage": job.get("stage"),
                "kind": job.get("kind"), "practice": bool(job.get("practice")), "finished": job.get("stage") in FINISHED,
                "created": job.get("created"),
                "tasks": [{k: t.get(k) for k in ("id", "repo", "branch", "stage", "pr")} for t in ts],
            })

    requirements = set()
    for n in list(tickets.values()):
        for r in n["implements"]:
            requirements.add(r)
            node(r, n["product"])
    for n in tickets.values():
        lv = 0 if n["key"] in requirements else level_of_type(n["type"])
        n["level"] = lv if lv is not None else guess_level.get(n["key"], 2)
    # 親の列は子より左。記録が無く推定とぶつかるとき（親が子と同じ列以上）は、親の側を左へ寄せる（要件の列には入れない）
    for _ in range(3):
        for n in tickets.values():
            p = tickets.get(n["parent"]) if n["parent"] else None
            if p and p["level"] >= n["level"] and not p["type"]:
                p["level"] = max(1, n["level"] - 1)

    # 親をたどって輪になる記録は切る（壊れた記録でも描けるように）
    for n in tickets.values():
        seen, cur = {n["key"]}, n["parent"]
        while cur:
            if cur in seen:
                n["parent"] = None
                break
            seen.add(cur)
            cur = tickets[cur]["parent"] if cur in tickets else None

    # 要件は、implements している木の根の親に置く（要件どうし・要件の子孫には付けない）
    def root_of(key):
        while tickets[key]["parent"] in tickets:
            key = tickets[key]["parent"]
        return key

    for key in sorted(tickets, key=_key_order):
        for req in sorted(tickets[key]["implements"], key=_key_order):
            root = root_of(key)
            if root in requirements or root_of(req) == root:
                continue
            tickets[root]["parent"] = req
            tickets[root]["via_implements"] = True
            break

    children = {}
    for n in tickets.values():
        if n["parent"]:
            children.setdefault(n["parent"], []).append(n["key"])
    for kids in children.values():
        kids.sort(key=_key_order)
    for ws in works.values():
        ws.sort(key=lambda w: (w["created"] or "", w["job"]))
    roots = sorted((k for k, n in tickets.items() if not n["parent"]), key=_key_order)

    # 3. 依存
    edges, external = [], {}
    by_pr, by_branch = {}, {}
    for nid, (job, t) in task_owner.items():
        if t.get("pr") and t["pr"].startswith("http"):
            by_pr[t["pr"]] = nid
        if t.get("branch") and job.get("stage") != "abandoned":
            prev = by_branch.get((t.get("repo"), t["branch"]))
            if not prev or (task_owner[prev][0].get("created") or "") < (job.get("created") or ""):
                by_branch[(t.get("repo"), t["branch"])] = nid
    for nid, (job, t) in task_owner.items():
        for dep in t.get("deps") or []:
            src = f"{job['id']}::{dep}"
            if src in task_owner:
                edges.append({"from": src, "to": nid, "kind": "dep", "label": "依存"})
        for bp in t.get("base_prs") or []:
            num = f"#{bp.get('number')}" if bp.get("number") else (bp.get("head") or "?")
            src = by_pr.get(bp.get("url")) or by_branch.get((t.get("repo"), bp.get("head")))
            if src and src != nid:
                edges.append({"from": src, "to": nid, "kind": "stack", "label": f"{num} に積む"})
            else:
                external.setdefault(nid, []).append(num)

    return {"tickets": tickets, "roots": roots, "children": children, "works": works,
            "edges": edges, "external": external}


def _key_order(key):
    head, _, num = key.rpartition("-")
    return (head, int(num) if num.isdigit() else 0, key)
