#!/bin/sh
# web-console（Console）のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
# lint と型はアプリ全体、単体テストは起点から変えた spec と、変えたファイルに対応する spec（同じ場所の <名前>.spec.ts）だけを流す
# （全体は PR の CI に任せる）。node_modules はメインから借りるか npm ci。
#
# 使い方: web-console.sh <起点> <未使用> [<テスト>...（使わない）]
# 終了コード: 0 = 通過 / 1 = 失敗
set -eu
base=$1
sh "$(dirname "$0")/node-modules.sh" Management
cd Management
echo "\$ npm run lint"
npm run lint
echo "\$ npm run typecheck"
npm run typecheck

# 対応する spec は、消したファイルの分も流す（残った spec が落ちるのを見つける）
changed=$(git -c core.quotepath=false diff --name-only --no-renames --relative "$base"...HEAD -- src)
specs=$(printf '%s\n' "$changed" | while IFS= read -r f; do
  case $f in
    (*.spec.ts) spec=$f ;;
    (*.ts | *.html | *.scss | *.css) spec=${f%.*}.spec.ts ;;
    (*) continue ;;
  esac
  [ ! -f "$spec" ] || echo "$spec"
done | sort -u)
if [ -z "$specs" ]; then
  echo "テスト: 対応する spec なし"
  exit 0
fi
set --
while IFS= read -r spec; do
  set -- "$@" "--include=$spec"
done <<EOF
$specs
EOF
echo "\$ npm run test（spec $# ファイル）"
printf '%s\n' "$specs"
npm run test -- "$@"
