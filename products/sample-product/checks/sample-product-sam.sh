#!/bin/sh
# sample-product-sam のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
# 変えたアプリ（src/<アプリ>/）ごとに、CI（.github/workflows/sam-ci-<アプリ>.yaml）と同じものを流す:
#   flake8（変えた .py だけ）・cfn-lint（template.yaml を変えたとき。CI の sam validate --lint の代わり）・pytest（tests/unit）
# ファイルを書き換えるオプションは使わない。
#
# 使い方: sample-product-sam.sh <起点> <テスト DB 名（使わない）> [<テストモジュール>...（使わない）]
# 環境変数（bin/gate が渡す）:
#   FACTORY_SKIP_LINT=1   lint を飛ばしてテストだけ
#   FACTORY_CHANGED_FILES 変えたファイル（改行区切り）。無ければ git diff <起点>...HEAD
#   FACTORY_TEST_SCOPE    使わない（変えたアプリのテストを全部流す）
# 終了コード: 0 = 通過 / 1 = 失敗
set -eu

base=$1

if [ -n "${FACTORY_CHANGED_FILES:-}" ]; then
  changed=$FACTORY_CHANGED_FILES
else
  changed=$(git diff --name-only --diff-filter=d "$base"...HEAD)
fi

apps=$(printf '%s\n' "$changed" | sed -n 's#^src/\([^/]*\)/.*#\1#p' | sort -u)
if [ -z "$apps" ]; then
  echo "変えたアプリ（src/<アプリ>/）なし"
  exit 0
fi

status=0
for app in $apps; do
  dir=src/$app
  [ -d "$dir" ] || continue
  echo "== $dir"

  if [ "${FACTORY_SKIP_LINT:-}" != 1 ]; then
    py=$(printf '%s\n' "$changed" | grep "^$dir/.*\.py$" || true)
    if [ -n "$py" ]; then
      # CI の flake8 の action と同じ Python 3.10 で流す（新しい Python の flake8 5.0.4 は f-string の中の : を E231 と誤検知する）
      echo "\$ flake8 <変えた .py>（Python 3.10）"
      # shellcheck disable=SC2086
      uv run --no-project --quiet --python 3.10 --with flake8==5.0.4 flake8 $py || status=1
    fi
    if printf '%s\n' "$changed" | grep -q -x "$dir/template.yaml"; then
      echo "\$ cfn-lint $dir/template.yaml"
      uv run --no-project --quiet --with cfn-lint cfn-lint "$dir/template.yaml" || status=1
    fi
  fi

  if [ -d "$dir/tests/unit" ]; then
    # CI と同じ Python（ワークフローの python_version。無ければ pytest の action の既定 3.8）と依存（tests/requirements.txt）
    version=$(sed -n 's/^ *python_version: *"\{0,1\}\([0-9.]*\)"\{0,1\}.*/\1/p' ".github/workflows/sam-ci-$app.yaml" 2>/dev/null | head -1)
    version=${version:-3.8}
    echo "\$ (cd $dir/app && python$version -m pytest ../tests/unit)"
    # 手元の AWS の認証情報・プロファイルを読ませない（CI には無い。読むと、テストが本物の AWS に当たるか、
    # 不完全な設定で落ちる）。リージョンは CI の pytest の action の既定と同じ
    (cd "$dir/app" && env -u AWS_PROFILE -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY -u AWS_SESSION_TOKEN \
      AWS_SHARED_CREDENTIALS_FILE=/dev/null AWS_CONFIG_FILE=/dev/null AWS_DEFAULT_REGION=ap-northeast-1 \
      uv run --no-project --quiet --python "$version" --with-requirements ../tests/requirements.txt \
      python -m pytest ../tests/unit -q) || status=1
  else
    echo "pytest: $dir/tests/unit なし"
  fi
done

exit $status
