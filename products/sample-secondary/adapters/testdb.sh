#!/bin/sh
# sample-secondary-backend のタスク専用のテスト DB を用意する。手順は sample-product のアダプタと同じで、template だけ分ける
# （マイグレーションが SAMPLE と違うため）。
# DB サーバは SAMPLE の docker compose の db（localhost:5432）を共有している: sample-secondary-backend の docker compose は
# 同じポートの db を持つが、SAMPLE の db が 5432 を使っているので redis だけを起動して使っている（架空の例。利用先で確認する）。
#
# 使い方: testdb.sh [--drop] <DB 名> [<worktree>]（factory/bin/job が呼ぶ）
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
TESTDB_TEMPLATE=secondary_template TESTDB_COMPOSE_DIR="$root/repos/backend" TESTDB_SRC_DEFAULT="$root/repos/sample-secondary-backend" exec sh "$here/../../sample-product/adapters/testdb.sh" "$@"
