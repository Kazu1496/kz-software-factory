#!/bin/sh
# web-support（CRM の FE）の worktree を切ったあとの準備。bin/job が worktree を作業ディレクトリにして、用意するたびに呼ぶ。
# フック（core.hooksPath=.husky。相対なので worktree の .husky を読む）が、git の追跡外の .husky/_/husky.sh を読む。
# husky install（npm の prepare）を流していない worktree には無く、commit・merge のフックが止まるので、ここで置く。
# 元のクローンにあれば写し、無ければ node_modules の husky から写す（husky v8 の install と同じ中身。git の設定は変えない）。
#
# 環境変数: FACTORY_MAIN_CHECKOUT（元のクローン。bin/job が渡す）
# 終了コード: 0 = 用意できた（すでにあった） / 1 = 用意できない
set -eu
dest=.husky/_
[ -f "$dest/husky.sh" ] && exit 0
[ -d .husky ] || exit 0  # husky を使っていない版（フックが無いので準備は要らない）
main=${FACTORY_MAIN_CHECKOUT:-}
if [ -n "$main" ] && [ -f "$main/.husky/_/husky.sh" ]; then
  src="$main/.husky/_/husky.sh"
else
  sh "$(dirname "$0")/../checks/node-modules.sh" .
  src=node_modules/husky/husky.sh
  [ -f "$src" ] || { echo "husky.sh が無い（元のクローンにも node_modules/husky にも）" >&2; exit 1; }
fi
mkdir -p "$dest"
cp "$src" "$dest/husky.sh"
printf '*\n' > "$dest/.gitignore"
echo "$dest/husky.sh を用意した（$src から）"
