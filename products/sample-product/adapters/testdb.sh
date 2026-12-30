#!/bin/sh
# タスク専用の backend テスト DB を template のクローンで用意する（約 1 秒。template が古ければ作り直して約 25 秒）。
#
# 使い方: testdb.sh <DB 名> [<worktree>]（factory/bin/job が呼ぶ）
#   TESTDB_TEMPLATE: template の DB 名（既定 sample_template）。マイグレーションの違うプロダクト（sample-secondary）は別の名前にする
#   TESTDB_COMPOSE_DIR: DB のコンテナを動かしている docker compose のディレクトリ（既定 repos/backend）
#   TESTDB_PORT: db のホスト側のポート。渡すと、違うポートで起動しているときに DB を作らずに止まる（既定は確かめない）
#   DB 名は DB_NAME に渡す名前（実体は test_<DB 名>）。既にあれば何もしない
#   worktree: スキーマの元にするコード（タスク・統合の worktree）。省くと TESTDB_SRC_DEFAULT（既定 repos/backend のメインのチェックアウト）。
#             メインのチェックアウトは別のブランチにいることがあり、その版で template を作ると、新しい列の無い DB を複製してしまう
#        testdb.sh --drop <DB 名>（job cleanup が呼ぶ）。接続が残っていても消す。無ければ何もしない
# 終了コード: 0 = 用意できた / 1 = 失敗
set -eu

drop=
if [ "${1:-}" = "--drop" ]; then
  drop=1
  shift
fi
name=${1:?使い方: testdb.sh [--drop] <DB 名> [<worktree>]}
src=${2:-}
root=$(cd "$(dirname "$0")/../../.." && pwd)
# symlink のまま cd すると docker compose のプロジェクト名が「backend」になり、DB のコンテナを見つけられない
template=${TESTDB_TEMPLATE:-sample_template}
cd "$(cd "${TESTDB_COMPOSE_DIR:-$root/repos/backend}" && pwd -P)"

psql() {
  docker compose exec -T db psql -U postgres -Atc "$1"
}

port=${TESTDB_PORT:-}
# ps は db が起動していなくても終了コード 0 を返す
if [ -z "$(docker compose ps -q --status running db)" ]; then
  echo "testdb: docker compose の db が起動していない: $(pwd)。ここで docker compose up -d db を実行する${port:+。ポートがぶつかって起動できないときは、docker-compose.yml の db のポートが ${port} のブランチ（develop など）に切り替えてから実行する}" >&2
  exit 1
fi

if [ -n "$drop" ]; then
  psql "DROP DATABASE IF EXISTS test_$name WITH (FORCE);" >/dev/null
  echo "testdb: test_$name を消した"
  exit 0
fi

if [ -n "$port" ]; then
  actual=$(docker compose port db 5432)
  if [ "${actual##*:}" != "$port" ]; then
    echo "testdb: docker compose の db のポートが ${port} ではなく ${actual##*:} になっている: $(pwd)。docker-compose.yml の db のポートが ${port} のブランチ（develop など）に切り替えて、docker compose up -d db を実行する" >&2
    exit 1
  fi
fi

if [ "$(psql "SELECT 1 FROM pg_database WHERE datname='test_$name'")" = "1" ]; then
  echo "testdb: test_$name はもうある"
  exit 0
fi

src=${src:-$(cd "${TESTDB_SRC_DEFAULT:-$root/repos/backend}" && pwd -P)}
[ -d "$src" ] || { echo "testdb: worktree が無い: $src" >&2; exit 1; }
hash=$(git -C "$src" ls-files -s -- 'apps/*/migrations/*' | git hash-object --stdin)
current=$(psql "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname='test_$template'")
if [ "$current" != "migrations-hash:$hash" ]; then
  echo "testdb: template が古いので作り直す"
  psql "DROP DATABASE IF EXISTS test_$template;" >/dev/null
  (cd "$src" && DB_NAME="$template" uv run python -c "
import os
os.environ['DJANGO_SETTINGS_MODULE'] = 'sample_app.no_db_settings'
import django; django.setup()
from django.test.utils import setup_databases
setup_databases(verbosity=0, interactive=False, keepdb=True)")
  if [ "$(psql "SELECT 1 FROM pg_database WHERE datname='test_$template'")" != "1" ]; then
    echo "testdb: template（test_${template}）が docker compose の db に存在しない: $(pwd)。Django の接続先が別の DB サーバになっている可能性がある。${src}/.env の DB の接続先を確認する" >&2
    exit 1
  fi
  psql "COMMENT ON DATABASE test_$template IS 'migrations-hash:$hash';" >/dev/null
fi

psql "CREATE DATABASE test_$name TEMPLATE test_$template;" >/dev/null
echo "testdb: test_$name を作った"
