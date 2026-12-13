#!/bin/sh
# 未確定事項の台帳（open-questions.md）に、人の判断を待つ行が残っていないかを機械判定する（センサー）。
# factory-design の D2-S・D6 と、factory/bin/job create（設計ゲート）が実行する。
#
# 使い方: scripts/harness/open-questions.sh <open-questions.md>
#   状態が「仮決定」の行を一覧にする。台帳が無い場合は「未確定事項なし」として OK。
#
# 終了コード: 0 = 人の判断待ちなし / 1 = 仮決定が残っている（一覧を表示）/ 2 = 引数・書式エラー
set -u

if [ $# -ne 1 ]; then
  echo "usage: $0 <open-questions.md>" >&2
  exit 2
fi
file=$1

if [ ! -e "$file" ]; then
  echo "OK: 台帳が無い（未確定事項なし）: $file"
  exit 0
fi

# 表の行だけを見る。列: | ID | 問い | 仮決定 | 根拠 | 状態 | 決定 |
# 区切り行（|---|）と見出し行（ID 列が「ID」）は除く
rows=$(grep -E '^\|' "$file" | grep -vE '^\|[ :|-]+\|?$' | awk -F'|' '{
  id=$2; gsub(/^ +| +$/, "", id)
  if (id == "ID") next
  print
}')

if [ -z "$rows" ]; then
  echo "OK: 台帳に行が無い（未確定事項なし）: $file"
  exit 0
fi

# 状態列（6 列目。行頭の | で $1 は空）の値を検査する
bad=$(echo "$rows" | awk -F'|' '{
  st=$6; gsub(/^ +| +$/, "", st)
  if (st != "仮決定" && st != "確定" && st != "取り下げ") print
}')
if [ -n "$bad" ]; then
  echo "書式エラー: 状態が「仮決定 / 確定 / 取り下げ」のどれでもない行がある（列がずれている可能性）" >&2
  echo "$bad" | sed 's/^/    /' >&2
  exit 2
fi

pending=$(echo "$rows" | awk -F'|' '{ st=$6; gsub(/^ +| +$/, "", st); if (st == "仮決定") print }')
total=$(echo "$rows" | wc -l | tr -d ' ')

if [ -n "$pending" ]; then
  count=$(echo "$pending" | wc -l | tr -d ' ')
  echo "NG: 人の判断待ち（仮決定）が ${count} 件 / 全 ${total} 件: $file"
  echo "$pending" | awk -F'|' '{
    id=$2; q=$3; d=$4
    gsub(/^ +| +$/, "", id); gsub(/^ +| +$/, "", q); gsub(/^ +| +$/, "", d)
    printf "    %s: %s\n        仮決定: %s\n", id, q, d
  }'
  exit 1
fi

echo "OK: 全 ${total} 件が確定 / 取り下げ済み: $file"
exit 0
