#!/bin/sh
# sample-secondary-backend のタスク専用のテスト DB を用意する。手順は sample-product のアダプタと同じで、template だけ分ける
# （マイグレーションが SAMPLE と違うため）。
# DB サーバは sample-secondary-backend の docker compose の db（localhost:5442）。worktree の Django の接続先と同じサーバでないと、
# Django が作った template をここから見つけられない。
#
# 使い方: testdb.sh [--drop] <DB 名> [<worktree>]（factory/bin/job が呼ぶ）
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
TESTDB_TEMPLATE=tr_template TESTDB_PORT=5442 TESTDB_COMPOSE_DIR="$root/repos/sample-secondary-backend" TESTDB_SRC_DEFAULT="$root/repos/sample-secondary-backend" exec sh "$here/../../sample-product/adapters/testdb.sh" "$@"
