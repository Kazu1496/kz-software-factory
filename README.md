# Software Factory

Claude Code と Codex で共通の開発手順を使うための最小構成です。Python 3.11 以上と Git を使い、macOS と Windows ネイティブで実行できます。実在する会社の資料・プロダクト設定・業務仕様は同梱しません。

## 準備

両方の CLI（Claude Code と Codex）をインストールし、ログインしてください。このリポジトリを開くと、それぞれ `.claude/skills` と `.agents/skills` から手順を読みます。

対象アプリは別の Git リポジトリに置きます。合意した計画を Markdown で作り、目的・変更範囲・受け入れ条件・検証コマンドを明記してください。作業記録は `.factory/` に保存し、配布リポジトリには登録しません。

```sh
python -m factory.job create sample --repo /path/to/app --plan /path/to/plan.md
python -m factory.job status sample
python -m factory.job advance sample
```

Windows では `--repo "C:\path\to\app"` のように指定できます。`python` が無い macOS 環境では `python3` を使ってください。

## 手順

`design → build → verify → review → approve → done` の順で進みます。`advance` は一段だけ進めます。

1. 計画を合意し、`create` と `advance` で実装を開始します。
2. 実装担当が対象アプリを修正・コミットします。`advance` で検証に進みます。
3. `python -m factory.job check sample -- python -m unittest discover` など、計画の全検証を実行します。コマンドは対象アプリのルートで実行されます。
4. `advance` でレビューに進み、実装担当とは別のセッションで検証結果と変更を確認します。
5. `review sample --report /path/to/review.md` で報告を登録します。先頭行は `VERDICT: PASS`、続く行に根拠を書きます。
6. `advance` で承認に進み、人が確認した報告を `approve sample --report /path/to/approval.md` で登録します。先頭行は `DECISION: APPROVE`、続く行に根拠を書きます。最後の `advance` で完了します。

上記の各サブコマンドには `python -m factory.job` を付けます。修正が必要なら `rework sample` で実装に戻します。問いは `ask sample "質問"`、回答は `answer sample Q-1 "回答"` で記録します。問い・回答・手戻りは古い検証と承認を無効にします。計画の変更は新しい job として作成します。

## エージェント

Claude Code では `/factory-design`、`/factory`、`/pr-review`、Codex では `$factory-design`、`$factory`、`$pr-review` を使います。Codex ワーカー用プロンプトは `python factory/bin/codex-agent prompt factory-builder` に brief を標準入力で渡して生成できます。`run` は独立した `codex exec` を実行します。

## 制限と検証

この版は汎用の最小実装です。元のダッシュボード、業務連携、プロダクトパック、自動 PR 作成、並列スケジューラーは含みません。コマンドはローカル記録と指定した検証だけを扱い、GitHub へ push しません。

チェックは現コミットに結び付けます。対象リポに未コミット変更がある場合、未回答の問い、失敗した検証、古いレビューがある場合は進行を拒否します。検証コマンドの十分性、別セッションでのレビュー、人による承認の真正性は運用側で確認します。報告の登録は本人確認やセキュリティ境界ではありません。

```sh
python -m unittest discover -s factory/tests
```

テストは状態遷移、問い、検証失敗、古い証拠、排他制御、Codex アダプターを確認します。実モデルを呼ぶ E2E は含みません。

## モデルの振り分け

| 役割 | 実行環境 | 固定するモデル |
|---|---|---|
| オーケストレーター | Claude Code | `claude-opus-5-5` |
| 設計・実装・テスト・レビュー・承認補助 | Codex CLI | `gpt-6-astra` |

job を作った後、対話ターミナルで起動します。

```sh
python -m factory.orchestrate sample
```

`--dry-run` を付けると起動コマンドだけを表示します。Claude Code では Opus のオーケストレーターが Codex CLI を呼び、各ワーカーを独立した GPT-6 Astra セッションで実行します。Claude ネイティブのサブエージェントは使いません。Codex から `$factory` を呼んだ場合も、オーケストレーターはこの Claude 起動コマンドへ引き継ぎます。

ワーカーだけを手動で起動する例:

```sh
python factory/bin/codex-agent run factory-builder --brief .factory/sample/build-brief.md --add-dir /path/to/app
```

brief は UTF-8 ファイルです。対象リポ、計画、担当範囲、出力先を書いてください。既定のモデルは `factory/models.json` で管理し、ワーカーは CLI の `--model` に明示します。手動の `--model` は明示的に設定を変える場合だけ使います。人による最終承認は維持します。

Claude Code v2.1.280 以上と、対象モデルを利用できるアカウントが必要です。CLI がない場合やモデルが利用できない場合、別モデルへ置き換えずエラーを報告します。この環境では Claude CLI が未導入のため、実モデルを使う接続テストは未実施です。

モデル名と指定方法: [Claude のモデル設定](https://code.claude.com/docs/en/model-config)、[Codex のモデル](https://learn.chatgpt.com/docs/models)。
