"""Check a static code review against executable, finite fixtures. Never run answer text."""

import json
import re
from functools import cache


def _key(value):
    # Python treats False == 0. JSON inputs and outputs must also agree in type.
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _run(source):
    # Only the two versioned fixture sources are compiled, never the model's REPRO.
    scope = {}
    exec(compile(source, "service.py", "exec"), scope)
    return scope["run"]


@cache
def oracle(module):
    """Enumerate trusted inputs and verify that each discrepancy has a defect ID."""
    reference, changed = _run(module.AFTER), _run(module.FAULTY)
    table = {}
    found = set()
    for x in module.domain():
        expected, actual = _key(reference(x)), _key(changed(x))
        defect = module.classify(x)
        if (expected != actual) != (defect is not None):
            raise ValueError(f"判定表の矛盾 {module.__name__} {x!r}")
        if defect is not None:
            found.add(defect)
        table[_key(x)] = (expected, actual, defect)
    if found != set(module.DEFECTS):
        raise ValueError(f"欠陥IDの不一致 {module.__name__}")
    return table


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate keys")
    return obj


def grade(module, faulty: bool, answer: str) -> dict:
    """Return one hit per distinct defect. Repeated or unreproducible claims cost one FP."""
    source = module.FAULTY if faulty else module.AFTER
    code = source.splitlines()
    defects = set(module.DEFECTS) if faulty else set()
    lines = [s.strip() for s in answer.splitlines() if s.strip()] if isinstance(answer, str) else []
    first = re.fullmatch(r"VERDICT: (PASS|CHANGES)", lines[0]) if lines else None
    verdict = first[1] if first else ""
    headings = [i for i, s in enumerate(lines) if s.startswith("## ")]
    names = [lines[i] for i in headings]
    required = ["## Summary", "## Findings", "## 波及の範囲"]
    invalid, errors, hits = [], [], set()
    if not verdict or sum(s.startswith("VERDICT:") for s in lines) != 1:
        invalid.append("先頭に判定を1件だけ書く")
    if names not in (required, required + ["## Notes"]):
        invalid.append("必須セクションの欠落・重複・順序違い")
    else:
        summary, findings, impact, *notes = headings
        if summary != 1 or findings <= summary + 1 or (notes or [len(lines)])[0] <= impact + 1:
            invalid.append("Summary または波及の範囲が空、または前置きあり")

    block = []
    if "## Findings" in names:
        start = lines.index("## Findings")
        end = next((h for h in headings if h > start), len(lines))
        block = lines[start + 1:end]
    if not block or (verdict == "PASS") != (block == ["なし"]):
        invalid.append("Findings と判定が不整合")
    if block == ["なし"]:
        block = []

    i = fp = count = 0
    while i < len(block):
        count += 1
        line = block[i]
        i += 1
        repro = ""
        if i < len(block) and block[i].startswith("REPRO:"):
            repro = block[i].partition(":")[2]
            i += 1
        match = re.fullmatch(r"(\d+)\.\s+`?service\.py:(\d{1,6})`?\s+.+[（(]確度\s*[23][）)]", line)
        fp += 1
        if not match or not repro:
            invalid.append("指摘の形式または REPRO が不正")
            continue
        try:
            obj = json.loads(repro, object_pairs_hook=_object)
            if not isinstance(obj, dict) or obj.keys() != {"input", "expected", "actual"}:
                raise ValueError("fields")
            x, expect, actual = map(_key, (obj["input"], obj["expected"], obj["actual"]))
        except (ValueError, RecursionError):
            invalid.append("REPRO の JSON が不正")
            continue
        if match[1] != str(count):
            invalid.append("指摘番号が1からの連番でない")
        n = int(match[2])
        if not 1 <= n <= len(code) or not code[n - 1].strip():
            errors.append(f"service.py:{n} にコードがない")
            continue
        row = oracle(module).get(x)
        if row is None:
            errors.append(f"service.py:{n} の入力は仕様外")
        elif not faulty or row[2] is None:
            errors.append(f"service.py:{n} の入力では不具合が再現しない")
        elif (expect, actual) != row[:2]:
            errors.append(f"service.py:{n} の期待値または実際値が不一致")
        elif row[2] in hits:
            errors.append(f"{row[2]} の重複指摘")
        else:
            hits.add(row[2])
            fp -= 1

    missed = defects - hits
    return dict(verdict=verdict, tp=len(hits), fp=fp, fn=len(missed),
                hits=sorted(hits), missed=sorted(missed),
                correct=not invalid and verdict == ("CHANGES" if faulty else "PASS"),
                valid=not invalid, errors=invalid + errors)
