#!/bin/sh
# FE のアプリのディレクトリに node_modules を用意する（チェックの前に呼ぶ）。
# wt.sh の ensure_node_modules と同じやり方: メインのチェックアウトの同じ位置の node_modules を、
# package-lock.json が同じなら symlink で借りる。違えば npm ci。
#
# 使い方: node-modules.sh <アプリのディレクトリ（worktree の中）>
set -eu
app=$(cd "$1" && pwd)
[ -e "$app/node_modules" ] && exit 0
wt=$(git -C "$app" rev-parse --show-toplevel)
main=$(git -C "$app" worktree list --porcelain | awk 'NR==1{print $2}')
rel=${app#"$wt"}
if [ "$main" != "$wt" ] && [ -d "$main$rel/node_modules" ] && cmp -s "$main$rel/package-lock.json" "$app/package-lock.json"; then
  ln -s "$main$rel/node_modules" "$app/node_modules"
  echo "node_modules をメインのチェックアウトから借りた（symlink）"
else
  echo "\$ npm ci（${app}）"
  (cd "$app" && npm ci --no-audit --no-fund >/dev/null)
fi
