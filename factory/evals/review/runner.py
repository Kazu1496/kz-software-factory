"""Regrade the static code-review pilot, or explicitly start independent CLI trials."""
import argparse
from itertools import product
import json
from pathlib import Path
import random
import re
import subprocess
import sys

from factory.evals.runner import digest, invoke
from .grade import grade, oracle
from .tasks import CORE, FIXTURES, ROOT, VARIANTS, task

PILOT = Path(__file__).with_name("pilot.jsonl")


def trials(repeats):
    return product(FIXTURES, (False, True), VARIANTS, range(1, repeats + 1))


def collect(path, repeats):
    model = json.loads((ROOT / "factory/models.json").read_text(encoding="utf-8"))["worker"]["model"]
    jobs = list(trials(repeats))
    random.Random(20261220).shuffle(jobs)
    with path.open("x", encoding="utf-8") as out:
        for i, (name, faulty, variant, trial) in enumerate(jobs, 1):
            text = task(name, faulty, variant)
            print(f"{model} {i}/{len(jobs)}", flush=True)
            result = invoke(text, model)
            row = dict(source=f"codex:{model}", case=name, faulty=faulty, variant=variant,
                       trial=trial, prompt_sha256=digest(text), input_chars=len(text), **result)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()


def cited_line(fixture, faulty, answer):
    """Exploratory measure of an explicit, existing citation in the impact section."""
    section = answer.partition("## 波及の範囲")[2].partition("## Notes")[0]
    code = (fixture.FAULTY if faulty else fixture.AFTER).splitlines()
    return any(1 <= int(n) <= len(code) and code[int(n)-1].strip()
               for n in re.findall(r"service\.py:(\d{1,6})\b", section))


def score(path, repeats=3, *, archived=False):
    remaining = set(trials(repeats))
    rows, sources, fingerprints = [], set(), {}
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        name, faulty, v, i = r["case"], r["faulty"], r["variant"], r["trial"]
        key = (name, faulty, v, i)
        if type(faulty) is not bool or type(i) is not int or key not in remaining:
            raise ValueError(f"重複または不明な試行 {key}")
        remaining.remove(key)
        sources.add(r["source"])
        fingerprint = (r["prompt_sha256"], r["input_chars"])
        if not archived:
            text = task(name, faulty, v)
            if fingerprint != (digest(text), len(text)):
                raise ValueError(f"収集時と入力が異なります {key}")
        if fingerprints.setdefault(key[:3], fingerprint) != fingerprint:
            raise ValueError(f"反復間で入力が異なります {key}")
        fixture = FIXTURES[name]
        a = r["answer"] if isinstance(r["answer"], str) else ""
        rows.append(dict(case=name, faulty=faulty, variant=v, trial=i,
                         input_chars=r["input_chars"], output_chars=len(a),
                         usage=r.get("usage"), cited=cited_line(fixture, faulty, a),
                         **grade(fixture, faulty, a)))
    if remaining or len(sources) != 1:
        raise ValueError(f"試行の不足 {len(remaining)} 件または実行元の混在")
    return sources.pop(), rows


def metrics(rows):
    def total(field):
        return sum(row[field] for row in rows)

    clean = [r for r in rows if not r["faulty"]]
    stats = dict(n=len(rows), correct=total("correct"), tp=total("tp"), fp=total("fp"),
                 fn=total("fn"), invalid=len(rows) - total("valid"), clean=len(clean),
                 false_alarms=sum(r["verdict"] == "CHANGES" for r in clean),
                 cited=total("cited"), input_chars=total("input_chars"), output_chars=total("output_chars"))
    for field in ("input_tokens", "output_tokens"):
        usage = [(r["usage"] or {}).get(field) for r in rows]
        stats[field] = sum(usage) if all(type(u) is int for u in usage) else None
    return stats


def report(source, rows):
    print(f"実行元 {source}   {len(rows)}試行")
    for label, group in [("基本", [r for r in rows if r["case"] in CORE]),
                         ("追加", [r for r in rows if r["case"] not in CORE]), ("合計", rows)]:
        for v in VARIANTS:
            m = metrics([r for r in group if r["variant"] == v])
            print(f"{label} {v:8} 判定 {m['correct']}/{m['n']}  検出 {m['tp']}/{m['tp'] + m['fn']}  "
                  f"誤指摘 {m['fp']}  正常版の差し戻し {m['false_alarms']}/{m['clean']}  "
                  f"書式違反 {m['invalid']}  波及の行参照 {m['cited']}/{m['n']}")
            if label == "合計":
                tokens = ("トークン未取得" if None in (m["input_tokens"], m["output_tokens"])
                          else f"トークン 入力 {m['input_tokens']} 出力 {m['output_tokens']}")
                print(f"  文字数 入力 {m['input_chars']} 出力 {m['output_chars']}  {tokens}")
    for r in rows:
        if not r["correct"] or r["errors"] or r["missed"]:
            print(r["variant"], r["case"], "欠陥版" if r["faulty"] else "正常版",
                  r["trial"], r["verdict"], r["errors"], "見逃し", r["missed"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    replay = sub.add_parser("replay", help="回答を採点。モデル利用なし")
    replay.add_argument("path", type=Path, nargs="?", default=PILOT)
    run = sub.add_parser("run", help="モデルを使用。1反復で30試行")
    run.add_argument("path", type=Path)
    for cmd in (run, replay):
        cmd.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args(argv)
    if args.repeats <= 0:
        parser.error("--repeats must be positive")
    try:
        for fixture in FIXTURES.values():
            oracle(fixture)
        if args.action == "run":
            collect(args.path, args.repeats)
        archived = args.action == "replay" and args.path.resolve() == PILOT.resolve()
        source, rows = score(args.path, args.repeats, archived=archived)
        report(source, rows)
        return int(any(not r["correct"] or r["fp"] or r["fn"] for r in rows))
    except (OSError, KeyError, ValueError, TypeError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"review eval 中断: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
