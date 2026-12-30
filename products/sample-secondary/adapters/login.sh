#!/bin/sh
# 管理画面のログイン URL をファイルに書く。手順と使い方は sample-product のアダプタと同じで、製品だけ分ける。
set -eu
here=$(cd "$(dirname "$0")" && pwd)
SAMPLE_E2E_PRODUCT=sample-secondary exec sh "$here/../../sample-product/adapters/login.sh" "$@"
