---
applies_to: {stage: [build, review]}
---
# PR のタイトル（sample-product）

PR のタイトル（`pr.md` の 1 行目）は `TASK-<番号> <案件名>><ドメイン名>><要件を一行>` の形にする。番号は PR が紐づくチケット（案件に 1 本の PR なら案件、サブタスクごとの PR ならサブタスクの番号）で、builder のヘッダーの `Ticket:`（ブランチ名の番号）。job のチケット（エピック）ではない。同じ案件に先例の PR があれば、その書き方に合わせる。

本文のチケットのリンク（ブランチ名・job 名を書かない。形が合わないと task gate が止める。パックの `pr`・`task_tickets`）:

- `## チケット`: 1 行目に `https://tickets.example.com/browse/<Ticket>`。PR がサブタスクに紐づくなら、2 行目にヘッダーの `Linked tickets:` の案件のリンク。本文で最初のリンクは `<Ticket>` にする（リポの Actions が最初のリンクをブランチ名の番号に書き換えるため、案件を先に書くと消える）
- `## 動作確認`: `Linked tickets:` のテストチケット（案件に紐づくもの）のリンク
