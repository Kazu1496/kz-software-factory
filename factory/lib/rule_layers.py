r"""builder・レビュアーに渡すルールを、層ごとに範囲で絞って並べる。

層（設計: notes/harness/design-docs/factory/generalization.md「ルールの層」）:
  ② 共通ルール      rules/*.md（ワークスペース直下）
  ③ プロダクト      products/<名前>/rules/*.md（extends の継承元から順に重ね、同じ名前で上書き・disabled で打ち消し）
     playbook       products/<名前>/ の repos.<リポ>.playbook
  ④ 対象リポ        repos.<リポ>.repo_rules の glob を worktree で解決したもの（写さずに原典を読ませる）
① エンジンの約束（factory-builder の定義）は、ここでは並べない。

ルールのファイルの先頭:
  ---
  applies_to: {role: [be], stage: [build, review]}
  disabled: true            # 継承元の同じ名前のルールを打ち消すとき
  forbid:                   # 任意。gate が検査する禁止パターン（値は '' で囲む。`{ticket}` はパックの ticket.pattern、`{task_ticket}` はタスクのチケットに置き換わる）
    - pattern: '\b(AC|Q)-\d+\b'
      where: [added_lines, pr_md, replies]   # added_lines | commit_subject | pr_md | replies（複数可）
      paths: ['*.py']       # glob。省くと全部（added_lines だけに効く）
      except: 'TODO'        # この正規表現に合う行は除く
      message: 代わりに何をするか
  ---
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

import product as P

COMMON = Path(os.environ.get("FACTORY_RULES") or P.WORKSPACE / "rules")
STAGES = ("design", "build", "review")


class RuleError(Exception):
    pass


ROLES = ("be", "fe", "infra")
WHERE = ("added_lines", "commit_subject", "pr_md", "replies")
FORBID_KEYS = ("pattern", "paths", "where", "except", "message")
TICKET = "{ticket}"
TASK_TICKET = "{task_ticket}"


def _parse_scope(path: Path, inner: str) -> dict:
    """`{role: [be], stage: [build, review]}` を読む。読み残し・知らない値・重複は拒否する（黙って範囲を変えない）。"""
    if not (inner.startswith("{") and inner.endswith("}")):
        raise RuleError(f"{path}: applies_to は {{role: [...], stage: [...]}} の形で書く")
    body = inner[1:-1]
    pairs = re.findall(r"(\w+)\s*:\s*\[([^\]]*)\]", body)
    rest = re.sub(r"(\w+)\s*:\s*\[[^\]]*\]", "", body)
    if rest.replace(",", "").strip():
        raise RuleError(f"{path}: applies_to に読めない部分がある（値は [ ] で囲む）: {rest.strip()}")
    scope = {}
    allowed = {"role": ROLES, "stage": STAGES}
    for key, raw in pairs:
        if key not in allowed:
            raise RuleError(f"{path}: applies_to に知らない項目 {key}")
        if key in scope:
            raise RuleError(f"{path}: applies_to の {key} が 2 回ある")
        values = [v.strip() for v in raw.split(",") if v.strip()]
        bad = [v for v in values if v not in allowed[key]]
        if bad or not values:
            raise RuleError(f"{path}: {key} の値は {', '.join(allowed[key])} から選ぶ（{', '.join(bad) or '空'}）")
        scope[key] = values
    return scope


def _quoted(path: Path, key: str, raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1]
    if raw[:1] in ("'", '"'):
        raise RuleError(f"{path}: forbid の {key} の引用符が閉じていない: {raw}")
    return raw


def _list(path: Path, key: str, raw: str) -> list[str]:
    raw = raw.strip()
    if not (raw.startswith("[") and raw.endswith("]")):
        raise RuleError(f"{path}: forbid の {key} は [a, b] の形で書く")
    items = re.findall(r"""'[^']*'|"[^"]*"|[^,\s][^,]*""", raw[1:-1])
    return [_quoted(path, key, i) for i in items]


def _compile(path: Path, key: str, pattern: str) -> None:
    try:
        re.compile(pattern.replace(TICKET, "X-1").replace(TASK_TICKET, "X-1"))
    except re.error as e:
        raise RuleError(f"{path}: forbid の {key} が正規表現として壊れている: {pattern}（{e}）")


def _parse_forbid(path: Path, lines: list[str]) -> list[dict]:
    """`forbid:` の下のインデントした行（`- pattern: '...'` と、続く `  where: [...]` など）を項目の list にする。"""
    items: list[dict] = []
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        if text.startswith("- "):
            items.append({})
            text = text[2:].strip()
        if not items:
            raise RuleError(f"{path}: forbid の項目は `- pattern: ...` で始める")
        key, sep, value = text.partition(":")
        key = key.strip()
        if not sep or key not in FORBID_KEYS:
            raise RuleError(f"{path}: forbid に知らない項目か読めない行: {text}（使える項目: {', '.join(FORBID_KEYS)}）")
        if key in items[-1]:
            raise RuleError(f"{path}: forbid の項目で {key} が 2 回ある")
        if key in ("paths", "where"):
            items[-1][key] = _list(path, key, value)
        else:
            items[-1][key] = _quoted(path, key, value)
    for item in items:
        if not item.get("pattern"):
            raise RuleError(f"{path}: forbid の項目に pattern が無い")
        if not item.get("message"):
            raise RuleError(f"{path}: forbid の項目に message（代わりに何をするか）が無い")
        bad = [w for w in item.get("where", []) if w not in WHERE]
        if bad or item.get("where") == []:
            raise RuleError(f"{path}: forbid の where は {', '.join(WHERE)} から選ぶ（{', '.join(bad) or '空'}）")
        item.setdefault("where", ["added_lines"])
        item.setdefault("paths", ["*"])
        _compile(path, "pattern", item["pattern"])
        if item.get("except"):
            _compile(path, "except", item["except"])
    return items


def front_matter(path: Path) -> dict:
    """先頭の `---` で囲んだ部分の applies_to・disabled・forbid。front matter が無ければ {}（どこにでも当てはまる）。"""
    text = path.read_text()
    if not text.startswith("---"):
        if text.lstrip().startswith("---"):
            raise RuleError(f"{path}: front matter の `---` はファイルの 1 行目に書く")
        return {}
    m = re.match(r"---\n(.*?)\n?---[ \t]*(\n|$)", text, re.S)
    if not m:
        raise RuleError(f"{path}: front matter の閉じの `---` が無い")
    meta = {}
    lines = m.group(1).splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        if raw.startswith((" ", "\t")) and raw.strip():
            raise RuleError(f"{path}: forbid の下でないインデントした行: {raw.strip()}")
        if raw.partition(":")[0].strip() == "forbid" and ":" in raw:
            if raw.partition(":")[2].split("#", 1)[0].strip():
                raise RuleError(f"{path}: forbid は次の行から `- pattern: ...` で書く")
            if "forbid" in meta:
                raise RuleError(f"{path}: forbid が 2 回ある")
            block = []
            while i < len(lines) and (not lines[i].strip() or lines[i].startswith((" ", "\t"))):
                block.append(lines[i])
                i += 1
            meta["forbid"] = _parse_forbid(path, block)
            continue
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if not sep:
            raise RuleError(f"{path}: `項目: 値` の形でない行: {line}")
        if key in meta:
            raise RuleError(f"{path}: {key} が 2 回ある")
        if key == "applies_to":
            meta["applies_to"] = _parse_scope(path, value)
        elif key == "disabled":
            if value not in ("true", "false"):
                raise RuleError(f"{path}: disabled は true か false")
            meta["disabled"] = value == "true"
        else:
            raise RuleError(f"{path}: 知らない項目 {key}")
    return meta


def check_all(prod: P.Product) -> None:
    """共通とパック（継承元を含む）のルールの書式を確かめる。job create・task build の前に呼ぶ。"""
    files = list(_rule_files(COMMON).values())
    for p in product_chain(prod):
        files += list(_rule_files(p.dir / "rules").values())
    for path in files:
        front_matter(path)
    for repo in prod.repos:
        pb = playbook(prod, repo)
        if pb and not pb.is_file():
            raise RuleError(f"{repo} の playbook が無い: {pb}")


def applies(meta: dict, role: str | None, stage: str) -> bool:
    scope = meta.get("applies_to", {})
    if stage not in scope.get("stage", STAGES):
        return False
    return role is None or "role" not in scope or role in scope["role"]


def _rule_files(directory: Path) -> dict[str, Path]:
    if not directory.is_dir():
        return {}
    return {p.name: p for p in sorted(directory.glob("*.md")) if p.name != "README.md"}


def product_chain(prod: P.Product) -> list[P.Product]:
    """継承元から順に（いちばん元が先頭）。"""
    chain, seen = [prod], {prod.name}
    while chain[0].data.get("extends"):
        parent = P.by_name(chain[0].data["extends"])
        if parent.name in seen:
            raise RuleError(f"extends が循環している: {' → '.join(p.name for p in chain)} → {parent.name}")
        seen.add(parent.name)
        chain.insert(0, parent)
    return chain


def product_rules(prod: P.Product) -> dict[str, Path]:
    merged: dict[str, Path] = {}
    for p in product_chain(prod):
        for name, path in _rule_files(p.dir / "rules").items():
            if front_matter(path).get("disabled"):
                merged.pop(name, None)
            else:
                merged[name] = path
    return merged


def playbook(prod: P.Product, repo: str) -> Path | None:
    """リポの playbook。子のパックに無ければ継承元のものを使う。"""
    for p in reversed(product_chain(prod)):
        rel = p.repos.get(repo, {}).get("playbook")
        if rel:
            return p.dir / rel
    return None


def repo_rules(prod: P.Product, repo: str, worktree: str | Path | None) -> list[Path]:
    root = Path(worktree) if worktree else prod.repo_path(repo)
    out = []
    for pattern in prod.repos.get(repo, {}).get("repo_rules", []):
        out += [p for p in sorted(root.glob(pattern)) if p.is_file() and p not in out]
    return out


def resolve(prod: P.Product, repos: dict[str, str | Path | None], stage: str) -> list[tuple[str, Path]]:
    """(層の名前, パス) の list。repos は {リポ: worktree}。レビューのように複数のリポにまたがるときは、どれかの役割に当てはまれば渡す。"""
    if stage not in STAGES:
        raise RuleError(f"stage は {', '.join(STAGES)} のどれか: {stage}")
    roles = {prod.role(r) for r in repos} or {None}
    out: list[tuple[str, Path]] = []

    def add(layer, path):
        if path not in [p for _, p in out]:
            out.append((layer, path))

    for path in _rule_files(COMMON).values():
        if any(applies(front_matter(path), role, stage) for role in roles):
            add("共通", path)
    for path in product_rules(prod).values():
        if any(applies(front_matter(path), role, stage) for role in roles):
            owner = path.parent.parent.name  # 継承元のパックのルールは、そのパックの名前で出す
            add(owner if owner == prod.name else f"{owner}（継承）", path)
    for repo, worktree in repos.items():
        pb = playbook(prod, repo) if stage == "build" else None  # 作り方の手順。レビューの観点はパックの review/
        if pb:
            if not pb.is_file():
                raise RuleError(f"{repo} の playbook が無い: {pb}")
            add(f"playbook:{repo}", pb)
        for path in repo_rules(prod, repo, worktree):
            add(f"リポ:{repo}", path)
    return out


def review_viewpoints(prod: P.Product, kind: str) -> Path | None:
    """パックの review/<kind>.md（レビューの観点のプロダクト固有の部分）。子に無ければ継承元のもの。"""
    for p in reversed(product_chain(prod)):
        path = p.dir / "review" / f"{kind}.md"
        if path.is_file():
            return path
    return None


# ---- 禁止パターン（forbid） 00000000-0000-4000-8000-000000000001--------------


def forbids(prod: P.Product, role: str | None, stage: str = "build", task_ticket: str | None = None) -> list[dict]:
    """共通とパック（継承込み）のルールのうち、role・stage に当てはまるものの forbid。{ticket}・{task_ticket} は置き換え済み。
    task_ticket が分からない（None）ときは {task_ticket} も ticket.pattern にする。"""
    files = list(_rule_files(COMMON).values()) + list(product_rules(prod).values())
    out = []
    for path in files:
        meta = front_matter(path)
        if not applies(meta, role, stage):
            continue
        ticket = f"(?:{prod.ticket_pattern})"
        mine = re.escape(task_ticket) if task_ticket else ticket

        def fill(text):
            return text.replace(TICKET, ticket).replace(TASK_TICKET, mine)

        for item in meta.get("forbid", []):
            out.append({**item, "pattern": fill(item["pattern"]),
                        "except": fill(item["except"]) if item.get("except") else None,
                        "rule": path.name})
    return out


def _hit(item: dict, line: str) -> bool:
    return bool(re.search(item["pattern"], line)) and not (item["except"] and re.search(item["except"], line))


def added_lines(diff: str) -> list[tuple[str, int, str]]:
    """`git -c core.quotePath=false diff -U0` の出力から、足した行を (パス, 行番号, 中身) で。削った行・文脈の行は数えない。"""
    out, path, n = [], None, 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[4:].rstrip("\t")  # 空白を含むパスは末尾にタブが付く
            path = None if name == "/dev/null" else name[2:] if name.startswith("b/") else name
        elif line.startswith("@@"):
            m = re.match(r"@@ -\S+ \+(\d+)", line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and path is not None:
            out.append((path, n, line[1:]))
            n += 1
    return out


def violations_in_lines(items: list[dict], lines: list[tuple[str, int, str]]) -> list[str]:
    """足した行への違反（`ファイル:行 [ルール] 中身 → message`）。"""
    out = []
    for item in items:
        if "added_lines" not in item["where"]:
            continue
        for path, n, text in lines:
            if any(fnmatch.fnmatch(path, g) for g in item["paths"]) and _hit(item, text):
                out.append(f"{path}:{n} [{item['rule']}] `{text.strip()[:80]}` → {item['message']}")
    return out


def violations_in_texts(items: list[dict], where: str, texts: list[str]) -> list[str]:
    """commit_subject・pr_md・replies への違反（texts の 1 要素 = 1 行）。"""
    return [f"[{item['rule']}] `{text.strip()[:80]}` → {item['message']}"
            for item in items if where in item["where"] for text in texts if _hit(item, text)]
