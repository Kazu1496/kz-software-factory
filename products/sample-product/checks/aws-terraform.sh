#!/bin/sh
# aws-terraform のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
# 変えた .tf の terraform fmt を確かめる（ファイルは書き換えない）。
# terraform validate・tflint・plan は流さない: init にプロバイダ（plugin cache の設定が前提。AGENTS.md）と、
# plan に AWS の権限が要るため。PR の CI（<環境>-ci.yaml の validate・tflint・plan）で確かめ、plan の
# add / change / destroy の数を PR の動作確認に書く（playbooks/aws-terraform.md）。
#
# 使い方: aws-terraform.sh <起点> <テスト DB 名（使わない）> [<テストモジュール>...（使わない）]
# 環境変数（bin/gate が渡す）:
#   FACTORY_SKIP_LINT=1   何もしない（テストが無いリポなので、起点との比較で流すものが無い）
#   FACTORY_CHANGED_FILES 変えたファイル（改行区切り）。無ければ git diff <起点>...HEAD
# 終了コード: 0 = 通過 / 1 = 失敗
set -eu

base=$1

if [ "${FACTORY_SKIP_LINT:-}" = 1 ]; then
  echo "テスト: なし（terraform のリポ）"
  exit 0
fi

if [ -n "${FACTORY_CHANGED_FILES:-}" ]; then
  changed=$(printf '%s\n' "$FACTORY_CHANGED_FILES" | grep -E '\.(tf|tfvars)$' || true)
else
  changed=$(git diff --name-only --diff-filter=d "$base"...HEAD -- '*.tf' '*.tfvars')
fi

if [ -z "$changed" ]; then
  echo "terraform fmt: 変えた .tf なし"
  exit 0
fi

echo "\$ terraform fmt -check -diff <変えた .tf>"
# shellcheck disable=SC2086
terraform fmt -check -diff $changed
