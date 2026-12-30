# Software Factory — Claude / Codex

設計合意から実装・検証・独立レビュー・人への引き渡しまでを管理する Software Factory。
元のエンジン、ダッシュボード、ゲート、検証スクリプト、テスト群を復元した構成です。
会社固有の製品資料・実案件の記録・接続先は含めず、架空の sample-product / sample-secondary に置換しています。

## モデルと環境

- オーケストレーター: **GPT-6 Sol** (`gpt-6-sol`)
- builder、reviewer、attacker、approver などその他の役割: **GPT-6 Astra** (`gpt-6-astra`)
- macOS: ローカル実行。Windows: **WSL2 内で完全版を実行**。
- Claude と Codex の設計・スキル入口を共用します。指定モデルでの実行は Claude からも Codex CLI を起動します。

Python 3.11 以上、Git、git-wt、gh、Node.js/npm、gitleaks と Codex CLI を用意し、CLI にログインしてください。
[セットアップ](docs/codex.md)、[ランタイム](factory/runtimes/codex.md)、[復元内容](docs/restoration.md)を参照。

```sh
./setup.sh --agent both
factory/tests/run.sh
factory/bin/dashboard --ensure --open
```

対象リポは `repos/<pack の repo 名>` に配置します。`products/` の例をコピーし、remote・branch・checks・env・チケット連携を自分のプロジェクト用に設定してください。
`example.com`、`example/`、EXAMPLE の ID、架空の業務条件は接続情報ではありません。例の AWS・DB・画面アダプターも利用先の設定が必要です。

## 実行

WSL2で作成済みの練習ジョブを自動実行するには、次の形式で起動します。

```sh
python3 -m factory.orchestrate TASK-1234/example --hosted --headless --worker-network --playwright /absolute/path/to/playwright/index.mjs
```

Solが次の工程を選び、Factoryが独立したAstraワーカー、担当範囲のローカルコミット、
ゲート、レビューを実行します。対象と停止条件は[自動試運転の手順](docs/codex.md#hosted)を参照してください。

設計側で `$factory-design <ticket>`（Claude は `/factory-design`）を開始し、要件・plan・受け入れ条件を人と確認します。
設計合意後に共有手順で job を作成し、別ターミナルから実行します。

```sh
python3 -m factory.orchestrate TASK-1234/example --worker-network
factory/bin/job status TASK-1234/example
factory/bin/dashboard --ensure --open
```

初回は `job create ... --practice` で push/PR を行わない試運転を推奨します。ゲートやレビューは練習時も省略しません。
モデルが利用できない場合は停止し、勝手に別モデルへ切り替えません。

## 復元した機能

- 元の job 状態機械、auto、worktree、並列タスク、統合、再試行、再計画
- ダッシュボード、問いと回答、レビュー画面、diff・投稿記録・タイムライン
- gate、受け入れ条件追跡、テスト凍結、PBT、既知失敗管理、spec 整合検証
- 独立レビュー、敵役、承認、PR準備、feature 環境・テストDBアダプター
- プロトタイプ、マニュアル記録・比較、知識管理、工数・コスト集計
- 元の回帰テスト群と Codex のモデル／起動契約テスト

Claude のセッション解析・コスト集計は Claude 形式用です。Codex 実行のコストを Claude の価格で算出しません。
外部サービスを使うE2Eは、利用先の認証・アプリ設定を用意して実行してください。

[安全な利用方法と報告手順](SECURITY.md)を確認してください。

GitHub の改善・知識整理ワークフローは非公開リポジトリ専用です。自動実行は repository variable
`FACTORY_AUTOMATION_ENABLED=true` と、必要な `OPENAI_API_KEY` secret を設定してから有効化します。
通常の回帰テストはAPIキー不要です。

## 更新したワークフロー

- ダッシュボードで停止中の job、未回答の問い、タスクごとの進行状況を確認できます。停止判定の時間は `factory/config.json` の `stall` で調整できます。
- 画面を変更すると、設定済みのパックでは変更前後のスクリーンショットを作成します。[撮影と掲載の手順](rules/pr-screenshots.md)と[ローカル環境の設定](scripts/e2e/README.md)を確認してください。
- PR を作成した job は `factory/bin/job ci <job>` で CI の結果を確認します。軽量フローはパックで `light_lane` を有効にした対象で、plan に `## 道` と `light` を指定した場合に使えます。条件を外れると通常の検証に戻ります。
- レビューでお金・権限・個人情報への影響が新たに分かった場合は、専門レビューを追加します。個人情報はログや外部連携への露出とマスクも確認します。

[Slack メンション整理](.claude/skills/slack-mention/SKILL.md)と[Slack からの遠隔操作](scripts/slack-remote/README.md)は任意です。常駐機能は Claude と macOS 向けです。通知先のサンプルを利用先の設定に置き換えてください。通常のセットアップでは起動しません。

GitHub Actions の状態遷移テストは PR と手動実行に対応します。毎日の実行は非公開リポジトリで `FACTORY_AUTOMATION_ENABLED=true` で有効になります。自動改善 PR では実装後に別の Astra ワーカーが検証し、指摘があれば修正と再検証を行います。

## 利用条件

このリポジトリにはオープンソースライセンスを設定していません。閲覧・フォークなど GitHub の利用規約や法令で認められる範囲を超えてコードや文書を利用・再配布する場合は、事前に権利者の許可を得てください。外部依存パッケージには各配布元のライセンスが適用されます。
