---
applies_to: {stage: [design, build, review]}
---
# feature・bugfix のタスクでは refactoring しない（厳格）

feature・bugfix のタスクは、AC・不具合の修正に要る最小の変更だけをする。振る舞いを変えない構造の変更（名前の変更・関数の抽出・共通化・移動・既存コードの整理）は、担当パスの中でもしない。

- **builder**: refactoring した方が良いと分かっても手を付けず、問い（non-blocking。「refactor の提案: 対象と理由」）に出して進める
- **設計セッション**: 調査・分析で refactoring の候補が見つかったら、人に確かめてから、別の work（種別 `refactor`）として起票・管理する。今の work の plan・タスクには入れない。人の PR レビューで出た共通化などの提案も同じ
- **レビュアー**: AC・不具合の修正に要らない構造の変更が差分にあれば、CHANGES で戻させる
- `fix-structural-nits.md`（構造の不自然さは直す）は、feature・bugfix では自分が足したコードの中だけに当てる

