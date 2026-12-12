---
name: pr-review
description: Generic pr-review workflow for development tasks.
---

指定された差分と要件を読み、受け入れ条件、例外、権限、テストを確認する。根拠と場所を示し、未確認の事項を明示する。レビューコメントは依頼されたときだけ外部へ投稿する。

Claude 側では自分で作業せず、`python factory/bin/codex-agent run factory-reviewer --brief <UTF-8-file>` で GPT-6 Astra に委譲する。Codex 側では GPT-6 Astra でこの役割を実行する。
