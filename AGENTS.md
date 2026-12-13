共通のプロジェクト規約は [CLAUDE.md](./CLAUDE.md) を読む。

Codex では [factory/runtimes/codex.md](./factory/runtimes/codex.md) の実行アダプターを適用する。
入口は `.agents/skills/`。設計は `$factory-design`、実装は別セッションの `$factory run <job>`、PR レビューは `$pr-review`。
Claude 用の設定・hook・モデル名はそのまま Codex に適用しない。実装と検証は独立したワーカーに分ける。

macOS と Windows (WSL2) で同じ Unix エンジンを使う。セットアップ・制約は [docs/codex.md](./docs/codex.md)。
