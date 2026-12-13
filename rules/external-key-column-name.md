---
applies_to: {role: [be], stage: [design, build, review]}
---
# 外部サービスのキーの列はサービス名で名付ける

外部サービスのチケット・ID を残す列は、プロジェクトやボードの名前ではなくサービス名で名付ける（例: `project_ticket_key` ではなく `jira_ticket_key`）。保存先は、専用のテーブルを作る前に、同種の既存実装にならって既存の行に足せないかを考える。
