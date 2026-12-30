#!/bin/sh
# 実装エージェントの「報告前ゲート」（lint / 型チェック）をメインが再実行して確かめる（センサー）。
# factory の gate はパックの checks/<リポ>.sh を使う。このスクリプトは、プロトタイプ（sample-fe-*）などを手で確かめるとき用。
# 実装エージェントの自己申告を鵜呑みにしないため、受け渡し時にメインが叩く。
# テストは対象の絞り込みや work 専用 DB が要るので、このスクリプトでは走らせない（エージェントの報告で確認する）。
#
# 使い方: scripts/harness/gate.sh <backend|web-console|web-app|sample-secondary-backend|sample-secondary-web-console|sample-secondary-web-secondary> <worktree> <起点ブランチ>
# 終了コード: 0 = OK / 1 = ゲート不通過 / 2 = 引数・環境エラー
set -u

if [ $# -ne 3 ]; then
  echo "usage: $0 <backend|web-console|web-app|sample-secondary-backend|sample-secondary-web-console|sample-secondary-web-secondary> <worktree> <base-branch>" >&2
  exit 2
fi
repo=$1
worktree=$2
base=$3

if ! git -C "$worktree" rev-parse --verify --quiet "$base" >/dev/null; then
  echo "起点ブランチが見つかりません: $base" >&2
  exit 2
fi

# 起点から変わったファイル（未追跡を含む。削除されたファイルは検査できないので除く）
changed=$( {
  git -C "$worktree" diff --name-only --diff-filter=d "$base"
  git -C "$worktree" ls-files --others --exclude-standard
} | sort -u)

run() {
  echo "\$ $*"
  "$@"
}

case "$repo" in
  backend|sample-secondary-backend)
    if grep -q -E "^[[:space:]]*[\"']ruff[=<>~!\"']" "$worktree/pyproject.toml"; then
      cd "$worktree" || exit 2
      run uv run python -m lint.ty_diff "$(git merge-base "$base" HEAD)" || exit 1
      exit 0
    fi
    # basedpyright は tests / migrations を除外している（pyproject の設定）ので本番コードだけ渡す
    files=$(echo "$changed" | grep '\.py$' | grep -v -e '/tests/' -e '/migrations/' -e '/test_' || true)
    if [ -z "$files" ]; then
      echo "型チェック対象の本番コードなし（スキップ）"
      exit 0
    fi
    cd "$worktree" || exit 2
    # shellcheck disable=SC2086
    run uv run basedpyright $files || exit 1
    ;;
  web-console)
    cd "$worktree/ConsoleApp" || exit 2
    run npm run lint || exit 1
    run npm run typecheck || exit 1
    ;;
  web-app)
    cd "$worktree/sample-product-web-app" || exit 2
    run npm run lint || exit 1
    run npm run typecheck || exit 1
    ;;
  sample-secondary-web-console)
    cd "$worktree/ConsoleApp" || exit 2
    run npm run lint || exit 1
    run npm run typecheck || exit 1
    ;;
  sample-secondary-web-secondary)
    # typecheck スクリプトが無い（SAMPLE の web-app にはある）。型は next build で検査されるので lint のみ
    cd "$worktree/sample-secondary-customer" || exit 2
    run npm run lint || exit 1
    echo "注意: sample-secondary-web-secondary は typecheck スクリプトが無いため型チェックは未実施"
    ;;
  *)
    echo "未対応のリポ: $repo" >&2
    exit 2
    ;;
esac
echo "OK: ゲート通過（${repo}）"
