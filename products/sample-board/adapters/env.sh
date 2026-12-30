#!/bin/sh
# PR に載せるスクリーンショットの画面を起動・停止する（中身は env.py）。factory/bin/job が呼ぶ。
#
# 使い方:
#   env.sh up <ブランチ> <リポ>...   起動し、stdout に `slot=<ブランチ>` と `<リポ>=<URL>` を 1 行ずつ出す
#   env.sh down|destroy <ブランチ>   停止（データはメモリだけなので、どちらも同じ）
# 終了コード: 0 = OK / 1 = 失敗（理由を stderr に出す）
set -eu
exec python3 "$(cd "$(dirname "$0")" && pwd)/env.py" "$@"
