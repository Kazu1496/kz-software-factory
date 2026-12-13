#!/bin/sh
# sample-board のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
# 依存パッケージは持たない（Node 18 以上の標準だけ）。src/ の .js と、.html の <script> の構文を確かめ、
# test/ のテストを node --test で流す（Apps Script の SpreadsheetApp・Session・LockService はテストでスタブにする）。
#
# 使い方: sample-board.sh <起点> <未使用> [<テスト>...]
#   テスト: 渡されたらそのファイルだけ、無ければ test/ 全部
# 終了コード: 0 = 通過 / 1 = 失敗
set -eu
shift 2

echo "\$ node --check src/**/*.js"
find src -name '*.js' -type f 2>/dev/null | while read -r f; do node --check "$f"; done

echo "\$ <script> の構文を確かめる（src/**/*.html）"
find src -name '*.html' -type f 2>/dev/null | while read -r f; do
  node -e '
    const fs = require("fs");
    const html = fs.readFileSync(process.argv[1], "utf8");
    const re = /<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/gi;
    let m, i = 0;
    while ((m = re.exec(html))) { i++; try { new Function(m[1]); } catch (e) { console.error(process.argv[1] + ": <script> " + i + ": " + e.message); process.exit(1); } }
  ' "$f"
done

if [ "$#" -gt 0 ]; then
  echo "\$ node --test $*"
  node --test "$@"
elif [ -d test ]; then
  echo "\$ node --test test/"
  node --test test/
fi
