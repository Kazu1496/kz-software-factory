# scripts/dev — worktree ごとの並行起動

sample-product (とsample-secondary) の BE / Console / web-app を、worktree ごとに競合なしで同時に動かす。ブランチ名ごとに **スロット n**（1〜15）を割り当て、ポート・開発 DB・Redis をスロットから決める。リポのファイルは書き換えない（レビュー用の未ステージの差分に混ざらない）。

| | スロット n のとき | 切り替え方 |
|---|---|---|
| BE | `http://localhost:18000+n` | runserver のポート |
| 開発 DB | `sample_dev_<ブランチ>`（初回に共有の開発 DB `postgres` を複製し migrate） | 環境変数 `DB_NAME` |
| Redis | db 番号 n | 環境変数 `REDIS_LOCATION` / `CELERY_BROKER_URL` |
| CORS | 14201〜 / 14401〜 を許可に足す | `py/sample_wt_settings.py`（`DJANGO_SETTINGS_MODULE`） |
| Console | `http://localhost:14200+n` | 接続先は `localhost:80`（master は `localhost:8000`）固定のまま。:80 と :8000 の振り分けプロキシ（`router.mjs`）が Origin のポートを見て BE 18000+n へ転送 |
| web-app | `http://localhost:14400+n` | 環境変数 `NEXT_PUBLIC_BACKEND_API_URL` |
| 画面の遷移先 | `:4200` / `:4400` 宛ての遷移 → `14200+n` / `14400+n` | Console の `hostingUrl` / `customerUrl` は :4200 / :4400 固定（代行ログイン後の遷移など）。振り分けプロキシが :4200 / :4400 でも待ち受け、遷移元（Referer）のスロットの FE へパスとクエリを保ってリダイレクト。遷移元が分からなければ `wt.sh default` のスロット |
| テスト DB | `sample_<チケット（小文字・ハイフン無し）>_<タスク>`（例 `sample_task_key1234_calc`。factory がタスクごとに用意する） | `products/sample-product/adapters/testdb.sh` |

## 使い方

```bash
# work のブランチの worktree を全部（repos/ の 3 リポから同名ブランチを拾う）
scripts/dev/wt.sh up release/TASK-202

# FE に変更が無い work: develop（メインのチェックアウト）の FE を work の BE につなぐ
scripts/dev/wt.sh up --with release/TASK-202 repos/web-console repos/web-app

scripts/dev/wt.sh status             # 一覧
scripts/dev/wt.sh down <対象>         # 停止（DB とスロットは残す）
scripts/dev/wt.sh destroy <対象>      # 停止＋開発 DB 削除＋スロット解放（work を閉じるとき）
scripts/dev/wt.sh default <対象>      # 従来の :4200 / :4400 や Origin なしのリクエストの振り分け先
```

- 状態・ログは `.dev/`（コミットしない）。ログは `.dev/logs/<スロット>-<リポ>.log`
- worktree に `node_modules` が無ければ、`package-lock.json` が同じならメインのチェックアウトのものを symlink で借りる（違えば `npm ci`）
- sudo は要らない（macOS は一般ユーザーでも :80 を開ける）。:8000 を手で起動した runserver 等が使っている間は :8000 の振り分けだけ止まる（`wt.sh status` と `.dev/logs/router.log` に出る）。逆にプロキシが先に :8000 を取ると、手で `manage.py runserver`（既定 8000）は起動できないので、BE も `wt.sh up` で起こす。従来の `sudo scripts/runserver-80.sh` が :80 を使っている間はプロキシが起動できないので、そちらを止めてから `wt.sh router start`
- :4200 / :4400 を別のプロセス（従来の `ng serve` 等）が使っている間は、そのリダイレクトだけ止まる（`.dev/logs/router.log` に出る）。`router.mjs` を変えたら `wt.sh router stop` → `wt.sh router start`
- ログインは FE のポートごとに別（Console は localStorage）。スロットを変えたらログインし直す

## sample-secondary

sample-secondaryの3リポも同じ使い方で動く (`repos/sample-secondary-*` から同名ブランチを拾う)。スロットはSAMPLEと分け合い、ポートの基準・DB・Redisだけを変える。

| | スロットnのとき | SAMPLEとの違い |
|---|---|---|
| BE | `http://localhost:18100+n` | — |
| 開発DB | `tr_dev_<ブランチ>` | sample-secondaryのcomposeのDB (:5442) の、メインのチェックアウトの `.env` の `DB_NAME` (無ければ `postgres`) を複製する |
| Redis | db番号n | sample-secondaryのcomposeのRedis (:6389) |
| 管理画面 | `http://localhost:14300+n` | 接続先が `localhost:8085` 固定なので、振り分けプロキシ (`router.mjs --product sample-secondary`) を:8085で起こす |
| 募集サイト | `http://localhost:14500+n` | 本体は `sample-secondary-customer/` |
| 画面の遷移先 | `:4210` / `:4410` 宛ての遷移 → `14300+n` / `14500+n` | — |

- 同じブランチ名がSAMPLEにもあると (BUGのチケットなど)、ブランチ名だけの指定は止まる。`--product sample-product|sample-secondary` かworktreeのパスで指定する
- Originで決まらないリクエストの振り分け先は製品ごとに持つ (`.dev/default` と `.dev/default-sample-secondary`)。複製元のDBは `SAMPLE_WT_SECONDARY_SOURCE_DB` で上書きできる
- :8085を `scripts/runserver-8085.sh` が使っている間はsample-secondaryのプロキシが起動できないので、止めてから `wt.sh router start sample-secondary`
- `--mock` はSAMPLEだけ (モックの土台がSAMPLEのFEにしか無い)
- テストDB (`tr_<チケット>_<タスク>`) は、パックの `adapters/testdb.sh` がsample-secondaryのcomposeのDB (:5442) に作る。受け入れテストの起動 (パックの `adapters/env.sh`) はまだ無い

## AWS の認証（SSO）

- ローカルの BE は `.env` の `AWS_PROFILE`（IAM Identity Center の Developer）で AWS に接続する。共有のアクセスキー（`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`）は 2000-01-01 に無効化。手順の正はリポの `docs/setup-guide.md`「AWS の認証（SSO）」
- `.env` は worktree ごとにある（`git wt` が作成時にメインの `.env` をコピーする。`wt.copy`）。メインを直しても既存の worktree には入らないので、全部直す
- `wt.sh aws` で全 worktree の `.env` とログイン状態を一覧する。`wt.sh up` も BE の起動前に確かめて警告する（起動は止めない）
- SSO のセッションが切れたら `aws sso login --profile <AWS_PROFILE の値>`。エラーが続くなら `wt.sh down` → `up` で BE を再起動

## worktree の片付け（`worktree-audit.sh`）

```bash
scripts/dev/worktree-audit.sh                 # このワークスペースの worktree を分類（読むだけ）
scripts/dev/worktree-audit.sh repos/backend   # ほかのリポも見られる
```

- `git fetch --prune` のあと、worktree ごとに分類（`safe` / `open-pr` / `wip` / `closed` / `empty`）・base より先のコミット数・未コミットの変更（追跡中+未追跡）・PR・最終コミットの日付を表にする。PR は `gh pr list` 1 回でまとめて取る
- 最後に `safe`（変更なし・PR が MERGED・base に入っている）だけを並べた `git wt -d ...` の一行を出す。消すのは人がその一行を貼って行う（スクリプトは何も消さない。分類は助言）
- `git wt -d` は、リモートの同名ブランチと中身がずれているブランチを消さない（worktree だけ消える）。表の注記に出す
- `.claude/worktrees/` はアプリのセッションの worktree。使っているセッションがあれば、消す前にアーカイブする
