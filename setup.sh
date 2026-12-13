#!/bin/sh
# このワークスペースの初回セットアップ。ワークスペースのルートで実行する。再実行しても安全（冪等）。
#   1. 必要なツールを確かめる（git-wt・mo・gitleaks は brew で入れる）
#   2. gitleaks の git hooks を有効にする
#   3. 操作マニュアル・受け入れテストが使う Playwright を入れる（scripts/manual）
#   4. repos/ の各リポに git-wt の設定を入れる
#   5. 環境設定ファイル（~/.claude/factory-environment.config.md）を書く
# 終了コード: 0 = factory を動かせる / 1 = 足りないものがある（最後に一覧を出す）
set -eu

AGENT=claude
while [ "$#" -gt 0 ]; do
  case "$1" in
    --agent)
      [ "$#" -ge 2 ] || { echo "--agent には claude / codex / both を指定してください" >&2; exit 2; }
      AGENT=$2; shift 2 ;;
    -h|--help)
      echo "使い方: ./setup.sh [--agent claude|codex|both]（既定: claude）"; exit 0 ;;
    *) echo "不明な引数: $1" >&2; exit 2 ;;
  esac
done
case "$AGENT" in
  claude|codex|both) ;;
  *) echo "--agent は claude / codex / both のいずれかです" >&2; exit 2 ;;
esac

WORKSPACE=$(pwd)
CONFIG="$HOME/.claude/factory-environment.config.md"
MIN_PYTHON=3.9

if [ ! -f "$WORKSPACE/CLAUDE.md" ] || [ ! -x "$WORKSPACE/factory/bin/job" ]; then
  echo "エラー: ワークスペースのルートで実行してください（CLAUDE.md と factory/bin/job が見つかりません）" >&2
  exit 1
fi

MISSING=""   # factory を動かすのに要るもの
WARNINGS=""  # sample-product の画面・テストを動かすときに要るもの
need() { MISSING="$MISSING
  - $1"; }
warn() { WARNINGS="$WARNINGS
  - $1"; }
have() { command -v "$1" >/dev/null 2>&1; }

# ── 1. ツール ──────────────────────────────────────────────
echo "== ツール"
install_if_missing() {  # $1: コマンド名 / $2: brew の formula / $3: 入らなかったときの扱い（need か warn）
  have "$1" && return 0
  if have brew; then
    echo "$1 をインストールします: brew install $2"
    brew install "$2" || true
  fi
  have "$1" || "$3" "$1（brew install $2）"
}
install_if_missing git-wt k1low/tap/git-wt need
install_if_missing gitleaks gitleaks need
install_if_missing mo k1low/tap/mo warn  # 無ければ plan はチャットに出す

have git || need "git"
if [ "$AGENT" = claude ] || [ "$AGENT" = both ]; then
  have claude || need "Claude Code の CLI（claude）"
fi
if [ "$AGENT" = codex ] || [ "$AGENT" = both ]; then
  have codex || need "Codex CLI（codex。インストール後に codex login）"
fi
if have python3 && python3 -c "import sys; sys.exit(sys.version_info < tuple(map(int, '$MIN_PYTHON'.split('.'))))"; then
  :
else
  need "python3 $MIN_PYTHON 以上（factory/bin/job・hook が使う）"
fi
if have gh; then
  gh auth status >/dev/null 2>&1 || need "gh のログイン（gh auth login。factory が PR を出し、pr-review が投稿する）"
else
  need "gh（brew install gh。factory が PR を出し、pr-review が投稿する）"
fi
have node && have npm || need "node と npm（操作マニュアル・受け入れテスト・wt.sh の振り分けプロキシ）"

# sample-product の BE・FE を動かすもの（無くても factory 自体は動く）
have uv || warn "uv（backend のテスト・lint・型）"
if have docker && docker compose version >/dev/null 2>&1; then
  :
else
  warn "docker compose（backend の DB。テスト DB と wt.sh の開発 DB を作る）"
fi
[ -d "/Applications/Google Chrome.app" ] || warn "Google Chrome（受け入れテストと操作マニュアルが Playwright から使う）"
have aws || warn "AWS CLI（ローカルの BE が AWS の SSO で接続する。scripts/dev/README.md）"
have code || warn "VSCode の code コマンド（コマンドパレット → Shell Command: Install 'code' command in PATH）"

# ── 2. git hooks ───────────────────────────────────────────
echo "== git hooks"
git -C "$WORKSPACE" config core.hooksPath .githooks
echo "core.hooksPath=.githooks（コミットと push の前に gitleaks が secret・個人情報を検査する）"

# ── 3. Playwright（scripts/manual）──────────────────────────
echo "== Playwright（scripts/manual）"
if have npm; then
  if [ -d "$WORKSPACE/scripts/manual/node_modules/playwright-core" ]; then
    echo "インストール済み"
  else
    (cd "$WORKSPACE/scripts/manual" && npm ci --no-audit --no-fund --silent) \
      && echo "インストールしました" \
      || need "scripts/manual の npm ci"
  fi
fi

# ── 4. git-wt の設定（repos/ に symlink がある各リポへ）────────────
# wt.basedir: worktree の作成先を <リポ>/.worktrees に固定する
# wt.copy:    worktree を作るときにコピーするファイル（.env が無いとテスト・ローカル起動が動かない）
echo "== repos/"
setup_gitwt() {  # $1: repos/ の下の名前 / $2 以降: wt.copy に入れるパス
  name=$1; shift
  repo="$WORKSPACE/repos/$name"
  [ -e "$repo" ] || return 1
  git -C "$repo" config wt.basedir .worktrees
  for f in "$@"; do
    git -C "$repo" config --get-all wt.copy 2>/dev/null | grep -qx "$f" \
      || git -C "$repo" config --add wt.copy "$f"
  done
  echo "repos/$name: git-wt を設定（wt.basedir=.worktrees$([ $# -gt 0 ] && echo " / wt.copy=$*")）"
}
configured_repos=0
setup_gitwt backend .env && configured_repos=$((configured_repos + 1))
setup_gitwt web-console && configured_repos=$((configured_repos + 1))
setup_gitwt web-app sample-product-web-app/.env.local && configured_repos=$((configured_repos + 1))
setup_gitwt sample-secondary-backend .env || true
setup_gitwt sample-secondary-web-console || true
setup_gitwt sample-secondary-web-secondary sample-secondary-customer/.env || true
if [ "$configured_repos" -eq 0 ] && [ ! -e "$WORKSPACE/repos/sample-secondary-backend" ]; then
  need "repos/ の symlink（扱うプロダクトのリポを clone して repos/ にリンクする。README のセットアップ）"
elif [ "$configured_repos" -gt 0 ] && [ "$configured_repos" -lt 3 ]; then
  warn "sample-product のリポの symlink が一部しかない（repos/backend・web-console・web-app）"
fi

# ── 5. 環境設定ファイル ───────────────────────────────────────
# プロトタイプのエージェント（sample-fe-*）と sample-review が、ワークスペースとリポの場所を読む
status() { have "$1" && echo available || echo unavailable; }
mkdir -p "$HOME/.claude"
cat > "$CONFIG" <<EOF
# factory-environment 環境設定
<!-- setup.sh が書く。パスが変わったら setup.sh を再実行する -->

## ワークスペースルート
$WORKSPACE

## 記憶空間
$WORKSPACE/notes/sample-product

## リポパス
<!-- ワークスペースルートからの相対パス -->
| key | path | 実体リポ |
|---|---|---|
| backend | repos/backend | sample-product-backend |
| web-console | repos/web-console | sample-product-web-console |
| web-app | repos/web-app | sample-product-web-app |

## ツール
| tool | status | 用途 |
|---|---|---|
| code | $(status code) | 差分を VSCode で開いて見せる |
| mo | $(status mo) | plan・レビューの読む順ガイドの表示 |
| git-wt | $(status git-wt) | worktree の作成 |
EOF
echo "== 環境設定"
echo "$CONFIG を書きました"

# ── 結果 ─────────────────────────────────────────────────
echo ""
if [ -n "$WARNINGS" ]; then
  echo "sample-product の画面・テストを動かすときに要るもの:$WARNINGS"
  echo ""
fi
if [ -n "$MISSING" ]; then
  echo "足りないもの（入れてから setup.sh を再実行してください）:$MISSING"
  exit 1
fi
echo "準備ができました。"
if [ "$AGENT" = claude ] || [ "$AGENT" = both ]; then
  echo 'このディレクトリで claude を起動し、/factory-design <チケット> から始めてください。'
fi
if [ "$AGENT" = codex ] || [ "$AGENT" = both ]; then
  echo 'このディレクトリで codex を起動し、$factory-design <チケット> から始めてください。'
  echo 'Codex の実行方法・WSL2 の手順・hook と計測の違い: docs/codex.md'
fi
