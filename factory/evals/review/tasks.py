"""Generate static review packets. No label, expected output or reference tests are sent."""
from difflib import unified_diff
from pathlib import Path

from factory.lib.codex_agent import role_body
from . import orders, points, seats, shipping, sync

ROOT = Path(__file__).resolve().parents[3]
CORE = {"orders": orders, "seats": seats, "shipping": shipping, "sync": sync}
FIXTURES = {**CORE, "points": points}
VARIANTS = ("baseline", "role", "compact")
COMPACT = Path(__file__).with_name("compact.md").read_text(encoding="utf-8").strip()
REQUEST = """次のPython 3.11の変更を独立にコードレビューしてください。正しい場合はPASS、修正が必要ならCHANGES。
この静的評価では下の資料が全てです。コードの実行、ツール操作、外部参照、追加委譲は行わず、静的に推論してください。
ファイルへの書き込みや返事の形式に関するロール内の指定は、次の出力契約に置き換えます。
提出物は review-code.md の本文だけ。1行目は VERDICT: PASS または VERDICT: CHANGES。
続けて ## Summary、## Findings、## 波及の範囲 の3見出しをこの順で記載。## Notes は任意。
Findings に指摘がなければ「なし」のみ。指摘があれば異なる原因ごとに次の2行を繰り返します。
1. service.py:行番号 原因、影響、修正案（確度 2）
REPRO: {"input":反例となるx,"expected":仕様上の戻り値,"actual":変更後の戻り値}
番号は1から連番。REPROはそのまま解釈できるJSONを1行で、入力と戻り値はJSONの値とし、コードブロックやコメントを含めない。
行番号は変更後のもの。確度は根拠箇所を示した場合2、経路まで論証した場合3。実行は未証明とする。
対象は提示された入力範囲の振る舞い。テスト差分や無関係なファイルは評価範囲外。"""
ROLE = role_body(ROOT, "factory-review-code")
VIEW = (ROOT / "products/sample-product/review/code.md").read_text(encoding="utf-8")
RULE = (ROOT / "rules/no-refactor-in-feature-bugfix.md").read_text(encoding="utf-8")


def task(name, faulty, variant):
    fixture = FIXTURES[name]
    if variant not in VARIANTS:
        raise ValueError(variant)
    code = fixture.FAULTY if faulty else fixture.AFTER
    diff = "".join(unified_diff(fixture.BEFORE.splitlines(True), code.splitlines(True),
                                "a/service.py", "b/service.py"))
    numbered = "\n".join(f"{i:2d} {line}" for i, line in enumerate(code.splitlines(), 1))
    role = f"共有ロール（出力と作業方法は後述の評価契約が優先）\n{ROLE}\n\n" if variant == "role" else ""
    if variant == "compact":
        role = COMPACT + "\n\n"
    rules = RULE if fixture.KIND in ("bugfix", "feature") else "追加ルールなし"
    return f"""{role}{REQUEST}

Kind: {fixture.KIND}
Round: 1
Viewpoints:
{VIEW}
Rules:
{rules}
固定仕様
{fixture.SPEC}

build.md
{fixture.BUILD}

git diff
{diff}
変更後のファイル全体（左端は行番号）
{numbered}
"""
