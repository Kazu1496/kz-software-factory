"""Compose identical tasks with or without the design portion of the shared skill."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CASES = Path(__file__).with_name("cases") / "test-ticket.json"
SKILL = ROOT / ".claude/skills/sample-test-ticket/SKILL.md"
CANDIDATE = Path(__file__).with_name("candidate.md")
VARIANTS = ("none", "current", "candidate")

TASK = """sample-product の次の仕様から、QA 用テストチケットのケースを設計してください。
設計のみ。外部参照・登録・実行・job の操作は禁止です。以下の出力契約を優先します。
出力は JSON オブジェクトのみ。次のキーの値をすべて配列とし、各セルは文字列で書く。
- factors は [因子,型,水準,区分,根拠] の行配列。区分は 代表/境界/異常。
- cases は [No,受け入れ基準ID,水準,テスト手順,期待結果] の行配列。各行にIDは1個、全因子を「因子=水準; 因子=水準」の形で列挙。同一入力を重ねない。期待結果は 許可/拒否/要確認。
- ac_ids は仕様の受け入れ基準ID一覧。questions は仕様決定者に確認したい質問の一覧。
- 仕様から合否の切り替わる値が決まらない場合、検証可能な境界が確定するまでその因子と、それを含むケースは出力保留（空配列可）。
- 列挙値は仕様の表記、数値は単位なしの半角整数、日付はYYYY-MM-DD。
"""


def design_section(text):
    start = "## ケース設計\n"
    end = "\n## 実施\n"
    if start not in text or end not in text.split(start, 1)[1]:
        raise ValueError("sample-test-ticket のケース設計節を特定できません")
    return text.split(start, 1)[1].split(end, 1)[0].strip()


def prompt(case, variant):
    if variant not in VARIANTS:
        raise ValueError(variant)
    instruction = ""
    if variant != "none":
        instruction = "\n参考手順（ファイル出力は上記JSONで代替）\n" + design_section(SKILL.read_text(encoding="utf-8"))
    if variant == "candidate":
        instruction += "\n" + CANDIDATE.read_text(encoding="utf-8").strip()
    domains = "、".join(f"{k}（{v}）" for k, v in case["domains"].items())
    return f"{TASK}{instruction}\n\n因子名と型は {domains}。\n仕様\n{case['spec']}\n"
