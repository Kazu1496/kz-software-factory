#!/bin/sh
# 受け入れテストのログイン URL をファイルに書く（scripts/e2e/login-link.sh のラッパー）。factory/bin/job が呼ぶ。
# URL の中身は stdout に出さない。
#
# 使い方: login.sh <BE のブランチ> <ログインするアカウント（E2E 専用の MEMBER の名前）> <画面の URL> <書き先>
set -eu

ws=$(cd "$(dirname "$0")/../../.." && pwd)
# 統合ブランチの開発 DB は共有の開発 DB の複製で、E2E 用の MEMBER が無い。E2E- で始まる名前なら作ってから発行する
export SAMPLE_E2E_CREATE_CL=1
exec bash "${FACTORY_LOGIN_LINK:-$ws/scripts/e2e/login-link.sh}" "$@"
