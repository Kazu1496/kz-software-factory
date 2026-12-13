---
applies_to: {stage: [build, review]}
---
# PR のタイトルとコミットメッセージ（sample-secondary）

PR のタイトル（`pr.md` の 1 行目）とコミットの件名は `DEMO-<番号> <日本語の説明>`（バグの BUG は `BUG-<番号> <日本語の説明>`）の形にする。番号は builder のヘッダーの `Ticket:`（ブランチ名の番号）。sample-product の `TASK-<番号> <案件名>>…` の形は使わない。

コミットの件名は、すべて番号で始める。`fix:`・`test:` などの種類を付けるなら、番号のあとに書く（`BUG-<番号> fix: …`）。件名が `fix:`・`test:` だけで始まるコミットを作らない。マージコミットは対象外。
