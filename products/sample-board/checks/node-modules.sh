#!/bin/sh
# npm workspaces の node_modules を、worktree の package-lock.json に合わせて用意する。
# メインのチェックアウトの node_modules は借りない（node_modules/@dsb/* の workspace のリンクが、借りた先の packages/ を指すため）。
# package-lock.json の内容のハッシュを node_modules/.factory-lock に残し、同じなら npm ci を飛ばす。
#
# 使い方: node-modules.sh（worktree が作業ディレクトリ）
# 終了コード: 0 = 用意できた（package-lock.json か packages/ が無ければ何もしない） / 1 = npm ci が失敗した
set -eu
[ -f package-lock.json ] && [ -d packages ] || exit 0
want=$(shasum -a 256 package-lock.json | cut -d' ' -f1)
[ "$(cat node_modules/.factory-lock 2>/dev/null)" = "$want" ] && exit 0
echo "\$ npm ci"
npm ci --no-audit --no-fund >/dev/null
printf '%s\n' "$want" > node_modules/.factory-lock
