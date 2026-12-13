#!/bin/sh
# web-app のプロトタイプ用 worktree に、BE なしで起動するモックの土台を当てる。
# チームのリポには入れない前提（proto/ ブランチで使い捨て）。
#
# 使い方: scripts/prototype-kit/web-app/apply.sh <web-app の worktree>
# 起動:   cd <worktree>/sample-product-web-app && NEXT_PUBLIC_SAMPLE_MOCK=1 npx next dev -p 4410
#
# 終了コード: 0 = 当てた（すでに当たっていた場合も 0）/ 2 = 引数・環境エラー
set -eu

if [ $# -ne 1 ]; then
  echo "usage: $0 <web-app worktree>" >&2
  exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
app="$1/sample-product-web-app"
axios_file="$app/${FACTORY_AXIOS_FILE:-src/lib/http.ts}"
if [ ! -f "$axios_file" ]; then
  echo "web-app の worktree ではありません（axios のクライアントが見つからない）: $1" >&2
  exit 2
fi
branch=$(git -C "$1" branch --show-current)
case "$branch" in
  proto/*) ;;
  *) echo "proto/ ブランチ以外には当てない（モックの土台をチームのブランチに混ぜないため）: $branch" >&2; exit 2 ;;
esac

# 1. モックのファイル一式
cp -R "$here/files/src/mock" "$app/src/"

# 2. 指定したaxiosクライアントにモックを接続（NEXT_PUBLIC_SAMPLE_MOCK=1 のときだけ）
patch_client() {
  file=$1
  client=$2
  grep -q 'installMock' "$file" && return 0
  if ! grep -q "export const $client = Axios.create" "$file"; then
    echo "$file に $client が見つからない（ファイルが変わった可能性）" >&2
    exit 2
  fi
  printf '\nimport { installMock } from "@/mock/adapter";\ninstallMock(%s);\n' "$client" >> "$file"
}
patch_client "$axios_file" "${FACTORY_AXIOS_CLIENT:-httpClient}"

echo "OK: モックの土台を当てた: $app"
echo "起動: cd $app && NEXT_PUBLIC_SAMPLE_MOCK=1 npx next dev -p 4410  →  http://localhost:4410/ を開く"
