#!/bin/sh
# 受け入れテストと、PR に載せるスクリーンショットの画面を起動・停止する（scripts/dev/wt.sh のラッパー）。factory/bin/job が呼ぶ。
# sample-secondary のアダプタもこれを呼ぶ（FACTORY_ENV_PRODUCT でポートと wt.sh の --product を切り替える）。
#
# 使い方:
#   env.sh up <ブランチ> <リポ>...   起動し、stdout に `slot=<n>` と `<リポ>=<URL>` を 1 行ずつ出す
#   env.sh down <ブランチ>            停止（開発 DB とスロットは残す）
#   env.sh destroy <ブランチ>         停止＋開発 DB の削除＋スロットの解放（job の done で呼ぶ）
# 終了コード: 0 = OK / 1 = 失敗（理由を stderr に出す）
set -eu

ws=$(cd "$(dirname "$0")/../../.." && pwd)
WT=${FACTORY_WT:-$ws/scripts/dev/wt.sh}
SLOTS=${FACTORY_WT_SLOTS:-$ws/.dev/slots.tsv}
product=${FACTORY_ENV_PRODUCT:-sample-product}
case $product in
  sample-product) be=18000 cl=14200 cs=14400 ;;
  sample-secondary) be=18100 cl=14300 cs=14500 ;;
  *) echo "env.sh: 知らないプロダクト: $product" >&2; exit 1 ;;
esac

cmd=$1
branch=$2
shift 2

case $cmd in
  up)
    "$WT" up "$branch" --product "$product" >&2
    n=$(awk -F '\t' -v b="$branch" '$2 == b { print $1 }' "$SLOTS" 2>/dev/null | head -1)
    if [ -z "$n" ]; then
      echo "wt.sh のスロットが見つからない: $branch" >&2
      exit 1
    fi
    echo "slot=$n"
    for repo in "$@"; do
      case $repo in
        backend) echo "backend=http://localhost:$((be + n))" ;;
        web-console) echo "web-console=http://localhost:$((cl + n))" ;;
        web-app | web-secondary) echo "$repo=http://localhost:$((cs + n))" ;;
        *) echo "知らないリポ: $repo" >&2; exit 1 ;;
      esac
    done
    ;;
  down | destroy)
    "$WT" "$cmd" "$branch" --product "$product"
    ;;
  *)
    echo "env.sh: up / down / destroy のどれか: $cmd" >&2
    exit 1
    ;;
esac
