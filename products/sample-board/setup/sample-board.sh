#!/bin/sh
# sample-board の worktree を切ったあとの準備。bin/job が worktree を作業ディレクトリにして、用意するたびに呼ぶ。
# node_modules を用意する（node_modules は .gitignore で追跡外）。
set -eu
sh "$(dirname "$0")/../checks/node-modules.sh"
