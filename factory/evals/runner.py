"""Manual, read-only sample-test-ticket eval. Replaying answers never starts Codex."""
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .diagnostics import outside_quantity
from .grade import grade
from .prompts import CASES, ROOT, VARIANTS, prompt

PILOT = Path(__file__).with_name("pilot.jsonl")


def digest(task):
    return hashlib.sha256(task.encode()).hexdigest()


def invoke(task, model):
    """One disposable session. Record only the answer, duration and usage."""
    with tempfile.TemporaryDirectory(prefix="ticket-eval-") as directory:
        output = Path(directory) / "last.txt"
        args = [
            "codex", "exec", "--skip-git-repo-check", "--ignore-user-config",
            "--ephemeral", "--sandbox", "read-only", "--json",
            "-c", "sqlite_home=" + json.dumps(directory),
            "-c", "log_dir=" + json.dumps(directory),
            "--model", model, "--output-last-message", str(output), "-",
        ]
        start = time.monotonic()
        proc = subprocess.run(args, cwd=directory, input=task, encoding="utf-8",
                              stdout=subprocess.PIPE, timeout=300)
        if proc.returncode or not output.is_file():
            raise RuntimeError(f"Codex の実行失敗 (exit {proc.returncode})")
        elapsed = round(time.monotonic() - start, 2)
        usage = None
        for line in proc.stdout.splitlines():
            event = json.loads(line)
            if event.get("type") == "turn.completed":
                usage = event.get("usage")
            if event.get("item", {}).get("type") in {
                "command_execution", "file_change", "mcp_tool_call", "web_search"
            }:
                raise RuntimeError("ツール操作があり比較対象から除外。実行を中断します")
        answer = output.read_text(encoding="utf-8").strip()
        if not answer:
            raise RuntimeError("最終回答がありません")
        try:
            return dict(answer=json.loads(answer), seconds=elapsed, usage=usage)
        except json.JSONDecodeError:
            # A non-JSON answer is a task failure, not an infrastructure error.
            return dict(answer=answer, seconds=elapsed, usage=usage)


def collect(path, cases, repeats):
    model = json.loads((ROOT / "factory/models.json").read_text(encoding="utf-8"))["worker"]["model"]
    with path.open("x", encoding="utf-8") as stream:
        for trial in range(1, repeats + 1):
            for index, case in enumerate(cases.values()):
                # Rotate the ordering to avoid always running one variant first.
                start = (trial - 1 + index) % len(VARIANTS)
                for variant in VARIANTS[start:] + VARIANTS[:start]:
                    task = prompt(case, variant)
                    print(f"{model} {trial}/{repeats} {case['id']} {variant}", flush=True)
                    row = dict(source=f"codex:{model}", variant=variant, case=case["id"],
                               trial=trial, prompt_sha256=digest(task), **invoke(task, model))
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                    stream.flush()


def score(path, cases, repeats, *, verify_prompts=True):
    hashes = {}
    seen = set()
    sources = set()
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        v, key, i = r["variant"], r["case"], r["trial"]
        if (v not in VARIANTS or key not in cases or type(i) is not int or not 1 <= i <= repeats
                or (v, key, i) in seen):
            raise ValueError(f"重複または未知の試行 {v}/{key}/{i}")
        seen.add((v, key, i))
        sources.add(r["source"])
        case, answer = cases[key], r["answer"]
        saved = hashes.setdefault((v, key), r["prompt_sha256"])
        if saved != r["prompt_sha256"] or (verify_prompts and saved != digest(prompt(case, v))):
            raise ValueError(f"入力が収集時と異なります {v}/{key}/{i}")
        errors = grade(case, answer)
        original = grade(case, answer, original=True)
        rows.append(dict(variant=v, case=key, trial=i, errors=errors, initial_errors=original,
                         outside=outside_quantity(case, answer) if not errors else None,
                         count=len(answer["cases"]) if not errors else None))
    if len(sources) != 1 or len(rows) != len(cases) * len(VARIANTS) * repeats:
        raise ValueError("実行元が混在しているか、試行が不足しています")
    return sources.pop(), rows


def report(source, rows):
    print(f"実行元 {source}  /  全{len(rows)}試行")
    for variant in VARIANTS:
        group = [r for r in rows if r["variant"] == variant]
        counts = [r["outside"] for r in group if r["outside"] is not None]
        initial = sum(not r["initial_errors"] for r in group)
        passed = sum(not r["errors"] for r in group)
        total = sum(r["count"] or 0 for r in group)
        print(f"{variant:10} 初回 {initial}/{len(group)}  修正後 {passed}/{len(group)}  "
              f"合格回答中で前提外を判定した回答 {sum(bool(n) for n in counts)}/{len(counts)} "
              f"({sum(counts)}行)  合格回答のケース計 {total}行")
        for r in group:
            if r["errors"] or r["initial_errors"]:
                print(f"  {r['case']} #{r['trial']} 初回 {r['initial_errors']} 修正後 {r['errors']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    replay = commands.add_parser("replay", help="保存した回答を再採点する")
    replay.add_argument("path", type=Path, nargs="?", default=PILOT)
    live = commands.add_parser("run", help="Codex を実行する。モデル利用枠を消費")
    live.add_argument("path", type=Path, help="新規 JSONL ファイル")
    for cmd in (replay, live):
        cmd.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    try:
        cases = {c["id"]: c for c in json.loads(CASES.read_text(encoding="utf-8"))}
        if args.action == "run":
            collect(args.path, cases, args.repeats)
        # The archived pilot belongs to its original commit, even after edits to SKILL.md.
        historical = args.action == "replay" and args.path.resolve() == PILOT.resolve()
        source, rows = score(args.path, cases, args.repeats, verify_prompts=not historical)
        report(source, rows)
        return int(any(r["errors"] for r in rows))
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"eval 中断: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
