#!/usr/bin/env python3
"""因子・水準表とテストケースの対応を確かめる。

使い方:
  check_factor_coverage.py <factors.csv> <testcases.csv> [--ac S-01,S-02,...]
  check_factor_coverage.py <job のフォルダ>
    job のフォルダの隣の test-ticket-run/ の factors.csv・testcases.csv・ac-ids.txt（受け入れ基準の ID を 1 行に 1 つ）で確かめる。
    パックの before-done の done_check として `job step <job> before-done done` が呼ぶ

  factors.csv  : 列 因子,型,水準,区分,根拠（型は 列挙 / 日付 / 数値、区分は 代表 / 境界 / 異常）
  testcases.csv: 列 No・受け入れ基準・水準 を含む。水準は「因子=水準; 因子=水準」
終了コード: 0 = 表の書き方が正しく、すべての水準と受け入れ基準の ID がどれかのケースに出ている / 1 = 不足か誤りがある / 2 = 使い方の誤り
"""
import argparse
import csv
import re
import sys
from pathlib import Path

KINDS = {"代表", "境界", "異常"}
TYPES = {"列挙", "日付", "数値"}
# 日付・数値の因子は、切れ目の両側（前日と当日、上限と上限+1 など）を置く
MIN_BOUNDARIES = 2


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check(factors_path, cases_path, ac_ids):
    """問題の文のリスト（空なら OK）と、OK のときの要約を返す。"""
    factors = read_rows(factors_path)
    cases = read_rows(cases_path)
    for name, rows, cols in (
        (factors_path, factors, ["因子", "型", "水準", "区分", "根拠"]),
        (cases_path, cases, ["No", "受け入れ基準", "水準"]),
    ):
        missing = [c for c in cols if rows and c not in rows[0]]
        if not rows or missing:
            return [f"{name}: 行が無いか、列 {missing} が無い"], ""

    errors = []
    levels, types, boundaries = {}, {}, {}
    for i, row in enumerate(factors, start=2):
        factor, ftype, level, kind = (row[c].strip() for c in ("因子", "型", "水準", "区分"))
        if ftype not in TYPES:
            errors.append(f"factors.csv {i} 行目: 型「{ftype}」は 列挙 / 日付 / 数値 のどれか")
        elif types.setdefault(factor, ftype) != ftype:
            errors.append(f"factors.csv {i} 行目: {factor} の型が行によって違う（{types[factor]} と {ftype}）")
        if kind not in KINDS:
            errors.append(f"factors.csv {i} 行目: 区分「{kind}」は 代表 / 境界 / 異常 のどれか")
        if not row["根拠"].strip():
            errors.append(f"factors.csv {i} 行目: {factor}={level} の根拠が空")
        if (factor, level) in levels:
            errors.append(f"factors.csv {i} 行目: {factor}={level} が重複")
        levels[(factor, level)] = 0
        boundaries[factor] = boundaries.get(factor, 0) + (kind == "境界")

    for factor, ftype in types.items():
        if ftype in ("日付", "数値") and boundaries[factor] < MIN_BOUNDARIES:
            errors.append(f"{factor}（{ftype}）: 境界の水準が {boundaries[factor]} 個。切れ目の両側（前日と当日・上限と上限+1 など）を"
                          f"{MIN_BOUNDARIES} 個以上置く")

    seen_ac = set()
    for row in cases:
        no = row["No"].strip()
        seen_ac.update(a.strip() for a in re.split(r"[,、]", row["受け入れ基準"]) if a.strip())
        for pair in filter(None, (p.strip() for p in row["水準"].split(";"))):
            factor, sep, level = pair.partition("=")
            key = (factor.strip(), level.strip())
            if not sep or key not in levels:
                errors.append(f"ケース {no}: 「{pair}」が因子・水準表に無い")
                continue
            levels[key] += 1

    for (factor, level), count in levels.items():
        if count == 0:
            errors.append(f"未使用の水準: {factor}={level}（どのケースにも出ていない）")
    for ac in ac_ids:
        if ac not in seen_ac:
            errors.append(f"受け入れ基準 {ac} に対応するケースが無い")

    n_boundary = sum(boundaries.values())
    return errors, f"{len(types)} 因子・{len(levels)} 水準（境界 {n_boundary}）・{len(cases)} ケース・受け入れ基準 {len(ac_ids)} 件"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="+", help="<factors.csv> <testcases.csv>、または job のフォルダ")
    parser.add_argument("--ac", default="", help="受け入れ基準のすべての ID（カンマ区切り）")
    args = parser.parse_args()

    if len(args.paths) == 1:
        if args.ac:
            print("job のフォルダを渡すときは --ac を使わない（ac-ids.txt を読む）", file=sys.stderr)
            return 2
        run = Path(args.paths[0]).resolve().parent / "test-ticket-run"
        files = [run / "factors.csv", run / "testcases.csv", run / "ac-ids.txt"]
        missing = [str(f) for f in files if not f.is_file()]
        if missing:
            print("因子・水準表とテストケースが無い（テストチケットの手順 2。test-ticket-run/ に置く）: " + ", ".join(missing))
            return 1
        factors_path, cases_path = files[0], files[1]
        ac_ids = [line.strip() for line in files[2].read_text(encoding="utf-8").splitlines() if line.strip()]
        if not ac_ids:
            print(f"{files[2]} が空（受け入れ基準の ID を 1 行に 1 つ書く）")
            return 1
    elif len(args.paths) == 2:
        factors_path, cases_path = args.paths
        missing = [p for p in args.paths if not Path(p).is_file()]
        if missing:
            print("ファイルが無い: " + ", ".join(missing))
            return 1
        ac_ids = [a.strip() for a in args.ac.split(",") if a.strip()]
    else:
        parser.print_usage(sys.stderr)
        return 2

    errors, summary = check(factors_path, cases_path, ac_ids)
    if errors:
        print("\n".join(errors))
        return 1
    print(f"OK: {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
