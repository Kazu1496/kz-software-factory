---
applies_to: {role: [be], stage: [design, build, review]}
---
# backend のテストは層で役割を分ける

View のテストは、ステータスコード・バリデーションエラー・レスポンスの形・権限だけを確かめ、DB の状態（保存内容・履歴・関連モデル）は assert しない。データの変更は usecase / service のテスト（例: `apps/customers/tests/usecase/`）で確かめる。

bugfix の再現テストも同じ分け方で、不具合のある層のテストに書く（データの誤りなら usecase / service のテスト。View のテストで DB を見て再現しない）。
