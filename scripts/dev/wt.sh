#!/usr/bin/env bash
# sample-product の worktree ごとに、BE / Console / web-app を競合なしで並行起動する。
# ブランチ名ごとに「スロット n」（1〜15）を割り当て、ポート・開発 DB・Redis をスロットから決める。
#
#   BE           http://localhost:$((18000+n))   DB_NAME=sample_dev_<ブランチ>  Redis db n
#   Console        http://localhost:$((14200+n))   接続先は localhost:80（master は :8000）のまま → 振り分けプロキシが BE 18000+n へ
#   web-app  http://localhost:$((14400+n))   NEXT_PUBLIC_BACKEND_API_URL=http://localhost:18000+n/
#
# sample-secondary の3リポも同じスロットで動かす。ポートの基準・DB・Redisだけ製品ごとに変える (DBとRedisはsample-secondaryのcompose)。
#   BE           http://localhost:$((18100+n))   DB_NAME=tr_dev_<ブランチ> (:5442)  Redis :6389 の db n
#   管理画面     http://localhost:$((14300+n))   接続先は localhost:8085 のまま → 振り分けプロキシ (:8085) が BE 18100+n へ
#   募集サイト   http://localhost:$((14500+n))   NEXT_PUBLIC_BACKEND_API_URL=http://localhost:18100+n/
#
# 使い方（<対象> は worktree のパスか、ブランチ名。ブランチ名なら repos/ の 6 リポから同名の worktree を全部拾う）:
#   scripts/dev/wt.sh up <対象>...       起動（BE は初回だけ共有の開発 DB を複製して migrate）
#   scripts/dev/wt.sh up --with <ブランチ> <FE の対象>  FE をそのブランチのスロット（＝その BE）で起動。FE に変更が無い work 用
#   scripts/dev/wt.sh up --mock <FE の対象>   プロトタイプ（factory-design の D2-P）用。モックの BE で FE だけ起動（proto/ ブランチ、apply.sh を当てた worktree）
#   scripts/dev/wt.sh down <対象>...     停止（DB とスロットは残す）
#   scripts/dev/wt.sh destroy <対象>...  停止して、開発 DB を削除し、スロットを空ける
#   scripts/dev/wt.sh status             スロット・ポート・起動状況の一覧
#   scripts/dev/wt.sh shell <対象> [-c <コード>]  そのスロットの開発 DB につないだ manage.py shell（標準入力か -c のコードを流す。E2E の準備用）
#   scripts/dev/wt.sh aws                backend の全 worktree の .env が AWS の SSO（AWS_PROFILE）になっているかと、ログイン状態の一覧
#   scripts/dev/wt.sh default <対象>     Origin で決まらないリクエスト（従来の :4200 / :4400 等）の振り分け先
#   scripts/dev/wt.sh router start|stop  振り分けプロキシ（:80 と :8000。:4200 / :4400 宛ての遷移もスロットの FE へリダイレクト）。up で自動起動する
#   scripts/dev/wt.sh router start|stop sample-secondary  sample-secondaryの振り分けプロキシ (:8085。:4210 / :4410 宛ての遷移もリダイレクト)
#
# リポのファイルは書き換えない（CORS は scripts/dev/py/sample_wt_settings.py、接続先は環境変数とプロキシで切り替える）。
# 状態は .dev/（コミットしない）: slots.tsv（スロット<TAB>ブランチ）・default・run/*.pid・logs/*.log
# 同じブランチ名が sample-product と sample-secondary の両方にあるときは、--product sample-product|sample-secondary で片方に絞る (絞らないと止まる)。
# 環境変数: SAMPLE_WT_SOURCE_DB（複製元の開発 DB。既定 postgres）/ SAMPLE_WT_SECONDARY_SOURCE_DB (sample-secondaryの分。既定はメインのチェックアウトの .env の DB_NAME、無ければ postgres) / SAMPLE_WT_ROUTER_PORT（既定 80）/ SAMPLE_WT_SECONDARY_ROUTER_PORT (sample-secondaryの分。既定 8085) / SAMPLE_WT_BANK_PORT（銀行マスタの代わり。既定 17900）
set -euo pipefail
set -m  # バックグラウンドのジョブを別プロセスグループにして、子プロセスごと止められるようにする

WS=$(cd "$(dirname "$0")/../.." && pwd)
STATE="$WS/.dev"
mkdir -p "$STATE/run" "$STATE/logs"
touch "$STATE/slots.tsv"
SOURCE_DB=${SAMPLE_WT_SOURCE_DB:-postgres}
SECONDARY_SOURCE_DB=${SAMPLE_WT_SECONDARY_SOURCE_DB:-}
PRODUCT_ONLY=""  # --product で絞った製品
MOCK=0
ROUTER_PORT=${SAMPLE_WT_ROUTER_PORT:-80}
ROUTER_EXTRA_PORT=8000  # master の Console は接続先が localhost:8000 (develop は :80)。router.mjs の extraPorts と同じ値
SECONDARY_ROUTER_PORT=${SAMPLE_WT_SECONDARY_ROUTER_PORT:-8085}  # sample-secondaryの管理画面は接続先が localhost:8085 で固定 (environment.ts の backendUrl)
BANK_PORT=${SAMPLE_WT_BANK_PORT:-17900}
MAX_SLOT=15  # Redis の db 番号（0〜15）に収める。0 は従来の共有分

die() { echo "wt: $*" >&2; exit 2; }
log() { echo "wt: $*" >&2; }

# ---- 対象の解決 00000000-0000-4000-8000-000000000001------------------------

repo_kind() {  # worktree → backend / web-console / web-app / tr-backend / tr-web-console / tr-web-secondary
  local url
  url=$(git -C "$1" remote get-url origin 2>/dev/null) || die "git の worktree ではありません: $1"
  case "$url" in
    *sample-product-backend*) echo backend ;;
    *sample-product-web-console*) echo web-console ;;
    *sample-product-web-app*) echo web-app ;;
    *sample-secondary-backend*) echo tr-backend ;;
    *sample-secondary-web-console*) echo tr-web-console ;;
    *sample-secondary-web-secondary*) echo tr-web-secondary ;;
    *) die "対象外のリポです（sample-product / sample-secondary の backend / web-console / web-secondary のみ）: $url" ;;
  esac
}

# ---- 製品ごとの違い (sample-product / sample-secondary) --------------------------------
# スロットは2つの製品で分け合う。同じスロットでもポートの基準が違うので重ならない

product_of() { case "$1" in tr-*) echo sample-secondary ;; *) echo sample-product ;; esac; }
kinds_of() { if [ "$1" = sample-secondary ]; then echo "tr-backend tr-web-console tr-web-secondary"; else echo "backend web-console web-app"; fi; }
source_db_of() {  # 製品 backend のメインのチェックアウト → 複製元の開発 DB
  [ "$1" = sample-secondary ] || { echo "$SOURCE_DB"; return; }
  # sample-secondary はアプリの接続先が postgres とは限らない (移送データを別の DB に入れる手順がある) ので、.env の DB_NAME に合わせる
  local db=$SECONDARY_SOURCE_DB
  [ -n "$db" ] || db=$(sed -n -E 's/^DB_NAME=["'\'']?([^"'\'' #]*).*/\1/p' "$2/.env" 2>/dev/null | tail -1)
  echo "${db:-postgres}"
}
# Origin で決まらないリクエストの振り分け先。スロットの番号が指す BE は製品ごとに違うので、ファイルも分ける (router.mjs も同じ名前を読む)
default_file() { if [ "$1" = sample-secondary ]; then echo "$STATE/default-sample-secondary"; else echo "$STATE/default"; fi; }
be_port() { if [ "$1" = sample-secondary ]; then echo $((18100 + $2)); else echo $((18000 + $2)); fi; }
client_port() { if [ "$1" = sample-secondary ]; then echo $((14300 + $2)); else echo $((14200 + $2)); fi; }
customer_port() { if [ "$1" = sample-secondary ]; then echo $((14500 + $2)); else echo $((14400 + $2)); fi; }

main_checkout() { git -C "$1" worktree list --porcelain | awk 'NR==1{print $2}'; }

resolve() {  # 引数（パスかブランチ名）→ worktree の絶対パス（複数行）
  local arg=$1 found=0 repo
  if [ -d "$arg" ]; then (cd "$arg" && git rev-parse --show-toplevel); return; fi
  for repo in backend web-console web-app sample-secondary-backend sample-secondary-web-console sample-secondary-web-secondary; do
    [ -e "$WS/repos/$repo" ] || continue
    case "$PRODUCT_ONLY:$repo" in sample-product:sample-secondary-*|sample-secondary:[!s]*) continue ;; esac
    git -C "$WS/repos/$repo" worktree list --porcelain | awk -v b="refs/heads/$arg" '
      /^worktree /{p=substr($0,10)} /^branch /{if (substr($0,8)==b) print p}'
  done | while read -r p; do found=1; echo "$p"; done
}

resolve_all() {
  local a out
  for a in "$@"; do
    out=$(resolve "$a")
    [ -n "$out" ] || die "worktree が見つかりません: ${a}（パスか、repos/ のリポにある worktree のブランチ名を指定）"
    # BUG のブランチは2つの製品に同じ名前で作られうる。片方の job の destroy がもう片方の開発 DB を消さないよう、黙って両方を拾わない
    if [ "$(echo "$out" | while read -r p; do product_of "$(repo_kind "$p")"; done | sort -u | wc -l)" -gt 1 ]; then
      die "ブランチ $a が sample-product と sample-secondary の両方にあります。--product sample-product|sample-secondary か worktree のパスで指定してください"
    fi
    echo "$out"
  done
}

# ---- スロット 00000000-0000-4000-8000-000000000001--------------------------

branch_of() { git -C "$1" branch --show-current; }

slot_of_branch() { awk -F'\t' -v b="$1" '$2==b{print $1}' "$STATE/slots.tsv"; }

alloc_slot() {  # ブランチ → スロット（無ければ空きを割り当てる）
  local b=$1 s n
  s=$(slot_of_branch "$b")
  if [ -n "$s" ]; then echo "$s"; return; fi
  for n in $(seq 1 $MAX_SLOT); do
    if ! awk -F'\t' -v n="$n" '$1==n{f=1} END{exit !f}' "$STATE/slots.tsv"; then
      printf '%s\t%s\n' "$n" "$b" >> "$STATE/slots.tsv"
      echo "$n"; return
    fi
  done
  die "空きスロットがありません（最大 ${MAX_SLOT}）。scripts/dev/wt.sh destroy で使わない worktree を片付けてください"
}

free_slot() { local tmp; tmp=$(mktemp); awk -F'\t' -v n="$1" '$1!=n' "$STATE/slots.tsv" > "$tmp"; mv "$tmp" "$STATE/slots.tsv"; }

db_name_of() {  # ブランチ [製品] → sample_dev_<英小文字・数字・_>（sample-secondary は tr_dev_。63 文字まで）
  local s prefix=sample_dev_; s=$(echo "$1" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/_/g; s/^_+|_+$//g')
  [ "${2:-sample-product}" = sample-secondary ] && prefix=tr_dev_
  echo "${prefix}${s}" | cut -c1-63
}

# ---- プロセス 00000000-0000-4000-8000-000000000001--------------------------

pidfile() { echo "$STATE/run/$1.pid"; }

is_running() { local f; f=$(pidfile "$1"); [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; }

port_owner() { { lsof -nP -iTCP:"$1" -sTCP:LISTEN -t 2>/dev/null || true; } | head -1; }

start_proc() {  # name dir logfile -- cmd...（env は呼び出し側で env VAR=... を前に付ける）
  local name=$1 dir=$2 logf=$3; shift 3
  ( cd "$dir" && exec nohup "$@" >"$logf" 2>&1 ) &
  echo $! > "$(pidfile "$name")"
}

stop_proc() {
  local name=$1 f pid; f=$(pidfile "$name")
  [ -f "$f" ] || return 0
  pid=$(cat "$f")
  if kill -0 "$pid" 2>/dev/null; then
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
    for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
    kill -KILL -- "-$pid" 2>/dev/null || true
    log "停止: $name"
  fi
  rm -f "$f"
}

wait_port() {  # port seconds name logfile
  local port=$1 secs=$2 name=$3 logf=$4
  for _ in $(seq 1 "$secs"); do
    [ -n "$(port_owner "$port")" ] && return 0
    is_running "$name" || { tail -20 "$logf" >&2; die "$name が起動に失敗しました（ログ: ${logf}）"; }
    sleep 1
  done
  die "$name が ${secs} 秒たってもポート $port を開きません（ログ: ${logf}）"
}

ensure_free_port() {  # port name
  local owner; owner=$(port_owner "$1")
  [ -z "$owner" ] && return 0
  is_running "$2" && [ "$(cat "$(pidfile "$2")")" = "$owner" ] && return 0
  die "ポート $1 は別のプロセスが使っています: $(ps -o pid=,command= -p "$owner" 2>/dev/null | cut -c1-120)"
}

ensure_node_modules() {  # app_dir（main checkout の同じ相対位置の node_modules を、lock が同じなら symlink で借りる）
  local app=$1 wt=$2 rel main
  [ -e "$app/node_modules" ] && return 0
  main=$(main_checkout "$wt"); rel=${app#"$wt"}
  if [ "$main" != "$wt" ] && [ -d "$main$rel/node_modules" ] && cmp -s "$main$rel/package-lock.json" "$app/package-lock.json"; then
    ln -s "$main$rel/node_modules" "$app/node_modules"
    log "node_modules をメインのチェックアウトから借りた（symlink）: $app/node_modules"
  else
    log "npm ci を実行します: $app"
    (cd "$app" && npm ci --no-audit --no-fund >/dev/null)
  fi
}

# ---- 開発 DB 00000000-0000-4000-8000-000000000001---------------------------

psql_main() {  # backend のメインのチェックアウトから docker compose で psql（worktree からだと compose のプロジェクト名がずれる）
  local main=$1; shift
  (cd "$main" && docker compose exec -T db psql -U postgres "$@")
}

ensure_dev_db() {  # wt db 製品
  local wt=$1 db=$2 src main; main=$(main_checkout "$wt"); src=$(source_db_of "$3" "$main")
  if [ "$(psql_main "$main" -Atc "SELECT 1 FROM pg_database WHERE datname='$db'")" != "1" ]; then
    log "開発 DB を複製します: $src → ${db}（1 分ほど）"
    (cd "$main" && docker compose exec -T db sh -c \
      'createdb -U postgres "$1" && pg_dump -U postgres "$2" | psql -q -U postgres -d "$1" >/dev/null' _ "$db" "$src") \
      || die "開発 DB の複製に失敗しました（$src → ${db}）"
  fi
}

# ---- 各リポの起動 00000000-0000-4000-8000-000000000001----------------------

be_env() {  # slot db [製品] → env の引数
  local n=$1 db=$2 db_port=5432 redis_port=6379
  # sample-secondary の compose は SAMPLE と同時に動かせるよう、ホスト側のポートをずらしている (db 5442 / redis 6389)
  if [ "${3:-sample-product}" = sample-secondary ]; then db_port=5442; redis_port=6389; fi
  # localhost だと ::1 が先に引かれ、Docker の IPv6 側の転送が切れたときに DB へつながらなくなるので IPv4 に固定する
  echo "DB_NAME=$db DB_HOST=127.0.0.1 DB_PORT=$db_port REDIS_LOCATION=redis://127.0.0.1:$redis_port/$n CELERY_BROKER_URL=redis://127.0.0.1:$redis_port/$n DJANGO_SETTINGS_MODULE=sample_wt_settings PYTHONPATH=$WS/scripts/dev/py SAMPLE_WT_BANK_MASTER_URL=http://127.0.0.1:$BANK_PORT/v1"
}

# ---- AWS の認証（SSO） 00000000-0000-4000-8000-000000000001-----------------
# ローカルの BE は .env の AWS_PROFILE（IAM Identity Center の Developer）で AWS に接続する。共有のアクセスキーは 2026-12-01 に無効化。
# 手順はリポの docs/setup-guide.md「AWS の認証（SSO）」。worktree の .env は git wt の作成時にメインからコピーされる（wt.copy）ので、
# 古い worktree には旧キーが残る。値は表示しない（キー名と AWS_PROFILE のプロファイル名だけを見る）

env_profile() { sed -n -E 's/^AWS_PROFILE=["'\'']?([^"'\'' #]*).*/\1/p' "$1/.env" 2>/dev/null | tail -1; }

aws_env_problem() {  # worktree → .env の問題（無ければ空）
  local wt=$1
  if [ ! -e "$wt/.env" ]; then echo ".env がありません"; return; fi
  if grep -Eq '^(export +)?AWS_(ACCESS_KEY_ID|SECRET_ACCESS_KEY|SESSION_TOKEN)=' "$wt/.env"; then echo "旧アクセスキーが残っています（AWS_PROFILE より優先される）"; return; fi
  if grep -Eq '^(export +)?AWS_DEFAULT_PROFILE=' "$wt/.env"; then echo "AWS_DEFAULT_PROFILE があります（AWS_PROFILE より優先される）"; return; fi
  [ -n "$(env_profile "$wt")" ] || echo "AWS_PROFILE がありません"
}

aws_shell_problem() {
  local v
  for v in AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_DEFAULT_PROFILE; do
    [ -z "${!v:-}" ] || echo "シェルに $v が設定されています（.env の AWS_PROFILE より優先される。~/.zshrc 等から消して unset）"
  done
}

aws_caller_arn() {  # worktree → backend と同じ探索順で得た ARN（失敗したら非 0）
  (cd "$1" && uv run --no-sync python -c "from dotenv import load_dotenv; load_dotenv('.env'); import boto3; print(boto3.client('sts', region_name='ap-northeast-1').get_caller_identity()['Arn'])" 2>/dev/null)
}

aws_check() {  # worktree → 問題があれば警告する（起動は止めない）
  local wt=$1 p arn profile
  p=$( { aws_shell_problem; aws_env_problem "$wt"; } )
  if [ -n "$p" ]; then
    log "⚠ AWS の認証が SSO になっていません（S3 等へのアクセスがエラーになります。共有キーは 2026-12-01 に無効化）"
    echo "$p" | sed "s|^|wt:   - |" >&2
    log "  $wt/.env から AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY の 2 行を消し、AWS_PROFILE=<SSO のプロファイル> を足してください（一覧: scripts/dev/wt.sh aws）"
    return
  fi
  profile=$(env_profile "$wt")
  if arn=$(aws_caller_arn "$wt") && [[ "$arn" == *AWSReservedSSO_Developer_* ]]; then return; fi
  log "⚠ AWS の SSO で接続できません（プロファイル ${profile}）。aws sso login --profile ${profile} でログインしてください${arn:+（ARN: ${arn}）}"
}

backend_worktrees() {  # repos/ の backend (sample-product と sample-secondary) の全 worktree のパス
  local repo
  for repo in backend sample-secondary-backend; do
    [ -e "$WS/repos/$repo" ] || continue
    git -C "$(main_checkout "$WS/repos/$repo")" worktree list --porcelain | awk '/^worktree /{print substr($0,10)}'
  done
}

cmd_aws() {  # backend の全 worktree の .env と SSO のログイン状態の一覧
  local wt p profile arn checked=""
  [ -e "$WS/repos/backend" ] || [ -e "$WS/repos/sample-secondary-backend" ] || die "repos/backend も repos/sample-secondary-backend もありません"
  p=$(aws_shell_problem); [ -z "$p" ] || { echo "シェル:"; echo "$p" | sed 's/^/  - /'; }
  echo ".env（worktree ごと。git wt はメインの .env をコピーするので、メインを先に直す）:"
  backend_worktrees | while read -r wt; do
    p=$(aws_env_problem "$wt")
    printf '  %-4s %s%s\n' "$([ -n "$p" ] && echo NG || echo OK)" "$wt" "${p:+ … $p}"
  done
  echo "SSO のログイン（OK の .env のプロファイルごと）:"
  while read -r wt; do
    [ -z "$(aws_env_problem "$wt")" ] || continue
    profile=$(env_profile "$wt")
    case " $checked " in *" $profile "*) continue ;; esac
    checked="$checked $profile"
    if arn=$(aws_caller_arn "$wt") && [[ "$arn" == *AWSReservedSSO_Developer_* ]]; then
      echo "  OK   $profile → $arn"
    else
      echo "  NG   $profile → aws sso login --profile ${profile}${arn:+（ARN: ${arn}）}"
    fi
  done < <(backend_worktrees)
}

# ---- 銀行マスタ基盤の代わり 00000000-0000-4000-8000-000000000001------------
# 銀行・支店の検索用モック。利用先が用意したTSVを読み込む。
# 元の会社のDB構造やデータは含めない。未指定時は空のデータセットで起動する。

bank_start() {  # backend のメインのチェックアウト 製品
  local main=$1 src banks="$STATE/bank_master.tsv" branches="$STATE/bank_branch_master.tsv"
  if is_running bank; then return; fi
  if [ -n "${FACTORY_BANKS_TSV:-}" ] && [ -n "${FACTORY_BRANCHES_TSV:-}" ]; then
    cp -- "$FACTORY_BANKS_TSV" "$banks"
    cp -- "$FACTORY_BRANCHES_TSV" "$branches"
  else
    : > "$banks"
    : > "$branches"
    log "銀行モックは空です。FACTORY_BANKS_TSV と FACTORY_BRANCHES_TSV でテストデータを指定できます"
  fi
  start_proc bank "$WS" "$STATE/logs/bank.log" python3 -I "$WS/scripts/dev/py/bank_master_server.py" --port "$BANK_PORT" --banks "$banks" --branches "$branches"
  wait_port "$BANK_PORT" 30 bank "$STATE/logs/bank.log"
  log "起動: 銀行マスタ :${BANK_PORT}（$(wc -l < "$banks" | tr -d ' ') 行・支店 $(wc -l < "$branches" | tr -d ' ') 店）"
}

up_backend() {  # wt slot branch kind
  local wt=$1 n=$2 b=$3 kind=$4 product db port name logf
  product=$(product_of "$kind")
  db=$(db_name_of "$b" "$product"); port=$(be_port "$product" "$n"); name="$n-$kind"; logf="$STATE/logs/$name.log"
  if is_running "$name"; then log "起動済み: BE $b → http://localhost:$port"; return; fi
  ensure_free_port "$port" "$name"
  [ -x "$wt/.venv/bin/python" ] || (cd "$wt" && uv sync >/dev/null)
  ensure_dev_db "$wt" "$db" "$product"
  bank_start "$(main_checkout "$wt")" "$product"
  aws_check "$wt"
  log "migrate: $db"
  # shellcheck disable=SC2046
  (cd "$wt" && env $(be_env "$n" "$db" "$product") uv run python manage.py migrate --noinput >"$STATE/logs/$name-migrate.log" 2>&1) \
    || { tail -20 "$STATE/logs/$name-migrate.log" >&2; die "migrate に失敗しました"; }
  # shellcheck disable=SC2046
  start_proc "$name" "$wt" "$logf" env $(be_env "$n" "$db" "$product") uv run python manage.py runserver "127.0.0.1:$port"
  wait_port "$port" 120 "$name" "$logf"
  log "起動: BE $b → http://localhost:${port}（DB $db / Redis db $n / ログ ${logf}）"
  [ -s "$(default_file "$product")" ] || echo "$n" > "$(default_file "$product")"
}

up_front_client() {  # wt slot branch kind (Management/ は2つの製品で同じ)
  local wt=$1 n=$2 b=$3 kind=$4 product port name logf app
  product=$(product_of "$kind")
  port=$(client_port "$product" "$n"); name="$n-$kind"; logf="$STATE/logs/$name.log"; app="$wt/Management"
  if is_running "$name"; then log "起動済み: Console $b → http://localhost:$port"; return; fi
  ensure_free_port "$port" "$name"
  ensure_node_modules "$app" "$wt"
  if [ "$MOCK" = 1 ]; then
    start_proc "$name" "$app" "$logf" npx ng serve -c mock --port "$port"
  else
    start_proc "$name" "$app" "$logf" npx ng serve --port "$port"
  fi
  wait_port "$port" 300 "$name" "$logf"
  log "起動: Console $b → http://localhost:${port}（BE はプロキシ経由で :$(be_port "$product" "$n") / ログ ${logf}）"
}

up_front_customer_pc() {  # wt slot branch kind
  local wt=$1 n=$2 b=$3 kind=$4 product port name logf app
  product=$(product_of "$kind")
  port=$(customer_port "$product" "$n"); name="$n-$kind"; logf="$STATE/logs/$name.log"
  if [ "$product" = sample-secondary ]; then app="$wt/sample-secondary-customer"; else app="$wt/sample-product-web-app"; fi
  if is_running "$name"; then log "起動済み: web-app $b → http://localhost:$port"; return; fi
  ensure_free_port "$port" "$name"
  ensure_node_modules "$app" "$wt"
  if [ "$MOCK" = 1 ]; then
    start_proc "$name" "$app" "$logf" env NEXT_PUBLIC_SAMPLE_MOCK=1 "NEXT_PUBLIC_SITE_HOSTING_URL=http://localhost:$port" npx next dev -p "$port"
  else
    start_proc "$name" "$app" "$logf" env "NEXT_PUBLIC_BACKEND_API_URL=http://localhost:$(be_port "$product" "$n")/" \
      "NEXT_PUBLIC_SITE_HOSTING_URL=http://localhost:$port" npx next dev -p "$port"
  fi
  wait_port "$port" 180 "$name" "$logf"
  log "起動: web-app $b → http://localhost:${port}（BE :$(be_port "$product" "$n") / ログ ${logf}）"
}

# ---- 振り分けプロキシ ------------------------------------------------------
# 製品ごとに1つ起こす (sample-product は :80 の router、sample-secondary は :8085 の router-tr)。片方のポートが塞がっていても、もう片方は動かせる

router_name() { if [ "$1" = sample-secondary ]; then echo router-tr; else echo router; fi; }
router_port() { if [ "$1" = sample-secondary ]; then echo "$SECONDARY_ROUTER_PORT"; else echo "$ROUTER_PORT"; fi; }

# router.mjs は :ROUTER_EXTRA_PORT でも同じ振り分けをする（master の Console の接続先）。ポートが使用中ならそこだけ待ち受けずに動き続ける
router_extra_state() {
  is_running router || { echo 停止; return; }
  local owner; owner=$(port_owner "$ROUTER_EXTRA_PORT")
  if [ -z "$owner" ]; then echo 停止
  elif [ "$owner" = "$(cat "$(pidfile router)")" ]; then echo 起動中
  else echo "停止（別のプロセスが使用中）"; fi
}

router_start() {  # [製品]
  local product=${1:-sample-product} name port
  name=$(router_name "$product"); port=$(router_port "$product")
  if is_running "$name"; then return; fi
  # root のプロセス（sudo の runserver-80 など）は lsof に出ないので、接続できるかで判定する
  if nc -z localhost "$port" 2>/dev/null; then
    log "⚠ ポート $port を別のプロセスが使っているので、振り分けプロキシ ($product) を起動できません（管理画面から BE につながりません）:"
    { ps -axo pid=,user=,command= | grep -E "runserver[^ ]* .*:${port}\b|runserver-${port}" | grep -v grep | cut -c1-160 >&2; } || true
    log "  そのプロセスを止めてから scripts/dev/wt.sh router start${1:+ $1} を実行してください（sudo で動かした runserver-80 や runserver-8085.sh なら、そのターミナルで Ctrl+C）"
    return
  fi
  start_proc "$name" "$WS" "$STATE/logs/$name.log" node "$WS/scripts/dev/router.mjs" --port "$port" --product "$product"
  wait_port "$port" 10 "$name" "$STATE/logs/$name.log"
  log "起動: 振り分けプロキシ ($product) :$port"
}

# ---- コマンド 00000000-0000-4000-8000-000000000001--------------------------

cmd_up() {
  # --with <ブランチ>: そのブランチのスロットで起動する（FE に変更が無い work で、develop 等の FE を work の BE につなぐ）
  local with="" args=()
  MOCK=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --mock) MOCK=1; shift ;;
      --with) with=${2:-}; [ -n "$with" ] || die "--with にブランチ名を指定してください"; shift 2 ;;
      *) args+=("$1"); shift ;;
    esac
  done
  [ ${#args[@]} -ge 1 ] || die "usage: wt.sh up [--with <ブランチ>] <worktree かブランチ>..."
  local wt kind b n routers="" p targets
  # 先に変数へ受ける。プロセス置換の中の die では呼び出し元が止まらない
  targets=$(resolve_all "${args[@]}")
  # 一覧は fd 3 から読む。ループの中の docker compose exec（psql）が標準入力を読み、残りの対象を吸ってしまうため
  while read -r wt <&3; do
    kind=$(repo_kind "$wt"); b=$(branch_of "$wt")
    [ -n "$b" ] || die "ブランチに乗っていない worktree です（detached HEAD）: $wt"
    # --mock のモックの土台 (prototype-kit) は sample-product の FE にしか無い
    [ "$MOCK" = 0 ] || [ "$(product_of "$kind")" = sample-product ] || die "--mock は sample-product の FE にだけ使えます: $wt"
    if [ -n "$with" ]; then
      n=$(slot_of_branch "$with")
      [ -n "$n" ] || die "--with $with のスロットがありません。先にそのブランチの BE を up してください"
      b="${with}（$(branch_of "$wt") の FE）"
    else
      n=$(alloc_slot "$b")
    fi
    case "$kind" in
      backend|tr-backend)
        [ -z "$with" ] && [ "$MOCK" = 0 ] || die "--with / --mock は FE にだけ使えます"
        up_backend "$wt" "$n" "$b" "$kind"; routers="$routers $(product_of "$kind")" ;;
      web-console|tr-web-console)
        up_front_client "$wt" "$n" "$b" "$kind"; [ "$MOCK" = 1 ] || routers="$routers $(product_of "$kind")" ;;
      web-app|tr-web-secondary) up_front_customer_pc "$wt" "$n" "$b" "$kind" ;;
    esac
    echo "$wt" > "$STATE/run/$n-$kind.src"
  done 3<<< "$targets"
  for p in sample-product sample-secondary; do
    case " $routers " in *" $p "*) router_start "$p" ;; esac
  done
  cmd_status
}

cmd_down() {
  [ $# -ge 1 ] || die "usage: wt.sh down <worktree かブランチ>..."
  local wt src n found targets
  # 先に変数へ受ける。プロセス置換の中の die では呼び出し元が止まらない
  targets=$(resolve_all "$@")
  # 一覧は fd 3 から読む。ループの中の docker compose exec（psql）が標準入力を読み、残りの対象を吸ってしまうため
  while read -r wt <&3; do
    found=0
    # --with で別スロットに起動した分も拾えるよう、起動元の worktree の記録から探す
    for src in "$STATE/run/"*.src; do
      [ -f "$src" ] && [ "$(cat "$src")" = "$wt" ] || continue
      stop_proc "$(basename "$src" .src)"; rm -f "$src"; found=1
    done
    # 記録が無ければ、ブランチのスロットから探す
    if [ "$found" = 0 ]; then
      n=$(slot_of_branch "$(branch_of "$wt")")
      [ -n "$n" ] && stop_proc "$n-$(repo_kind "$wt")"
    fi
  done 3<<< "$targets"
}

cmd_destroy() {
  [ $# -ge 1 ] || die "usage: wt.sh destroy <worktree かブランチ>..."
  local wt n b kind db p targets
  # 先に変数へ受ける。プロセス置換の中の die では呼び出し元が止まらない
  targets=$(resolve_all "$@")
  # 一覧は fd 3 から読む。ループの中の docker compose exec（psql）が標準入力を読み、残りの対象を吸ってしまうため
  while read -r wt <&3; do
    b=$(branch_of "$wt"); n=$(slot_of_branch "$b"); kind=$(repo_kind "$wt")
    if [ -n "$n" ]; then stop_proc "$n-$kind"; rm -f "$STATE/run/$n-$kind.src"; else log "スロット未割り当て: $b"; fi
    # 開発 DB の名前はブランチから決まる。スロットは2つの製品で分け合うので、もう片方の destroy で先に空いていても DB は消す
    if [ "$kind" = backend ] || [ "$kind" = tr-backend ]; then
      db=$(db_name_of "$b" "$(product_of "$kind")")
      psql_main "$(main_checkout "$wt")" -c "DROP DATABASE IF EXISTS $db;" >/dev/null && log "開発 DB を削除: $db"
    fi
    if [ -n "$n" ] && ! ls "$STATE/run/$n-"*.pid >/dev/null 2>&1; then
      free_slot "$n"
      for p in sample-product sample-secondary; do [ "$(cat "$(default_file "$p")" 2>/dev/null)" = "$n" ] && rm -f "$(default_file "$p")"; done
      log "スロット $n を空けた: $b"
    fi
  done 3<<< "$targets"
}

cmd_default() {
  [ $# -eq 1 ] || die "usage: wt.sh default <worktree かブランチ>"
  local wt n p; wt=$(resolve_all "$1" | head -1); n=$(slot_of_branch "$(branch_of "$wt")")
  [ -n "$n" ] || die "スロットが無いブランチです。先に up してください"
  p=$(product_of "$(repo_kind "$wt")")
  echo "$n" > "$(default_file "$p")"; log "Origin で決まらないリクエストの振り分け先 ($p): スロット $n"
}

cmd_shell() {
  [ $# -ge 1 ] || die "usage: wt.sh shell <backend の worktree かブランチ> [manage.py shell の引数（-c <コード> 等）]"
  local target=$1; shift
  local wt n b product
  # `[ ] && echo` だと、最後の worktree が backend でないときにループが 1 を返し、pipefail と set -e で黙って終わる
  wt=$(resolve_all "$target" | while read -r p; do case "$(repo_kind "$p")" in (backend|tr-backend) echo "$p" ;; esac; done | head -1)
  [ -n "$wt" ] || die "backend の worktree が見つかりません: $target"
  b=$(branch_of "$wt"); n=$(slot_of_branch "$b"); product=$(product_of "$(repo_kind "$wt")")
  [ -n "$n" ] || die "スロットが無いブランチです。先に up してください: $b"
  # shellcheck disable=SC2046
  cd "$wt" && exec env $(be_env "$n" "$(db_name_of "$b" "$product")" "$product") uv run python manage.py shell "$@"
}

state_of() { if is_running "$1"; then echo "起動中 :$2"; else echo "-"; fi; }

has_run() {  # slot 製品 → その製品のプロセスの記録 (pid か起動元) がスロットにあるか
  local k
  for k in $(kinds_of "$2"); do
    ls "$STATE/run/$1-$k".* >/dev/null 2>&1 && return 0
  done
  return 1
}

status_row() {  # slot branch 製品 default
  local n=$1 b=$2 p=$3 k
  k=($(kinds_of "$p"))
  printf '%-4s %-34s %-14s %-14s %-14s %s\n' "$n$([ "$n" = "$4" ] && echo '*')" "$b" \
    "$(state_of "$n-${k[0]}" "$(be_port "$p" "$n")")" "$(state_of "$n-${k[1]}" "$(client_port "$p" "$n")")" \
    "$(state_of "$n-${k[2]}" "$(customer_port "$p" "$n")")" "$(db_name_of "$b" "$p")"
}

cmd_status() {
  local d dt; d=$(cat "$(default_file sample-product)" 2>/dev/null || true); dt=$(cat "$(default_file sample-secondary)" 2>/dev/null || true)
  echo "振り分けプロキシ :$ROUTER_PORT $(is_running router && echo 起動中 || echo 停止)・:$ROUTER_EXTRA_PORT $(router_extra_state)　sample-secondary :$SECONDARY_ROUTER_PORT $(is_running router-tr && echo 起動中 || echo 停止)　銀行マスタ :$BANK_PORT $(is_running bank && echo 起動中 || echo 停止)"
  printf '%-4s %-34s %-14s %-14s %-14s %s\n' slot branch BE Console web-app 開発DB
  # 製品ごとに1行。sample-secondary の行は、そのスロットで sample-secondary を起動した記録 (run/ の pid か起動元) があるときだけ出す
  while IFS=$'\t' read -r n b; do
    [ -n "$n" ] || continue
    if has_run "$n" sample-product || ! has_run "$n" sample-secondary; then status_row "$n" "$b" sample-product "$d"; fi
    if has_run "$n" sample-secondary; then status_row "$n" "$b" sample-secondary "$dt"; fi
  done < "$STATE/slots.tsv"
  echo "（* = Origin で決まらないリクエストの振り分け先）"
}

# 別セッションの wt.sh と同時に動くと、スロット・PID の記録が食い違う（架空の例。利用先で確認する）ので、変更系のコマンドは 1 つずつ通す
lock() {
  local i
  for i in $(seq 1 600); do
    if mkdir "$STATE/lock" 2>/dev/null; then echo $$ > "$STATE/lock/pid"; trap 'rm -rf "$STATE/lock"' EXIT; return; fi
    # 持ち主のプロセスが居なくなっていれば、残ったロックを外す
    if [ -f "$STATE/lock/pid" ] && ! kill -0 "$(cat "$STATE/lock/pid")" 2>/dev/null; then rm -rf "$STATE/lock"; continue; fi
    [ "$i" = 1 ] && log "別の wt.sh の実行を待っています（$STATE/lock）"
    sleep 1
  done
  die "10 分待っても別の wt.sh の実行が終わりません（$STATE/lock）"
}

# --product はサブコマンドの前でも後ろでも受ける
rest=()
while [ $# -gt 0 ]; do
  case "$1" in
    --product) PRODUCT_ONLY=${2:-}; shift 2 || true
      case "$PRODUCT_ONLY" in sample-product|sample-secondary) ;; *) die "--product は sample-product か sample-secondary" ;; esac ;;
    *) rest+=("$1"); shift ;;
  esac
done
set -- ${rest[@]+"${rest[@]}"}

case "${1:-}" in
  up|down|destroy|default|router) lock ;;
esac

case "${1:-}" in
  up) shift; cmd_up "$@" ;;
  down) shift; cmd_down "$@" ;;
  destroy) shift; cmd_destroy "$@" ;;
  default) shift; cmd_default "$@" ;;
  status) cmd_status ;;
  shell) shift; cmd_shell "$@" ;;
  aws) cmd_aws ;;
  router)
    case "${3:-sample-product}" in sample-product|sample-secondary) ;; *) die "usage: wt.sh router start|stop [sample-secondary]" ;; esac
    case "${2:-}" in
      start) router_start "${3:-sample-product}" ;;
      stop) stop_proc "$(router_name "${3:-sample-product}")" ;;
      *) die "usage: wt.sh router start|stop [sample-secondary]" ;;
    esac ;;
  *) sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
