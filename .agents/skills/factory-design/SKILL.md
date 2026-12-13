---
name: factory-design
description: 要件と plan を人と固め、設計ゲートで job を作り、実装中の問いへの回答と PR 後の工程を進める。
---

# factory-design (Codex)

1. [Codex 実行アダプター](../../../factory/runtimes/codex.md) を読む。
2. [共有ワークフロー](../../../.claude/skills/factory-design/SKILL.md) を読み、依頼された工程を実行する。参照先も必要な工程の分だけ読む。
3. 共有本文の Claude 固有の起動・model・hook・ツール名はアダプターに従って読み替える。成果物と gate の条件は変更しない。

工程が指定する実装・検証・承認は独立したワーカーに委譲する。ワーカーのプロンプトには共有ロールと Codex 用の問い・回答手順を含める（アダプターの `codex-agent prompt` / `run`）。ホストにないツールや権限が必要な工程を完了扱いにしない。

