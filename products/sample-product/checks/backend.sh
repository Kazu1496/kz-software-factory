#!/bin/sh
# backend のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
# lint（flake8）と型（basedpyright）は起点から変えたファイルだけ、テストは種別の範囲（FACTORY_TEST_SCOPE）で流す。
# ファイルを書き換えるオプション（--fix 等）は使わない。
#
# 使い方: backend.sh <起点> <テスト DB 名> [<テストモジュール>...]
#   テスト DB 名: DB_NAME に渡す名前（Django が test_ を前置する）。空ならテストを流さない
# 環境変数（bin/gate が渡す。無ければ related）:
#   FACTORY_TEST_SCOPE   related: 渡したモジュールだけ / affected: 渡したモジュールと、変えた .py がある Django app（apps/<app>）の
#                        テスト全部 / full: リポ全体
#   FACTORY_SKIP_LINT=1  lint と型を飛ばしてテストだけ（起点との比較で、別のコミットに切り替えて流すとき）
#   FACTORY_CHANGED_FILES 変えたファイル（改行区切り）。無ければ git diff <起点>...HEAD
#   FACTORY_KNOWN_FAILURES 既知の失敗として通すテスト（改行区切り。FAIL/ERROR の行の括弧の中の、ドット区切りの完全な名前）。
#                        人が `job known-failure` で job に記録したもの。落ちたテストがすべてこれに入るときだけ通す
# 終了コード: 0 = 通過 / 1 = 失敗
set -eu

base=$1
db=$2
shift 2
scope=${FACTORY_TEST_SCOPE:-related}

if [ -n "${FACTORY_CHANGED_FILES:-}" ]; then
  changed=$(printf '%s\n' "$FACTORY_CHANGED_FILES" | grep '\.py$' || true)
else
  changed=$(git diff --name-only --diff-filter=d "$base"...HEAD -- '*.py')
fi

if [ "${FACTORY_SKIP_LINT:-}" != 1 ]; then
  if [ -n "$changed" ]; then
    echo "\$ uv run flake8 <変更した .py>"
    # shellcheck disable=SC2086
    uv run flake8 $changed
  else
    echo "flake8: 変更した .py なし"
  fi

  # basedpyright は tests / migrations を対象外にしている（pyproject の設定）ので本番コードだけ渡す
  prod=$(echo "$changed" | grep -v -e '/tests/' -e '/migrations/' -e '/test_' || true)
  if [ -n "$prod" ]; then
    echo "\$ uv run basedpyright <変更した本番コード>"
    # shellcheck disable=SC2086
    uv run basedpyright $prod
  else
    echo "basedpyright: 変更した本番コードなし"
  fi
fi

if [ -z "$db" ]; then
  echo "テスト: テスト DB なし"
  exit 0
fi

case $scope in
  related)
    labels=$*
    ;;
  affected)
    # 変えた .py がある app（apps/<app>）のテスト全部。渡したモジュールのうち、その app の中のものは重ねない
    apps=$(echo "$changed" | sed -n 's#^\(apps/[^/]*\)/.*#\1#p' | sort -u | tr '/' '.' | tr '\n' ' ')
    labels=$apps
    for m in "$@"; do
      covered=
      for a in $apps; do
        case $m in "$a" | "$a".*) covered=1 ;; esac
      done
      [ -n "$covered" ] || labels="$labels $m"
    done
    ;;
  full)
    labels=
    ;;
  *)
    echo "FACTORY_TEST_SCOPE は related / affected / full のどれか: $scope" >&2
    exit 1
    ;;
esac

# テストを流す。落ちたテストがすべて FACTORY_KNOWN_FAILURES に入っていれば通す
run_tests() {
  out=$(mktemp)
  # パイプの終了コードは tee のものになるので、テストの終了コードはファイルで受け取る
  # （set -e で止まらないように && と || で受ける）
  { DB_NAME=$db uv run python manage.py test "$@" --settings='sample_app.no_db_settings' --keepdb --noinput 2>&1 \
      && echo 0 >"$out.rc" || echo $? >"$out.rc"; } | tee "$out"
  status=$(cat "$out.rc")
  failed=$(sed -n -E 's/^(FAIL|ERROR): ([^ ]+) \(([^)]+)\).*/\2 \3/p' "$out")
  rm -f "$out" "$out.rc"
  if [ "$status" = 0 ]; then
    return 0
  fi
  if [ -z "${FACTORY_KNOWN_FAILURES:-}" ] || [ -z "$failed" ]; then
    return 1
  fi
  unknown=$(printf '%s\n' "$failed" | while read -r name full; do
    printf '%s\n' "$FACTORY_KNOWN_FAILURES" | grep -q -x -F -e "$full" || echo "$name"
  done)
  if [ -n "$unknown" ]; then
    echo "既知でない失敗: $(echo "$unknown" | tr '\n' ' ')"
    return 1
  fi
  echo "既知の失敗のみ（FACTORY_KNOWN_FAILURES）: $(printf '%s\n' "$failed" | cut -d' ' -f1 | tr '\n' ' ')"
  return 0
}

if [ "$scope" = full ]; then
  echo "\$ DB_NAME=$db uv run python manage.py test（全体）"
  run_tests
elif [ -n "$(echo "$labels" | tr -d ' ')" ]; then
  echo "\$ DB_NAME=$db uv run python manage.py test ${labels}（範囲 ${scope}）"
  # shellcheck disable=SC2086
  run_tests $labels
else
  echo "テスト: 対象モジュールなし（範囲 ${scope}）"
fi
