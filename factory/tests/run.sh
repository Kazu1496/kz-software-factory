#!/bin/sh
# factory のテストを全部流す（ワークスペースのルートから。import の形が 2 通りあるので PYTHONPATH も通す）
# 使い方: factory/tests/run.sh [unittest のオプション]
set -eu
cd "$(dirname "$0")/../.."
# テストが頼る道具。無いと大半のテストが同じ理由で落ちるので、先に名前を出して止める。
# gh はテストが PATH の先頭に偽物を置くので要らない
missing=""
command -v python3 >/dev/null 2>&1 || missing="$missing python3"
command -v git >/dev/null 2>&1 || missing="$missing git"
git wt --version >/dev/null 2>&1 || missing="$missing git-wt（k1LoW/git-wt。CI は .github/actions/setup-git-wt）"
if [ -n "$missing" ]; then
  echo "factory/tests/run.sh: テストに要る道具が無い:$missing" >&2
  exit 2
fi
mods=$(ls factory/tests/test_*.py | sed 's#/#.#g; s#\.py$##' | tr '\n' ' ')
# shellcheck disable=SC2086
PYTHONPATH=factory/tests exec python3 -m unittest "$@" $mods
