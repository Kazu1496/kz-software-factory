# Codex runtime

共有 skill と役割を読み、Claude 固有のツール名は現在利用できるツールへ読み替える。モデルは Codex の既存設定を使う。ワーカーの brief には job、対象リポ、計画、担当範囲を書く。`factory/bin/codex-agent prompt <role>` に標準入力で渡すとプロンプトを生成する。`run` は独立した Codex CLI を起動する。対象リポへの書き込みが必要なら `--add-dir <path>` を明示する。権限や信頼の確認を迂回しない。
