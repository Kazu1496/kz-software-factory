#!/usr/bin/env bash
# sample-product の worktree ごとに、BE / Console / web-app を競合なしで並行起動する。
# ブランチ名ごとに「スロット n」（1〜15）を割り当て、ポート・開発 DB・Redis をスロットから決める。
#
#   BE           http://localhost:$((18000+n))   DB_NAME=sample_dev_<ブランチ>  Redis db n
#   Console        http://localhost:$((14200+n))   接続先は localhost:80 のまま → 振り分けプロキシが BE 18000+n へ
#   web-app  http://localhost:$((14400+n))   NEXT_PUBLIC_BACKEND_API_URL=http://localhost:18000+n/
#
# 使い方（<対象> は worktree のパスか、ブランチ名。ブランチ名なら repos/ の 3 リポから同名の worktree を全部拾う）:
#   scripts/dev/wt.sh up <対象>...       起動（BE は初回だけ共有の開発 DB を複製して migrate）
#   scripts/dev/wt.sh up --with <ブランチ> <FE の対象>  FE をそのブランチのスロット（＝その BE）で起動。FE に変更が無い work 用
#   scripts/dev/wt.sh up --mock <FE の対象>   プロトタイプ（factory-design の D2-P）用。モックの BE で FE だけ起動（proto/ ブランチ、apply.sh を当てた worktree）
#   scripts/dev/wt.sh down <対象>...     停止（DB とスロットは残す）
#   scripts/dev/wt.sh destroy <対象>...  停止して、開発 DB を削除し、スロットを空ける
#   scripts/dev/wt.sh status             スロット・ポート・起動状況の一覧
#   scripts/dev/wt.sh shell <対象> [-c <コード>]  そのスロットの開発 DB につないだ manage.py shell（標準入力か -c のコードを流す。E2E の準備用）
#   scripts/dev/wt.sh aws                backend の全 worktree の .env が AWS の SSO（AWS_PROFILE）になっているかと、ログイン状態の一覧
#   scripts/dev/wt.sh default <対象>     Origin で決まらないリクエスト（従来の :4200 / :4400 等）の振り分け先
#   scripts/dev/wt.sh router start|stop  振り分けプロキシ（:80。:4200 / :4400 宛ての遷移もスロットの FE へリダイレクト）。up で自動起動する
#
# リポのファイルは書き換えない（CORS は scripts/dev/py/sample_wt_settings.py、接続先は環境変数とプロキシで切り替える）。
# 状態は .dev/（コミットしない）: slots.tsv（スロット<TAB>ブランチ）・default・run/*.pid・logs/*.log
# 環境変数: SAMPLE_WT_SOURCE_DB（複製元の開発 DB。既定 postgres）/ SAMPLE_WT_ROUTER_PORT（既定 80）/ SAMPLE_WT_BANK_PORT（銀行マスタの代わり。既定 17900）
set -euo pipefail
set -m  # バックグラウンドのジョブを別プロセスグループにして、子プロセスごと止められるようにする

WS=$(cd "$(dirname "$0")/../.." && pwd)
STATE="$WS/.dev"
mkdir -p "$STATE/run" "$STATE/logs"
touch "$STATE/slots.tsv"
SOURCE_DB=${SAMPLE_WT_SOURCE_DB:-postgres}
MOCK=0
ROUTER_PORT=${SAMPLE_WT_ROUTER_PORT:-80}
BANK_PORT=${SAMPLE_WT_BANK_PORT:-17900}
MAX_SLOT=15  # Redis の db 番号（0〜15）に収める。0 は従来の共有分

die() { echo "wt: $*" >&2; exit 2; }
log() { echo "wt: $*" >&2; }

# ---- 対象の解決 00000000-0000-4000-8000-000000000001------------------------

repo_kind() {  # worktree → backend / web-console / web-app
  local url
  url=$(git -C "$1" remote get-url origin 2>/dev/null) || die "git の worktree ではありません: $1"
  case "$url" in
    *sample-product-backend*) echo backend ;;
    *sample-product-web-console*) echo web-console ;;
    *sample-product-web-app*) echo web-app ;;
    *) die "対象外のリポです（sample-product の backend / web-console / web-app のみ）: $url" ;;
  esac
}

main_checkout() { git -C "$1" worktree list --porcelain | awk 'NR==1{print $2}'; }

resolve() {  # 引数（パスかブランチ名）→ worktree の絶対パス（複数行）
  local arg=$1 found=0 repo
  if [ -d "$arg" ]; then (cd "$arg" && git rev-parse --show-toplevel); return; fi
  for repo in backend web-console web-app; do
    [ -e "$WS/repos/$repo" ] || continue
    git -C "$WS/repos/$repo" worktree list --porcelain | awk -v b="refs/heads/$arg" '
      /^worktree /{p=substr($0,10)} /^branch /{if (substr($0,8)==b) print p}'
  done | while read -r p; do found=1; echo "$p"; done
}

resolve_all() {
  local a out
  for a in "$@"; do
    out=$(resolve "$a")
    [ -n "$out" ] || die "worktree が見つかりません: ${a}（パスか、repos/ のリポにある worktree のブランチ名を指定）"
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

db_name_of() {  # ブランチ → sample_dev_<英小文字・数字・_>（63 文字まで）
  local s; s=$(echo "$1" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/_/g; s/^_+|_+$//g')
  echo "sample_dev_${s}" | cut -c1-63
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

ensure_dev_db() {  # wt db
  local wt=$1 db=$2 main; main=$(main_checkout "$wt")
  if [ "$(psql_main "$main" -Atc "SELECT 1 FROM pg_database WHERE datname='$db'")" != "1" ]; then
    log "開発 DB を複製します: $SOURCE_DB → ${db}（1 分ほど）"
    (cd "$main" && docker compose exec -T db sh -c \
      'createdb -U postgres "$1" && pg_dump -U postgres "$2" | psql -q -U postgres -d "$1" >/dev/null' _ "$db" "$SOURCE_DB") \
      || die "開発 DB の複製に失敗しました（$SOURCE_DB → ${db}）"
  fi
}

# ---- 各リポの起動 00000000-0000-4000-8000-000000000001----------------------

be_env() {  # slot db → env の引数
  local n=$1 db=$2
  # localhost だと ::1 が先に引かれ、Docker の IPv6 側の転送が切れたときに DB へつながらなくなるので IPv4 に固定する
  echo "DB_NAME=$db DB_HOST=127.0.0.1 DB_PORT=5432 REDIS_LOCATION=redis://127.0.0.1:6379/$n CELERY_BROKER_URL=redis://127.0.0.1:6379/$n DJANGO_SETTINGS_MODULE=sample_wt_settings PYTHONPATH=$WS/scripts/dev/py SAMPLE_WT_BANK_MASTER_URL=http://127.0.0.1:$BANK_PORT/v1"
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

cmd_aws() {  # backend の全 worktree の .env と SSO のログイン状態の一覧
  local main wt p profile arn checked=""
  [ -e "$WS/repos/backend" ] || die "repos/backend がありません"
  main=$(main_checkout "$WS/repos/backend")
  p=$(aws_shell_problem); [ -z "$p" ] || { echo "シェル:"; echo "$p" | sed 's/^/  - /'; }
  echo ".env（worktree ごと。git wt はメインの .env をコピーするので、メインを先に直す）:"
  git -C "$main" worktree list --porcelain | awk '/^worktree /{print substr($0,10)}' | while read -r wt; do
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
  done < <(git -C "$main" worktree list --porcelain | awk '/^worktree /{print substr($0,10)}')
}

# ---- 銀行マスタ基盤の代わり 00000000-0000-4000-8000-000000000001------------
# 銀行・支店の検索用モック。利用先が用意したTSVを読み込む。
# 元の会社のDB構造やデータは含めない。未指定時は空のデータセットで起動する。

bank_start() {  # backend のメインのチェックアウト
  local main=$1 banks="$STATE/bank_master.tsv" branches="$STATE/bank_branch_master.tsv"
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

up_backend() {
  local wt=$1 n=$2 b=$3 db port name logf
  db=$(db_name_of "$b"); port=$((18000 + n)); name="$n-backend"; logf="$STATE/logs/$name.log"
  if is_running "$name"; then log "起動済み: BE $b → http://localhost:$port"; return; fi
  ensure_free_port "$port" "$name"
  [ -x "$wt/.venv/bin/python" ] || (cd "$wt" && uv sync >/dev/null)
  ensure_dev_db "$wt" "$db"
  bank_start "$(main_checkout "$wt")"
  aws_check "$wt"
  log "migrate: $db"
  # shellcheck disable=SC2046
  (cd "$wt" && env $(be_env "$n" "$db") uv run python manage.py migrate --noinput >"$STATE/logs/$name-migrate.log" 2>&1) \
    || { tail -20 "$STATE/logs/$name-migrate.log" >&2; die "migrate に失敗しました"; }
  # shellcheck disable=SC2046
  start_proc "$name" "$wt" "$logf" env $(be_env "$n" "$db") uv run python manage.py runserver "0.0.0.0:$port"
  wait_port "$port" 120 "$name" "$logf"
  log "起動: BE $b → http://localhost:${port}（DB $db / Redis db $n / ログ ${logf}）"
  [ -s "$STATE/default" ] || echo "$n" > "$STATE/default"
}

up_front_client() {
  local wt=$1 n=$2 b=$3 port name logf app
  port=$((14200 + n)); name="$n-web-console"; logf="$STATE/logs/$name.log"; app="$wt/ConsoleApp"
  if is_running "$name"; then log "起動済み: Console $b → http://localhost:$port"; return; fi
  ensure_free_port "$port" "$name"
  ensure_node_modules "$app" "$wt"
  if [ "$MOCK" = 1 ]; then
    start_proc "$name" "$app" "$logf" npx ng serve -c mock --port "$port"
  else
    start_proc "$name" "$app" "$logf" npx ng serve --port "$port"
  fi
  wait_port "$port" 300 "$name" "$logf"
  log "起動: Console $b → http://localhost:${port}（BE はプロキシ経由で :$((18000 + n)) / ログ ${logf}）"
}

up_front_customer_pc() {
  local wt=$1 n=$2 b=$3 port name logf app
  port=$((14400 + n)); name="$n-web-app"; logf="$STATE/logs/$name.log"; app="$wt/sample-product-web-app"
  if is_running "$name"; then log "起動済み: web-app $b → http://localhost:$port"; return; fi
  ensure_free_port "$port" "$name"
  ensure_node_modules "$app" "$wt"
  if [ "$MOCK" = 1 ]; then
    start_proc "$name" "$app" "$logf" env NEXT_PUBLIC_SAMPLE_MOCK=1 "NEXT_PUBLIC_SITE_HOSTING_URL=http://localhost:$port" npx next dev -p "$port"
  else
    start_proc "$name" "$app" "$logf" env "NEXT_PUBLIC_BACKEND_API_URL=http://localhost:$((18000 + n))/" \
      "NEXT_PUBLIC_SITE_HOSTING_URL=http://localhost:$port" npx next dev -p "$port"
  fi
  wait_port "$port" 180 "$name" "$logf"
  log "起動: web-app $b → http://localhost:${port}（BE :$((18000 + n)) / ログ ${logf}）"
}

# ---- 振り分けプロキシ 00000000-0000-4000-8000-000000000001------------------

router_start() {
  if is_running router; then return; fi
  # root のプロセス（sudo の runserver-80 など）は lsof に出ないので、接続できるかで判定する
  if nc -z localhost "$ROUTER_PORT" 2>/dev/null; then
    log "⚠ ポート $ROUTER_PORT を別のプロセスが使っているので、振り分けプロキシを起動できません（Console から BE につながりません）:"
    { ps -axo pid=,user=,command= | grep -E "runserver[^ ]* .*:${ROUTER_PORT}\b|runserver-80" | grep -v grep | cut -c1-160 >&2; } || true
    log "  そのプロセスを止めてから scripts/dev/wt.sh router start を実行してください（sudo で動かした runserver-80 なら、そのターミナルで Ctrl+C）"
    return
  fi
  start_proc router "$WS" "$STATE/logs/router.log" node "$WS/scripts/dev/router.mjs" --port "$ROUTER_PORT"
  wait_port "$ROUTER_PORT" 10 router "$STATE/logs/router.log"
  log "起動: 振り分けプロキシ :$ROUTER_PORT"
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
  local wt kind b n need_router=0
  # 一覧は fd 3 から読む。ループの中の docker compose exec（psql）が標準入力を読み、残りの対象を吸ってしまうため
  while read -r wt <&3; do
    kind=$(repo_kind "$wt"); b=$(branch_of "$wt")
    [ -n "$b" ] || die "ブランチに乗っていない worktree です（detached HEAD）: $wt"
    if [ -n "$with" ]; then
      n=$(slot_of_branch "$with")
      [ -n "$n" ] || die "--with $with のスロットがありません。先にそのブランチの BE を up してください"
      b="${with}（$(branch_of "$wt") の FE）"
    else
      n=$(alloc_slot "$b")
    fi
    case "$kind" in
      backend)
        [ -z "$with" ] && [ "$MOCK" = 0 ] || die "--with / --mock は FE にだけ使えます"
        up_backend "$wt" "$n" "$b"; need_router=1 ;;
      web-console) up_front_client "$wt" "$n" "$b"; [ "$MOCK" = 1 ] || need_router=1 ;;
      web-app) up_front_customer_pc "$wt" "$n" "$b" ;;
    esac
    echo "$wt" > "$STATE/run/$n-$kind.src"
  done 3< <(resolve_all "${args[@]}")
  [ "$need_router" = 1 ] && router_start
  cmd_status
}

cmd_down() {
  [ $# -ge 1 ] || die "usage: wt.sh down <worktree かブランチ>..."
  local wt src n found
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
  done 3< <(resolve_all "$@")
}

cmd_destroy() {
  [ $# -ge 1 ] || die "usage: wt.sh destroy <worktree かブランチ>..."
  local wt n b kind db
  # 一覧は fd 3 から読む。ループの中の docker compose exec（psql）が標準入力を読み、残りの対象を吸ってしまうため
  while read -r wt <&3; do
    b=$(branch_of "$wt"); n=$(slot_of_branch "$b"); kind=$(repo_kind "$wt")
    [ -n "$n" ] || { log "スロット未割り当て: $b"; continue; }
    stop_proc "$n-$kind"; rm -f "$STATE/run/$n-$kind.src"
    if [ "$kind" = backend ]; then
      db=$(db_name_of "$b")
      psql_main "$(main_checkout "$wt")" -c "DROP DATABASE IF EXISTS $db;" >/dev/null && log "開発 DB を削除: $db"
    fi
    if ! ls "$STATE/run/$n-"*.pid >/dev/null 2>&1; then
      free_slot "$n"; [ "$(cat "$STATE/default" 2>/dev/null)" = "$n" ] && rm -f "$STATE/default"
      log "スロット $n を空けた: $b"
    fi
  done 3< <(resolve_all "$@")
}

cmd_default() {
  [ $# -eq 1 ] || die "usage: wt.sh default <worktree かブランチ>"
  local wt n; wt=$(resolve_all "$1" | head -1); n=$(slot_of_branch "$(branch_of "$wt")")
  [ -n "$n" ] || die "スロットが無いブランチです。先に up してください"
  echo "$n" > "$STATE/default"; log "Origin で決まらないリクエストの振り分け先: スロット $n"
}

cmd_shell() {
  [ $# -ge 1 ] || die "usage: wt.sh shell <backend の worktree かブランチ> [manage.py shell の引数（-c <コード> 等）]"
  local target=$1; shift
  local wt n b
  # `[ ] && echo` だと、最後の worktree が backend でないときにループが 1 を返し、pipefail と set -e で黙って終わる
  wt=$(resolve_all "$target" | while read -r p; do if [ "$(repo_kind "$p")" = backend ]; then echo "$p"; fi; done | head -1)
  [ -n "$wt" ] || die "backend の worktree が見つかりません: $1"
  b=$(branch_of "$wt"); n=$(slot_of_branch "$b")
  [ -n "$n" ] || die "スロットが無いブランチです。先に up してください: $b"
  # shellcheck disable=SC2046
  cd "$wt" && exec env $(be_env "$n" "$(db_name_of "$b")") uv run python manage.py shell "$@"
}

state_of() { if is_running "$1"; then echo "起動中 :$2"; else echo "-"; fi; }

cmd_status() {
  local d; d=$(cat "$STATE/default" 2>/dev/null || true)
  echo "振り分けプロキシ :$ROUTER_PORT $(is_running router && echo 起動中 || echo 停止)　銀行マスタ :$BANK_PORT $(is_running bank && echo 起動中 || echo 停止)"
  printf '%-4s %-34s %-14s %-14s %-14s %s\n' slot branch BE Console web-app 開発DB
  while IFS=$'\t' read -r n b; do
    [ -n "$n" ] || continue
    printf '%-4s %-34s %-14s %-14s %-14s %s\n' "$n$([ "$n" = "$d" ] && echo '*')" "$b" \
      "$(state_of "$n-backend" $((18000 + n)))" "$(state_of "$n-web-console" $((14200 + n)))" \
      "$(state_of "$n-web-app" $((14400 + n)))" "$(db_name_of "$b")"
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
    case "${2:-}" in
      start) router_start ;;
      stop) stop_proc router ;;
      *) die "usage: wt.sh router start|stop" ;;
    esac ;;
  *) sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
