# Claude と Codex の両対応

状態機械・gate・プロダクトパック・成果物を共用し、Codex の入口とワーカー起動だけを追加している。Claude は従来どおり `.claude/skills/` を使う。Codex は `.agents/skills/` から共有本文と `factory/runtimes/codex.md` を読む。本文を二重管理しない。

## 対応環境

| 環境 | 実行方法 |
|---|---|
| macOS | 従来の依存ツールと Codex CLI をインストールして実行 |
| Windows | WSL2 の Linux 内に Factory、対象リポ、依存ツール、Codex CLI を置いて実行 |
| Windows ネイティブ | 起動用 PowerShell のみ。Factory エンジンの直接実行は非対応 |

エンジンは `fcntl`、POSIX shell、symlink、git-wt を使うため、Windows では WSL2 を使う。これは Codex アプリ自体の Windows 対応とは別の制約。

## macOS

README のリポのリンクと依存ツールを用意し、Codex CLI をインストール・ログインする。OpenAI API キーを新しく作る必要はなく、CLI で設定済みの認証を使う。

```sh
codex login
./setup.sh --agent codex
# 両方の CLI を使う場合
./setup.sh --agent both
factory/tests/run.sh
codex
```

引数なしの `setup.sh` は従来と同じ Claude 用。Codex 用の設定でも共有の環境情報は `~/.claude/factory-environment.config.md` に保存する。

## Windows / WSL2

1. WSL2 が未導入なら、管理者 PowerShell で `wsl --install -d Ubuntu` を実行し、必要に応じて再起動する。これは OS の変更なのでセットアップスクリプトから自動実行しない。
2. Ubuntu 内に Git、Python 3.11 以上、Node.js/npm、gh、git-wt、gitleaks と使用する CLI をインストールする。`mo` は任意。`gh auth login` と `codex login`（Claude も使うならそのログイン）も WSL 内で行う。Windows 側の CLI やログインを前提にしない。
3. Factory と対象リポを Linux 側（例: `~/src/`）に clone し、README の `repos/` symlink を Linux 側で作る。Windows と WSL で同じ job/worktree を同時に操作しない。
4. WSL 内で `./setup.sh --agent codex`（両方なら `both`）と `factory/tests/run.sh` を実行する。Linux では Homebrew が無ければ、不足ツールは一覧で報告されるので手動で導入する。
5. 同じルートで `codex` を開く。Windows から開く場合は以下の起動スクリプトも使える。

```powershell
.\scripts\dev\factory-wsl.ps1 -Distribution Ubuntu -RepoPath /home/me/src/kz-software-factory -Agent codex
```

WSL 内で CLI が PATH から見える状態にしておく。ランチャーは shell の起動設定を読み込まないため、nvm 等で対話 shell のときだけ CLI が見える場合は WSL の端末内で起動する。ダッシュボードが自動で開かなければ、表示された localhost URL を Windows のブラウザで開く。


## 使い方

設計用 Codex:

```text
$factory-design TASK-1234
```

plan に合意して job を作ったら、同じルートの別の Codex セッション:

```text
$factory run TASK-1234/example
```

PR のレビュー:

```text
$pr-review <PR URL>
```

共有のジョブ形式なので、途中で Claude/Codex を切り替える場合も同じ job を読める。ただし古いワーカーを停止・完了させてから切り替え、一つの job を二つのオーケストレーターで同時に動かさない。初回は `job create ... --practice` で push/PR を行わない練習 job を通す。

## 対応範囲と確認方法

- 設計、実装、gate、受け入れ、レビュー、承認、PR の共有手順を Codex 用アダプターで利用する。
- ワーカーはホストの独立した子エージェント、または `python3 factory/bin/codex-agent run <role>` を使う。既定モデルは `factory/models.json` の GPT-6 Astra。brief は stdin で渡す。失敗時に別モデルへ勝手に切り替えない。
- Claude の hook は自動移植していない。Codex は問いを `job ask`、回答を `job inbox` で明示的に処理する。外部更新前の再読なども手順として行う。Claude と同一の hook による強制検査は提供しない。
- Claude のセッション一覧・費用・プラン上限は Codex の集計には使えない。Codex では `FACTORY_NO_USAGE=1` を付けてダッシュボードを起動し、job/成果物/レビュー表示を使う。
- Jira/Confluence/Slack/ブラウザは Codex 側でも接続と権限が必要。既存の Claude GitHub Actions は継続し、Codex CI 実行への置換は行わない。
- アダプターの自動テスト: `python3 -m unittest factory.tests.test_codex_agent`。全体の回帰確認: `factory/tests/run.sh`。実モデルの認証・ツール連携・製品の E2E は練習 job で別途確認する。

公式資料: [Codex skills](https://developers.openai.com/codex/skills/)、[Codex exec](https://developers.openai.com/codex/noninteractive/)、[WSL インストール](https://learn.microsoft.com/windows/wsl/install)。

指定モデルで実行する入口は `python3 -m factory.orchestrate <job>`。Sol が調整し、独立した Astra ワーカーが各役割を担当する。

## CLIワーカーと自動試運転

オーケストレーターから独立したCodex CLIを起動する場合、その子プロセスがモデルへ接続するためのネットワークが必要です。
許可された実行では `python3 -m factory.orchestrate <job> --worker-network` を使用します。
ブラウザを操作するワーカーにもローカルHTTP接続が必要な場合は `codex-agent run <role> --network` を明示します。
どちらも既定では無効で、ファイルのsandboxはworkspace-writeのままです。

対話UIを開かず終了結果を待つ場合は `--headless --output <結果ファイル>` を追加します。
正常終了だけでgate合格とみなさず、jobの状態と成果物を確認してください。

## Hosted

新規のfeature練習ジョブを作成してから、WSL2またはmacOSのFactoryルートで実行します。
対象リポジトリとproduct packは事前に設定し、Gitの作成者情報、git-wt、gitleaks、
ログイン済みのCodex CLI、画面テストが必要ならPlaywrightとChromiumを用意します。

```sh
factory/bin/job create TASK-1234/example --practice --product my-product
python3 -m factory.orchestrate TASK-1234/example --hosted --headless \
  --worker-network --playwright /absolute/path/to/playwright/index.mjs \
  --dashboard-port 18900 --output /tmp/factory-result.txt
```

SolがFactoryの提示した操作から次の工程を選択します。ホストは任意のシェル文字列を
実行せず、既定の操作だけを呼び出します。各Astra CLIはホストから独立して起動し、
親のサンドボックスへのCodexホーム追加は不要です。ブラウザー担当は
`--worker-network` 指定時にネットワークを利用できます。これはループバック限定の権限ではありません。
使用するproduct pack、チェック、Gitフックはホストで実行されるため、信頼済みの作業場所で使います。

実装担当が変更とテストを終えるとホストが対象ブランチ・担当範囲・保護パスを検査し、
ステージした差分の検査とgitleaksを通してローカルコミットします。別の実装担当呼び出しが
コミット済みの内容と成果物を確認します。既存差分や検査失敗時は処理を止めます。
失敗時のステージ済み差分は自動で破棄しません。

ジョブごとのログは `.dev/runs/<ticket>/<slug>/` に保存します。
終了コード0の成功条件はhuman-reviewです。画面検証を行った場合は確認用の環境を再起動します。
人の判断、未対応の工程、ワーカー失敗は自動承認せず停止します。停止時は
`factory/bin/job status` と `factory/bin/job next`、担当ログを確認してください。
実行中のまま残った担当の自動再起動、外部へのpush・PR作成、doneへの遷移は対象外です。
