#!/bin/sh
# web-app のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
# FE の単体テストの絞り込みはまだ無い。今は lint と型だけ（node_modules はメインから借りるか npm ci）。
#
# 使い方: web-app.sh <起点> <未使用> [<テスト>...]
set -eu
sh "$(dirname "$0")/node-modules.sh" sample-product-web-app
cd sample-product-web-app
echo "\$ npm run lint"
npm run lint
echo "\$ npm run typecheck"
npm run typecheck
