---
name: sample-test-ticket
description: Factoryのbefore-doneで、受け入れ基準からテストケースを設計し、実施結果を記録してQAへ渡す。
---

# テストチケットの設計・実施・記録

これは架空の連携例。チケット種別、リンク、状態、シート保存先は利用先で確認して設定する。

## 入力と状態

入力は `<チケット>/<slug>`。`factory/bin/job status <job>` でhuman-reviewにあることを確認する。
jobの固定spec、各タスクのPR、acceptanceの観点と結果、テストチケットの関連を読む。
`factory/bin/job step <job> before-done start` で開始を記録する。

## ケース設計

1. 受け入れ基準にIDを付け、各基準の入力因子、型、代表値、境界値、無効値を整理する。
2. `<work>/test-ticket-run/factors.csv` に `因子,型,水準,区分,根拠` の表を書く。
3. `testcases.csv` に `No,受け入れ基準,水準,テスト手順` を書く。水準は `因子=値` の対応が分かるようにする。
4. `ac-ids.txt` に対象基準IDを1行ずつ書く。基準の漏れ、因子・水準の未使用、重複を検証する。
5. 接続先が設定され、書き込みが許可されていれば、ケース表をスプレッドシートに反映しチケットへリンクする。
   未設定ならCSVを保持し、不足を報告する。架空のフォルダIDや状態名を実在環境に使わない。

## 実施

`job env up` の撮影用環境とテスト実施環境を区別する。設計開始時にチケットが自動作成される場合は既存のものを使う。
job が done の後に見つかった不具合は新しい work で扱う。

product packのenvとlogin adapterで、許可された試験環境と架空のデータを準備する。
acceptance-runnerを独立したAstraワーカーとして起動し、完全な観点・期待値・URL・データ範囲を渡す。
各ケースを成功、失敗、対象外、実行不能に区別し、根拠を残す。実行不能を成功にしない。
失敗時はFactoryのfeedback手順で修正し、変更が影響するケースを再実行する。

## 完了

結果と未解決事項をユーザーに示し、許可されたチケット更新・QA依頼を行う。
結果をstdinで `factory/bin/job step <job> before-done done` に記録する。
修正でstepが無効化された場合は再実行する。省略をユーザーが指定した場合だけ、理由付きでskipする。
done_check、gate、レビューの条件を弱めない。
