#!/bin/sh
# 実装エージェントから返ってきた差分が「レビューに出せる状態」かを機械判定する（センサー）。
# E2E シナリオ（products/sample-product/design/e2e.md）で、目視の git status 確認の代わりに実行する。
#
# 使い方: scripts/harness/verify-handoff.sh <worktree> <起点ブランチ> <red|green|fe>
#   red   : 変更がテストファイルのみであること（Red ゲート）
#   green : BE 実装の受け渡し
#   fe    : FE 実装の受け渡し
#
# 終了コード: 0 = OK / 1 = 規約違反あり（内容を表示）/ 2 = 引数・環境エラー
set -u

if [ $# -ne 3 ]; then
  echo "usage: $0 <worktree> <base-branch> <red|green|fe>" >&2
  exit 2
fi
worktree=$1
base=$2
stage=$3

case "$stage" in red|green|fe) ;; *) echo "stage は red|green|fe のいずれか: $stage" >&2; exit 2 ;; esac
if ! git -C "$worktree" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "worktree ではありません: $worktree" >&2
  exit 2
fi
if ! git -C "$worktree" rev-parse --verify --quiet "$base" >/dev/null; then
  echo "起点ブランチが見つかりません: $base" >&2
  exit 2
fi

ng=0
fail() { echo "NG: $*"; ng=1; }

# 1. 起点からのコミットが残っていないこと
commits=$(git -C "$worktree" log --oneline "$base..HEAD")
if [ -n "$commits" ]; then
  fail "起点 $base からのコミットが残っている（git reset $base でほどく。--hard は使わない）"
  echo "$commits" | sed 's/^/    /'
fi

# 2. staged の変更が無いこと
if ! git -C "$worktree" diff --cached --quiet; then
  fail "staged の変更がある（git reset でステージングを外す）"
  git -C "$worktree" diff --cached --name-only | sed 's/^/    /'
fi

# 3. 変更ファイル（未ステージ + 未追跡）。コミットが残っている場合は起点との差分も含める
changed=$( {
  git -C "$worktree" diff --name-only "$base"
  git -C "$worktree" ls-files --others --exclude-standard
} | sort -u)

if [ -z "$changed" ]; then
  fail "変更が 1 つも無い"
fi

# 4. Red ゲート: テストファイル以外が変わっていないこと
is_test() {
  case "$1" in
    */tests/*|tests/*|*/test/*|*/__tests__/*) return 0 ;;
    */test_*.py|test_*.py|*_test.py) return 0 ;;
    *.spec.ts|*.spec.tsx|*.test.ts|*.test.tsx|*.spec.js|*.test.js) return 0 ;;
    */factories.py|*/factories/*) return 0 ;;  # テスト用 factory はテスト資産として許容
  esac
  return 1
}
if [ "$stage" = red ] && [ -n "$changed" ]; then
  non_test=$(echo "$changed" | while IFS= read -r f; do is_test "$f" || echo "$f"; done)
  if [ -n "$non_test" ]; then
    fail "Red なのにテスト以外のファイルが変わっている（Red ゲートが飛ばされた可能性。ユーザーに確認する）"
    echo "$non_test" | sed 's/^/    /'
  fi
fi

echo "--- 変更ファイル（${stage} / 起点 ${base}）"
echo "$changed" | sed 's/^/    /'
echo "--- git status --short"
git -C "$worktree" status --short | sed 's/^/    /'

if [ $ng -eq 0 ]; then
  echo "OK: レビューに出せる状態（未ステージ・コミットなし$([ "$stage" = red ] && echo '・テストのみ')）"
fi
exit $ng
