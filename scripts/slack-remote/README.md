# slack-remote

Slack の DM から、この Mac の Claude Code を動かすボット。Mac で常駐し、Socket Mode で Slack につなぐので、公開 URL もポート開放も要らない。

## 使い方

| やること | 送るもの |
|---|---|
| 新しく始める | ボットへの DM に指示を書く（作業ディレクトリは `CLAUDE_DEFAULT_CWD`） |
| 場所を指定して始める | 1 行目に `dir: repos/backend`（`CLAUDE_DEFAULT_CWD` からの相対パスか絶対パス）、2 行目以降に指示 |
| 続ける | そのスレッドに返信する（同じセッションを resume する） |
| 止める | スレッドに `stop`（または「止めて」「中断」）。出ている確認と、実行中に送った続きも取り消す |
| 権限の確認 | スレッドに出るボタンで「許可 / このセッションでは常に許可 / 拒否」。30 分押さなければ拒否。Edit・Write は書き換える中身も出す。「常に許可」は settings には書かず、そのセッションの中だけ |

- 届くのは自分のアカウントの DM ではなく、Slack の「アプリ」欄に出るボット（Claude Remote）との DM
- Slack に添付したファイルは読めない（本文だけ渡す）

- 1 スレッドが 1 セッション。実行中に返信すると、終わってから順番に流す
- 途中経過は 1 つのメッセージに、使ったツールの直近 8 件を出す。終わると所要時間・費用・session ID に変わる
- Mac で続きを触るなら、その作業ディレクトリで `claude --resume <session ID>`
- `~/.claude` と各リポの settings・CLAUDE.md をそのまま読む。settings で許可済みの操作はボタンを出さずに通る

## セットアップ

0. **CLI でログインしておく**: ボットは Claude Code の CLI の認証を使う（Desktop アプリのログインとは別）。ターミナルで `claude` を開いて `/login`。`claude -p "ok"` が返れば準備できている
1. **Slack アプリを作る**: <https://api.slack.com/apps> →「Create New App」→「From a manifest」→ ワークスペースを選び、`manifest.yml` を貼る。会社のワークスペースでは管理者の承認が要ることがある
2. **トークンを 2 つ取る**
   - 「Basic Information」→「App-Level Tokens」で `connections:write` のトークンを作る（`xapp-` で始まる）
   - 「Install App」でワークスペースに入れ、Bot User OAuth Token を控える（`xoxb-` で始まる）
3. **自分の Slack のメンバー ID を調べる**: Slack で自分のプロフィール →「⋮」→「メンバー ID をコピー」（`U` で始まる）
4. **設定ファイルを作る**（下の「設定」）
5. **動かしてみる**: `./run.sh` で起動し、Slack のアプリの「メッセージ」タブから DM する
6. **常駐させる**: `./install-launchd.sh`。ログインしたら起動し、落ちたら立て直す。ログは `~/Library/Logs/slack-remote/`。外すときは `./install-launchd.sh --uninstall`

LaunchAgent はこのディレクトリのパスを覚えるので、worktree ではなくメインのチェックアウトから入れる。

## 設定

`~/.config/slack-remote/env`（リポの外。`chmod 600` にする）。

```sh
SLACK_BOT_TOKEN=xoxb-...
SLACK_APP_TOKEN=xapp-...
SLACK_ALLOWED_USER_IDS=U0123456789          # 操作してよい人。カンマ区切り
CLAUDE_DEFAULT_CWD=~/projects/<作業するディレクトリ>
# SLACK_REMOTE_ALLOWED_ROOTS=~/projects     # dir: で指定してよい場所。カンマ区切り。省略すると CLAUDE_DEFAULT_CWD の下だけ
# CLAUDE_MODEL=                             # 省略すると Claude Code の既定
```

## 守りの前提

- `SLACK_ALLOWED_USER_IDS` 以外の人の DM とボタンは無視する
- `dir:` は `SLACK_REMOTE_ALLOWED_ROOTS` の下だけ
- 権限モードは `default`。settings で許可していない操作は必ずボタンで聞く
- Slack に出るのは Claude の返答とツールの要約。会社のワークスペースの、自分とボットの DM に限る
- スレッドとセッションの対応は `~/.config/slack-remote/sessions.json`（再起動しても続けられる）。再起動の前に出ていたボタンは無効になる

## テスト

```sh
uv run --group dev pytest
```

Slack と Claude を偽物に差し替えて、スレッドとセッションの対応・承認の流れ・作業ディレクトリの制限を確かめる。

本物の Claude で試すときは、Desktop アプリのセッションのシェルから直接動かさない。そのシェルは Desktop の環境変数（`ANTHROPIC_BASE_URL`・`CLAUDE_CODE_*` など）を引き継いでいて、launchd から動かすときと認証の状態が変わる。`env -i HOME="$HOME" USER="$USER" PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/bin:/bin"` を前に付けて、きれいな環境で動かす（`claude auth status` の確認も同じ）。
