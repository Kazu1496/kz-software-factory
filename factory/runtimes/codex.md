# Codex で共有ワークフローを実行する

この文書は Claude 固有の起動・ツール・待機操作を読み替えるためのアダプター。工程、spec、成果物、job の状態遷移は `.claude/skills/` の共有本文に従う。読み替えは、その本文や参照先で再び Claude の操作が出た場合にも適用する。ホストの指示と権限が優先する。

## 環境と入口

- macOS、または Windows の WSL2 内で実行する。Factory の実行、Codex CLI、対象リポ、Python、git-wt、gh は同じ OS 環境にそろえる。Windows ネイティブの PowerShell で Unix エンジンを直接実行しない。
- 共通規約は `CLAUDE.md`、対象リポの規約は `AGENTS.md` と共有本文が指定する `CLAUDE.md` を読む。
- `/factory-design`、`/factory`、`/pr-review` などの Claude スキル表記は Codex では `$factory-design`、`$factory`、`$pr-review` と読み替える。参照先の相対リンクは共有本文のディレクトリから解決する。
- `.claude/settings.json` の permissions/hooks、agent frontmatter の model/tools/hooks は Codex に自動適用されない。設定ファイルをコピーして適用済みとみなさない。
- `~/.claude/factory-environment.config.md` は既存の共通環境情報として引き続き読む（`setup.sh --agent codex` でも生成する）。

## オーケストレーターと独立ワーカー

Factory は `job next` / `auto` の指示を実行する。実装・レビュー・承認をオーケストレーター自身で代行しない。

独立CLIワーカーを起動するオーケストレーターには `factory.orchestrate --worker-network` を使用する。
子CLIは `--ephemeral` で実行し、SQLiteとログを実行ごとの一時ディレクトリに保存する。認証情報を含むCodexホームへの書き込み許可は追加しない。成果物と最終報告はFactoryに残す。
ブラウザや許可された連携先への通信が必要なワーカーに限り、`codex-agent run` に `--network` を指定する。
ネットワーク権限の不足を、sandbox全体の無効化で回避しない。

1. 共有手順の `job task ... build`、`job started`、`job accept-start` などを実行する。
2. 共有手順に指定された brief を完全なまま取得し、その round で読む指摘を付ける。書き先や spec の版を推測しない。
3. 各役割を独立した子エージェントとして起動する。Codex の子エージェント機能が使える場合は次のコマンドでプロンプトを作り、その出力全体を渡す。親の会話全体は引き継がせない。

   ```sh
   factory/bin/job brief TASK-1234/example be | python3 factory/bin/codex-agent prompt factory-builder
   ```

   子エージェント機能が無い場合は、同じ入力で独立した CLI ワーカーを起動する。

   ```sh
   factory/bin/job brief TASK-1234/example be > /tmp/factory-brief.txt
   # 上の終了コードが 0 であることを確認してから実行する。
   python3 factory/bin/codex-agent run factory-builder --add-dir /absolute/task/worktree < /tmp/factory-brief.txt
   ```

   実際には job・task・round ごとに別の一時ファイルを使う。書き込みが必要な worktree は `--add-dir` で明示する。Git の管理ディレクトリへの権限不足が出たら、必要な範囲を環境側で許可してから再試行する。sandbox を無効化して通さない。
4. 完了までホストのプロセス待機または子エージェントの完了通知で追跡する。`run_in_background` / `SendMessage` はホストの同等機能へ読み替える。CLI ワーカーは自動的にこのチャットへ通知しないので、完了を待たずに追跡を終えない。失敗・最終回答なしを READY と扱わない。
5. 共有手順の成果物確認・状態遷移を実行し、`auto` に戻る。レビュー・承認は毎回別ワーカー。CLI での再開は新規ワーカーに最新 brief と指摘を渡す。ネイティブの同一 builder への継続依頼は同じ building 内だけで使用できる。

既定は Orchestrator **GPT-6 Sol**、その他すべて **GPT-6 Astra**。
`python3 -m factory.orchestrate TICKET-123/slug` で専用の Sol セッションを開始する。
ワーカーは `factory/bin/codex-agent run <role>` で独立起動する。ホストの子エージェントを使う場合も Astra を明示できることが条件。
共有文書に残る Claude モデルや Gemini の例は任意の別設定であり、既定の実行では使用しない。

## 問い・回答とセッションの連携

- builder は [codex-worker.md](codex-worker.md) の `ask` / `inbox` を明示的に実行する。共有本文の「hook が届ける」はこの手順に置き換える。
- オーケストレーターは `auto` に出る `ask` を処理する。gate に未読回答で拒否されたら、回答を builder に届け、修正後に再試行する。回答を読んだだけで gate を強制通過させない。
- 設計側は人と plan に合意して `job create` する。別の Codex CLI を同じルートで開いて `$factory run <job>` を実行する。`start_session`、Claude モデル指定、Claude Desktop のセッション API は使用しない。アプリで別チャットを作る操作は、そのホストが許可する手順に従う。
- 設計側は `job watch <job> --until-event` を監視する（job を省略しない）。常駐できないホストでは `--once` で再開時に確認する。監視していない間も常駐していると報告しない。
- 別チャットへの通信手段が無ければ、job のファイルを正として `$factory run <job>` を再実行する。設計側で `job answer` したあと、factory 側が `auto` を再実行すれば状態を拾える。別チャットへ通知したと偽らない。
- 人の回答待ちでは共有手順どおり止まる。経過時間を合意として扱わない。

## 外部サービス・hook・表示の範囲

Jira/Confluence/Slack は同等の接続済みツールを探す。共有本文の固有 tool 名をそのまま呼ばない。PR・チケット・メッセージの書き込みはユーザーが許可した範囲に限る。必要なサービスが無ければ、その工程を未完了として不足を報告する。

Claude の `fresh-read-gate` / `commit-guard` / `learning-gate` は自動では動かない。外部文書は更新直前に読み直し、commit 前には差分と gitleaks を確認し、終了時には未対応の振り返りを確認する。これらは Codex では手順としての検査であり、Claude と同じイベント hook の強制力はない。git hooks と job/gate による強制検査は共用する。

ダッシュボードの job・成果物・レビュー表示は共用する。Claude のセッション一覧・トークン・料金・プラン上限表示は Codex の使用量ではない。Codex 実行時は `FACTORY_NO_USAGE=1 factory/bin/dashboard --ensure --open` で起動する。既に起動しているダッシュボードの環境変数は変わらない。Codex の使用量を 0 円や計測済みと報告しない。既存の Claude 用 GitHub Actions は変更しない。
