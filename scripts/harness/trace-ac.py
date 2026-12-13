#!/usr/bin/env python3
"""plan の受け入れ条件（AC）と、テスト・受け入れ観点の対応を機械判定する（センサー）。

テストコードにはローカルな ID を書かない（comment-guideline）ので、対応は plan 側の表に持たせる。

使い方:
  scripts/harness/trace-ac.py tests  <plan-be.md> <worktree> <起点ブランチ>
      plan-be.md の「## 受け入れ条件」と「## テスト対応表」を、起点からの差分で追加された
      Python のテスト関数と突き合わせる（factory の gate が task gate で呼ぶ）
  scripts/harness/trace-ac.py accept <plan-fe-*.md> <受け入れ観点.md>...
      plan-fe の「## 受け入れ条件」の各 AC が、受け入れ観点のどこかで参照されているかを見る（factory-design の D2-P）

終了コード: 0 = OK / 1 = 対応の抜け・食い違いあり（内容を表示）/ 2 = 引数・書式・環境エラー
"""

import os
import re
import subprocess
import sys

AC_ID = re.compile(r"^AC-\d+$")
AC_REF = re.compile(r"\bAC-\d+\b")
OUT_OF_AC = "AC外"
TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(")


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        die(f"読めません: {path}: {e}")


def section_rows(text, heading, path):
    """`## <heading>` の節にある表の行を、セルのリストで返す（見出し行・区切り行は除く）。"""
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if l.strip() == f"## {heading}"), None)
    if start is None:
        die(f"書式エラー: 「## {heading}」の節がありません: {path}")
    rows = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
            continue
        rows.append(cells)
    # 先頭行は見出し
    return rows[1:] if rows else []


def acceptance_criteria(plan):
    text = read(plan)
    acs = {}
    for cells in section_rows(text, "受け入れ条件", plan):
        if not cells or not AC_ID.match(cells[0]):
            die(f"書式エラー: 受け入れ条件の 1 列目は AC-<番号>: {' | '.join(cells)}")
        acs[cells[0]] = cells[1] if len(cells) > 1 else ""
    if not acs:
        die(f"書式エラー: 受け入れ条件の表に行がありません: {plan}")
    return text, acs


def git(worktree, *args):
    r = subprocess.run(["git", "-C", worktree, *args], capture_output=True, text=True)
    if r.returncode != 0:
        die(f"git {' '.join(args)} が失敗: {r.stderr.strip()}")
    return r.stdout


def is_py_test(path):
    name = os.path.basename(path)
    return path.endswith(".py") and (
        "/tests/" in f"/{path}" or name.startswith("test_") or name.endswith("_test.py")
    )


def added_tests(worktree, base):
    """起点から追加されたテスト関数を {(ファイル, 関数名)} で返す。"""
    found = set()
    tracked = [p for p in git(worktree, "diff", "--name-only", base).splitlines() if is_py_test(p)]
    for path in tracked:
        for line in git(worktree, "diff", "-U0", base, "--", path).splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                m = TEST_DEF.match(line[1:])
                if m:
                    found.add((path, m.group(1)))
    untracked = git(worktree, "ls-files", "--others", "--exclude-standard").splitlines()
    for path in (p for p in untracked if is_py_test(p)):
        for line in read(os.path.join(worktree, path)).splitlines():
            m = TEST_DEF.match(line)
            if m:
                found.add((path, m.group(1)))
    return found


def parse_test_ref(ref):
    """`apps/x/tests/test_y.py::TestClass::test_name` → (ファイル, 関数名)。クラスは省略可。"""
    ref = ref.strip("`")
    parts = ref.split("::")
    if len(parts) < 2 or not parts[0].endswith(".py") or not parts[-1].startswith("test_"):
        return None
    return parts[0], parts[-1]


def cmd_tests(plan, worktree, base):
    if not os.path.isdir(worktree):
        die(f"worktree がありません: {worktree}")
    text, acs = acceptance_criteria(plan)
    mapping = section_rows(text, "テスト対応表", plan)
    added = added_tests(worktree, base)

    problems = []
    covered = set()
    mapped_tests = set()
    for cells in mapping:
        if len(cells) < 2:
            problems.append(f"対応表の行の列が足りない: {' | '.join(cells)}")
            continue
        ac, ref = cells[0], cells[1]
        test = parse_test_ref(ref)
        if test is None:
            problems.append(f"テストの書式が `ファイル::テスト名` ではない: {ref}")
            continue
        mapped_tests.add(test)
        if ac == OUT_OF_AC:
            if len(cells) < 3 or not cells[2]:
                problems.append(f"{OUT_OF_AC} のテストに理由（3 列目）が無い: {ref}")
        elif ac not in acs:
            problems.append(f"受け入れ条件に無い AC を参照している: {ac} → {ref}")
        else:
            covered.add(ac)
        path, name = test
        full = os.path.join(worktree, path)
        if not os.path.isfile(full) or not any(
            (m := TEST_DEF.match(l)) and m.group(1) == name for l in read(full).splitlines()
        ):
            problems.append(f"対応表のテストが worktree に無い: {ref}")

    missing = [ac for ac in acs if ac not in covered]
    unmapped = sorted(added - mapped_tests)

    if missing:
        problems.append("テストが無い AC:")
        problems += [f"    {ac}: {acs[ac]}" for ac in missing]
    if unmapped:
        problems.append(f"対応表に無い追加テスト（AC に足すか、{OUT_OF_AC} として理由を書く）:")
        problems += [f"    {p}::{n}" for p, n in unmapped]

    print(f"--- AC {len(acs)} 件 / 対応表 {len(mapping)} 行 / 追加テスト {len(added)} 件（起点 {base}）")
    out_of_ac = [c for c in mapping if c and c[0] == OUT_OF_AC]
    if out_of_ac:
        print(f"--- {OUT_OF_AC} のテスト（人が妥当か見る）")
        for c in out_of_ac:
            print(f"    {c[1]}: {c[2] if len(c) > 2 else ''}")
    return report(problems, "全 AC にテストがあり、追加テストはすべて対応表にある")


def cmd_accept(plan, docs):
    _, acs = acceptance_criteria(plan)
    referenced = set()
    for doc in docs:
        referenced |= set(AC_REF.findall(read(doc)))
    problems = []
    missing = [ac for ac in acs if ac not in referenced]
    unknown = sorted(referenced - set(acs), key=lambda s: int(s.split("-")[1]))
    if missing:
        problems.append("受け入れ観点が無い AC:")
        problems += [f"    {ac}: {acs[ac]}" for ac in missing]
    if unknown:
        problems.append(f"受け入れ条件に無い AC を参照している: {', '.join(unknown)}")
    print(f"--- AC {len(acs)} 件 / 観点ファイル {len(docs)} 件")
    return report(problems, "全 AC に受け入れ観点がある")


def report(problems, ok_msg):
    if problems:
        print("NG:")
        for p in problems:
            print(p if p.startswith("    ") else f"  {p}")
        return 1
    print(f"OK: {ok_msg}")
    return 0


def main(argv):
    if len(argv) >= 2 and argv[1] == "tests" and len(argv) == 5:
        return cmd_tests(*argv[2:])
    if len(argv) >= 4 and argv[1] == "accept":
        return cmd_accept(argv[2], argv[3:])
    die(__doc__.strip())


if __name__ == "__main__":
    sys.exit(main(sys.argv))
