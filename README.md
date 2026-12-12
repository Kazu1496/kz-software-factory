# Software Factory

Claude Code と Codex で共通の開発手順を使うための最小構成です。Python 3.11 以上と Git を使い、macOS と Windows ネイティブで実行できます。実在する会社の資料・プロダクト設定・業務仕様は同梱しません。

## 準備

利用する CLI（Claude Code または Codex）をインストールし、ログインしてください。このリポジトリを開くと、それぞれ `.claude/skills` と `.agents/skills` から手順を読みます。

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
