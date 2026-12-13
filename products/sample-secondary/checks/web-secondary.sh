#!/bin/sh
# sample-secondary-web-secondary のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
# sample-secondary-customer/ に typecheck のスクリプトが無いので tsc を直接流す。SAMPLE の tsconfig.typecheck.json と同じく
# テストと stories を外す（develop の時点でテストのファイルに型エラーがあり、CI も型を見ていないため）。
# リポのファイルは書き換えない（一時ディレクトリの tsconfig から元の tsconfig を extends する）。単体テストの絞り込みはまだ無い。
#
# 使い方: web-secondary.sh <起点> <未使用> [<テスト>...]
set -eu
sh "$(dirname "$0")/../../sample-product/checks/node-modules.sh" sample-secondary-customer
cd sample-secondary-customer
echo "\$ npm run lint"
npm run lint
app=$(pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/tsconfig.json" <<JSON
{"extends": "$app/tsconfig.json", "compilerOptions": {"incremental": false, "noEmit": true},
 "exclude": ["$app/node_modules", "$app/tools", "$app/**/*.test.ts", "$app/**/*.test.tsx", "$app/**/*.spec.ts", "$app/**/*.spec.tsx", "$app/**/*.stories.ts", "$app/**/*.stories.tsx"]}
JSON
echo "\$ npx tsc -p <テストと stories を外した tsconfig>"
npx tsc -p "$tmp/tsconfig.json"
