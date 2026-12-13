# 機能復元の範囲

短縮版で欠けていた factory/bin、factory/lib、dashboard.html、dashboard-review.js、scripts、products、rules、共有 roles/skills を元の構成から復元しました。
全40個の既存テストモジュールを維持し、モデル起動の検証を追加しています。
エンジンの検証条件を緩めず、会社固有の識別子はコード・設定・参照・テストを対応させて置換しています。

製品の知識文書、実案件の経緯、社内ポリシー原文は汎用説明や配置用テンプレートに置換しています。
これは機能削除ではなく、利用先の知識・設定を注入する境界です。サンプルパックは架空で、外部サービスの接続完了を意味しません。
機械的な回帰検証でモデル振り分けの違いを保つため、旧モデルの選択パターンを明示的な tests/fixtures/routing.json に分離しました。
本番 config.json のモデルはすべて Astra で、別テストで検証します。

フルエンジンは macOS / Linux / Windows WSL2。Windows ネイティブでの full engine 起動は対応外です。
Codex のモデル設定・プロンプト生成はWindowsネイティブでも検証します。
