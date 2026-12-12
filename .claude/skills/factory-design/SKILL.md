---
name: factory-design
description: Generic factory-design workflow for development tasks.
---

対象リポと変更範囲を確認し、目的・受け入れ条件・検証コマンドを計画に書く。不明点は人と合意する。計画を create に渡して固定し、合意後に実装へ進む。実在する会社の資料を配布物へコピーしない。

Claude 側では自分で作業せず、`python factory/bin/codex-agent run factory-planner --brief <UTF-8-file>` で GPT-6 Astra に委譲する。Codex 側では GPT-6 Astra でこの役割を実行する。
