#!/usr/bin/env bash
# ローカル（wt.sh で起動した BE）の MEMBER に、Playwright で使うログインリンクを発行する。パスワードは使わない。
# 使い方: scripts/e2e/login-link.sh <BE のブランチ> <MEMBER の会社名> <Console の URL> <URL を書くファイル>
#   例: scripts/e2e/login-link.sh release/TASK-203-register "Example Organization" http://localhost:14204 /tmp/x/login_url.txt
# トークンの有効期限は 1 時間。同じ MEMBER の古いトークンは消す（ログインし直すと前のセッションは切れるので、1 つのブラウザで使い回す）
# 終了コード: 0 = 発行した / 1 = 発行できない（理由を表示）/ 2 = 引数エラー
set -euo pipefail
[ $# -eq 4 ] || { sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
WS=$(cd "$(dirname "$0")/../.." && pwd)
out=$(SAMPLE_E2E_CL="$2" SAMPLE_E2E_FE_URL="$3" SAMPLE_E2E_OUT="$4" "$WS/scripts/dev/wt.sh" shell "$1" --product "${SAMPLE_E2E_PRODUCT:-sample-product}" < "$WS/scripts/e2e/issue_login_link.py" 2>&1 || true)
if echo "$out" | grep -q '^ISSUED'; then echo "OK: $4 に書いた"; exit 0; fi
echo "$out" | grep -E '^NG|Error|Exception' >&2 || echo "$out" | tail -5 >&2
exit 1
