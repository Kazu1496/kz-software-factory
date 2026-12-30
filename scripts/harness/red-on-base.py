#!/usr/bin/env python3
"""変えたテストが、直す前のコード（起点）では落ちることを確かめる。

直す前でも通るテストは、直したことを何も確かめていない（#325）。
起点を一時フォルダに取り出し、今の factory/tests/ の変更だけを重ねて、変えたテストのモジュールを流す。

使い方: scripts/harness/red-on-base.py <起点のコミット>（リポのルートで。コミットしていない変更も見る）
終了コード: 0 = 起点で落ちた、またはコードを変えていない / 1 = テストが無い、または起点でも通る / 2 = 使い方の誤り
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TEST = re.compile(r"factory/tests/(test_\w+)\.py")
CODE = re.compile(r"(factory|scripts)/.*(?<!\.md)")


def git(*args, cwd="."):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def changed_files(base):
    """起点から足した・変えたファイル（未追跡を含む）と、消したファイル。"""
    out = git("diff", "--name-only", "--no-renames", "-z", base) + git("ls-files", "--others", "--exclude-standard", "-z")
    names = sorted({n for n in out.split("\0") if n})
    return [n for n in names if Path(n).is_file()], [n for n in names if not Path(n).is_file()]


def main(argv):
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        base = git("rev-parse", "--verify", f"{argv[0]}^{{commit}}").strip()
    except subprocess.CalledProcessError as e:
        print(f"起点が見つからない: {argv[0]}: {e.stderr.strip()}", file=sys.stderr)
        return 2
    present, removed = changed_files(base)
    tests = [n for n in present if n.startswith("factory/tests/")]
    modules = [m.group(1) for n in tests if (m := TEST.fullmatch(n))]
    code = [n for n in present + removed if CODE.fullmatch(n) and not n.startswith("factory/tests/")]
    if not code:
        print("factory/・scripts/ のコードの変更なし。起点では流さない")
        return 0
    if not modules:
        print("コードを変えたのに、factory/tests/ のテストを足しても変えてもいない: " + ", ".join(code))
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "base"
        git("clone", "-q", "--shared", "--no-checkout", ".", str(tree))
        git("checkout", "-q", "--detach", base, cwd=tree)
        for n in tests:
            (tree / n).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(n, tree / n)
        res = subprocess.run([sys.executable, "-m", "unittest", *(f"factory.tests.{m}" for m in modules)],
                             cwd=tree, capture_output=True, text=True, errors="replace",
                             env={**os.environ, "PYTHONPATH": "factory/tests"})
    failed = re.findall(r"^(?:FAIL|ERROR): (.+)$", res.stderr, re.M)
    if res.returncode == 0 or not failed:
        print("変えたテストが、直す前のコードでも全部通る（直したことを確かめていない）: " + ", ".join(modules))
        print(res.stderr[-1500:])
        return 1
    print("直す前のコードで落ちたテスト:")
    print("\n".join(f"- {n}" for n in failed))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
