#!/bin/sh
# sample-board のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
#
# - npm run check（整形・lint・型・使っていないコード・スペル・vitest）。
#   ミューテーションテストと DynamoDB の結合テスト（Docker が要る）は CI（.github/workflows/check.yml）に任せる
# - E2E（npm run check:e2e）: Playwright で手元のサーバーを流す
#
# 使い方: sample-board.sh <起点> <未使用> [<テスト>...]
#   テスト: 渡されたら、vitest run でそのファイルだけ（lint・型は流す）。無ければ全部
#   FACTORY_SKIP_LINT=1: テストだけ（vitest）
# 終了コード: 0 = 通過 / 1 = 失敗
set -eu
shift 2
here=$(dirname "$0")

sh "$here/node-modules.sh"
if [ "$#" -gt 0 ]; then
  if [ "${FACTORY_SKIP_LINT:-}" != 1 ]; then
    for s in check:format check:lint check:types check:unused check:spell; do
      echo "\$ npm run $s"
      npm run --silent "$s"
    done
  fi
  echo "\$ vitest run $*"
  TZ=UTC npx vitest run "$@"
elif [ "${FACTORY_SKIP_LINT:-}" = 1 ]; then
  echo "\$ npm run check:test"
  npm run --silent check:test
else
  echo "\$ npm run check"
  npm run --silent check
fi

if [ "${FACTORY_SKIP_LINT:-}" != 1 ]; then
  npx playwright install chromium >/dev/null
  echo "\$ npm run check:e2e"
  npm run --silent check:e2e
fi
