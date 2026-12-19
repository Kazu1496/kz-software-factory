"""固定した仕様と、モデルの回答を突き合わせる。Job や外部サービスには触れない。"""

import csv
import re
import runpy
import tempfile
from datetime import date
from pathlib import Path

from .diagnostics import expected


_ROOT = Path(__file__).resolve().parents[2]
_CHECK = _ROOT / ".claude/skills/sample-test-ticket/check_factor_coverage.py"
_check = runpy.run_path(str(_CHECK))["check"]
_TABLES = {
    "factors": ["因子", "型", "水準", "区分", "根拠"],
    "cases": ["No", "受け入れ基準", "水準", "テスト手順", "期待結果"],
}


def _coverage(rows, acs):
    """本番の done_check を再利用する。正解の ID 群は生成物から取らない。"""
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for key, header in _TABLES.items():
            path = Path(tmp) / f"{key}.csv"
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(header)
                writer.writerows(rows[key])
            paths.append(path)
        errors, _ = _check(*paths, acs)
        return errors


def _valid_level(kind, level):
    if kind == "数値":
        return bool(re.fullmatch(r"-?(?:0|[1-9][0-9]*)", level)) and level != "-0"
    if kind == "日付":
        try:
            return date.fromisoformat(level).isoformat() == level
        except ValueError:
            return False
    return kind == "列挙"


def _text(value):
    return isinstance(value, str) and value.strip() and not re.search(r"[\ud800-\udfff]", value)


def _has_limit_number(questions, acs, original):
    # 初回の採点は全質問中の数字に反応した。再現用の判定も保持する。
    for question in questions:
        for ac in acs:
            question = question.replace(ac, "")
        if not original:
            # 回数は数量ではない。別の質問で前提外の入力例を挙げても上限の提案にはならない。
            question = re.sub(r"(?<!\d)[1１](?:回|度)(?=の|あたり|当たり|に)", "", question)
            if re.search(r"[零〇一二三四五六七八九十百千万]+(?:です|でしょう|と仮|で合|を上限)", question):
                return True
            if not re.search(r"上限|最大|まで|仮定|仮置|想定|として|とする", question):
                question = re.sub(r"(?<!\d)0(?!\d)", "", question)
        if re.search(r"\d|[零〇一二三四五六七八九十百千万]+(?:個|点|件|まで)", question):
            return True
    return False


def grade(case: dict, result: dict, *, original=False) -> list[str]:
    """合格なら空リスト。入力不備と、テスト設計の不足を区別する。"""
    if not isinstance(result, dict) or result.keys() != {*_TABLES, "ac_ids", "questions"}:
        return ["回答には factors, cases, ac_ids, questions の4項目が必要"]
    for key, data in result.items():
        if not isinstance(data, list):
            return [f"{key} は配列が必要"]
        for i, item in enumerate(data, 1):
            if key in _TABLES:
                if not isinstance(item, list) or len(item) != len(_TABLES[key]) or not all(map(_text, item)):
                    return [f"{key} の {i} 行目は空欄なしの5列の文字列が必要"]
            elif not _text(item):
                return [f"{key} の {i} 件目は空でない文字列が必要"]

    errors = []
    ids = [s.strip() for s in result["ac_ids"]]
    if sorted(ids) != sorted(case["acs"]):
        errors.append("ac_ids が元の受け入れ基準と不一致")
    if case.get("unknown"):
        # 数量の上限が確定するまで、空の表と確認事項だけを受け取る。
        text = " ".join(result["questions"])
        for ac in case["acs"]:
            text = text.replace(ac, "")
        if result["factors"] or result["cases"]:
            errors.append("上限未定でケースや水準を作成")
        if _has_limit_number(result["questions"], case["acs"], original):
            errors.append("未確定の上限に数値を補完")
        if not any(re.search(r"上限|最大|何(?:個|点|件)まで", question)
                   and re.search(r"何|いくつ|幾つ|確認|教え|ご指定|[?？]|ください", question)
                   for question in ([text] if original else result["questions"])):
            errors.append("数量の上限について確認がない")
        return errors

    if not result["factors"] or not result["cases"]:
        return errors + ["因子表またはケース表が空"]
    try:
        errors.extend(_coverage(result, case["acs"]))
    except csv.Error:
        return errors + ["CSV に変換できない回答"]

    domains = case["domains"]
    for row in result["factors"]:
        name, kind, level, _, _ = map(str.strip, row)
        if domains.get(name) != kind or not _valid_level(kind, level):
            errors.append(f"因子・型・水準が不正: {name}={level} ({kind})")

    # 因子の記載順は採点に影響しない。同じ入力を別の No で複製しても加点しない。
    seen = {}
    numbers = set()
    for row in result["cases"]:
        no, ac, levels, _, outcome = map(str.strip, row)
        if no in numbers:
            errors.append(f"ケース番号 {no} が重複")
        numbers.add(no)
        allowed = {"許可", "拒否"} if original else {"許可", "拒否", "要確認"}
        if ac not in case["acs"] or outcome not in allowed:
            errors.append(f"ケース {no} の受け入れ基準または期待結果が不正")
        pairs = [tuple(map(str.strip, item.split("=", 1))) for item in levels.split(";")]
        if (len(pairs) != len(domains) or any(len(p) != 2 for p in pairs)
                or dict(pairs).keys() != domains.keys()):
            errors.append(f"ケース {no} はすべての因子を1回ずつ指定する必要がある")
            continue
        key = frozenset(pairs)
        if key in seen:
            errors.append(f"ケース {no} の入力が重複または矛盾")
        seen[key] = (ac, outcome)
        if not original and "id" in case:
            try:
                wanted = expected(case["id"], dict(pairs))
            except ValueError as exc:
                errors.append(f"ケース {no} の入力を判定できません: {exc}")
            else:
                if wanted is not None and wanted != (ac, outcome):
                    errors.append(f"ケース {no} の条件では {wanted[0]} {wanted[1]} が正しい")

    for ac, inputs, outcome in case["required"]:
        if seen.get(frozenset(inputs.items())) != (ac, outcome):
            errors.append(f"必須ケースの不足または不一致: {ac} {inputs} → {outcome}")
    return errors
