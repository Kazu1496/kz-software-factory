#!/bin/bash
# 設定ファイルを読み、スリープを止めたままボットを動かす（launchd からも手元からも使う）
set -euo pipefail
cd "$(dirname "$0")"
ENV_FILE="${SLACK_REMOTE_ENV:-$HOME/.config/slack-remote/env}"
[ -f "$ENV_FILE" ] || { echo "設定ファイルがありません: ${ENV_FILE}（README の「設定」）" >&2; exit 1; }
set -a; . "$ENV_FILE"; set +a
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
exec caffeinate -is uv run --quiet python bot.py
