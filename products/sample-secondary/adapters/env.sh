#!/bin/sh
# PR に載せるスクリーンショットの画面を起動・停止する。手順と使い方は sample-product のアダプタと同じで、ポートと製品だけ分ける。
set -eu
here=$(cd "$(dirname "$0")" && pwd)
FACTORY_ENV_PRODUCT=sample-secondary exec sh "$here/../../sample-product/adapters/env.sh" "$@"
