#!/bin/sh
# モックで起動したプロトタイプの画面を、ヘッドレスの Chrome で開いてスクリーンショットを撮る。
# あわせて、コンソールに出た「未定義の API」とエラーを一覧にする（モックを足す手がかり）。
#
# 使い方: scripts/prototype-kit/shot.sh <URL> <出力 PNG> [待ち時間ミリ秒（既定 15000）]
# 終了コード: 0 = 撮れた / 2 = 引数・環境エラー
set -u

if [ $# -lt 2 ]; then
  echo "usage: $0 <url> <out.png> [wait-ms]" >&2
  exit 2
fi
url=$1
out=$2
wait=${3:-15000}
chrome="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [ ! -x "$chrome" ]; then
  echo "Google Chrome が見つからない: $chrome" >&2
  exit 2
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

"$chrome" --headless=new --disable-gpu --no-first-run --user-data-dir="$work/profile" \
  --window-size=1440,900 --virtual-time-budget="$wait" --enable-logging=stderr --v=0 \
  --screenshot="$out" "$url" 2> "$work/chrome.log"

console=$(grep 'CONSOLE' "$work/chrome.log" | sed -E 's/.*CONSOLE[^"]*"//; s/", source:.*//')

echo "--- スクリーンショット: $out"
echo "--- 未定義の API（handlers/screens に足す候補）"
echo "$console" | grep '\[mock\] 未定義' | sed -E 's/\[mock\] 未定義の API: //; s/（.*//' | sort | uniq -c | sed 's/^/    /'
echo "--- エラー（NG0912 の ID 衝突警告は除く）"
echo "$console" | grep -iE 'error|exception|cannot read|undefined is not' | grep -v NG0912 | cut -c1-200 | sort | uniq -c | sed 's/^/    /'
exit 0
