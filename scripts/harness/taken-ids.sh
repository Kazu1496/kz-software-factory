#!/usr/bin/env bash
# 番号を取るもの（監査ログの EVENT-xxx・メールの Mail-xx・マイグレーションの番号など）が、
# master・develop と、まだマージされていない PR のどこで使われているかを一覧にする（センサー）。
# develop だけを見て空き番号を決め、未マージの PR と重なった失敗を防ぐ。
#
# 使い方: scripts/harness/taken-ids.sh <リポのディレクトリ> <拡張正規表現>
#   例: scripts/harness/taken-ids.sh repos/backend 'EVENT-[0-9]+'
#       scripts/harness/taken-ids.sh repos/backend '\b0[0-9]{3}_[a-z_]+\.py' （マイグレーションのファイル名）
#   - origin/master と origin/develop は git grep で、オープン中の PR は gh pr diff の追加行（+ の行）で探す
#   - 見つかった番号を、出どころ（master / develop / PR #番号 ブランチ）つきで重複なく並べる。末尾に最大の番号を出す
#   - PR の差分の取得は 1 件ずつなので、オープン中の PR が多いと 1〜2 分かかる
#
# 終了コード: 0 = 一覧を出した / 2 = 引数・環境エラー
set -uo pipefail

[ $# -eq 2 ] || { sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
repo=$1 re=$2
git -C "$repo" rev-parse --git-dir >/dev/null 2>&1 || { echo "git のリポではありません: $repo" >&2; exit 2; }
command -v gh >/dev/null || { echo "gh がありません" >&2; exit 2; }

git -C "$repo" fetch -q origin master develop 2>/dev/null || echo "⚠ fetch に失敗（手元の origin/master・develop で探す）" >&2
slug=$(git -C "$repo" remote get-url origin | sed -E 's#^(https://github.com/|git@github.com:)##; s#\.git$##')

tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
for ref in master develop; do
  git -C "$repo" rev-parse -q --verify "origin/$ref" >/dev/null || continue
  git -C "$repo" grep -hoE "$re" "origin/$ref" -- . 2>/dev/null | sed "s/^origin\/$ref://" | sort -u | awk -v src="$ref" '{print $0 "\t" src}' >> "$tmp"
done

prs=$(gh pr list --repo "$slug" --state open --limit 1000 --json number,headRefName --jq '.[] | "\(.number) \(.headRefName)"')
n=$(printf '%s\n' "$prs" | grep -c . || true)
echo "オープン中の PR $n 件の差分を見ます（8 件ずつ並行）…" >&2
# gh は標準入力を読むので、PR の一覧は引数で渡す（標準入力で回すと gh が一覧を食べて 2 件目以降が消える）
export slug re
printf '%s\n' "$prs" | grep . | xargs -P 8 -L 1 sh -c '
  gh pr diff "$0" --repo "$slug" </dev/null 2>/dev/null | grep -E "^\+" | grep -oE "$re" | sort -u | awk -v src="PR #$0 $1" "{print \$0 \"\t\" src}"
' >> "$tmp"

if [ ! -s "$tmp" ]; then echo "見つからない: $re"; exit 0; fi
# 番号ごとに出どころをまとめる。数字の部分で並べる
sort -t$'\t' -k1,1V "$tmp" | awk -F'\t' '{a[$1]=a[$1] ? a[$1] ", " $2 : $2; if (!($1 in o)) {o[$1]=++k; key[k]=$1}} END {for (i=1;i<=k;i++) printf "%s\t%s\n", key[i], a[key[i]]}'
echo "最大: $(cut -f1 "$tmp" | sort -uV | tail -1)"
