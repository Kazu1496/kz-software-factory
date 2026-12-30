# D6: PR のあと（テストチケット・操作マニュアル・E2E シナリオ・振り返り）

順番は [handoff.md](handoff.md)「5. PR を見る」。テストチケットと操作マニュアルは統合ブランチの画面を使うので **done の前**（human-review の間）、E2E と work を閉じるのは **done のあと**。

# done の前（human-review の間）

## パックの工程の skill（before-done。SAMPLE・sample-secondary はテストチケット → feature 環境）

done の前に回すことはプロダクトで違うので、パックが `product.json` の `steps.before-done` に呼ぶ skill を宣言する（無いパックは飛ばす。並べたら順に回す）。何を呼ぶかは `factory/bin/job next <job>` の `wait step before-done` の行か `job status` に出る（SAMPLE・sample-secondary は `/sample-test-ticket <job>` → `/sample-feature-env <job>`。2 つ目からは `job step ... --skill <skill>` で記録する）。

- その skill を **このセッションで** 回す（人とのやり取りがあるので factory には回させない）。手順・入出力は skill に書いてある
- skill は最初に `factory/bin/job step <job> before-done start`、最後に `... done`（結果の要約を stdin）で記録する。記録が無いと `job advance <job> done` が拒否する。人が飛ばすと決めたら `... skip`（理由を stdin）
- skill の中で `job feedback` で作り直したら、記録は効かなくなる（流し直し待ち）。human-review に戻ったら流し直して記録し直す

## 操作マニュアル

利用者向けの操作マニュアルが要るかを人に聞く。作るなら `manual-writer` を本実装の画面で起動する（`job env up` の画面と、`acceptance/round-*/env.md` のログイン。出力先 `works/<slug>/manual/`）。公開は Artifact で、仕様が変わったら spec-changes.md の「マニュアル」の列で撮り直しを追う。

# done のあと

## done のあとに不具合が出たら

🔴 設計セッションでアプリのリポのコードを直さない（小さな直しでも。gate もレビューも通らない）。`job feedback` は done の job を拒否する。

1. 不具合のチケットを起票する（QA が起票していれば、それを使う）
2. `/factory-design <不具合のチケット> --kind bugfix` で plan を書く。plan の起点は、元の PR がマージ前なら元のブランチ（`origin/<元のブランチ> #<PR>`）、マージ済みなら通常の起点。元のブランチに直接コミットせず、不具合のチケットのブランチから PR を分ける
3. 設計ゲート（`factory/bin/job create`）を通し、別のセッションの `/factory run` で直す
4. PR が出たら、該当するテストケースを流し直して結果を記入する

## チケットのステータス（レビュー・マージのあと）

done のあと、PR がほかの人のレビューで Approve された・マージされたら、チケットのステータスもパックの対応表に沿って進める（SAMPLE はサブタスクを WAITING MERGE → 完了。案件は Waiting Review から先を人が動かす）。人の OK だけでは先へ進めない。張っている `job watch` が、done の job の PR を gh で見て `<job> TICKETS（…）: <チケット> → <行き先>` で知らせる（`factory/bin/job ticket-status`。job を省くと全 job でも拾える）。届いたら、`.claude/skills/factory/SKILL.md`「チケットのステータス」の手順で進めて `--synced` で記録する。

## E2E のリグレッションシナリオ

パックの `design/e2e.md` があれば、その手順でシナリオの追加・変更が要るかを確かめる（SAMPLE は sample-product-playwright）。要らないと人と合意したら、理由を DD の README に残す。

## work を閉じる

- `factory/bin/job ticket-status <job>` に未反映が無い（マージ前に閉じるなら、Approve・マージのあとに流す、と人に伝える）
- before-done の skill の記録（`job/steps/before-done.md`、2 つ目からは `before-done.<skill>.md`）が全部 done か skip（SAMPLE・sample-secondary はテストチケットがレビュー待ち以降と、feature 環境が立ったこと。skip なら理由をまとめに書く）
- 🔴 `scripts/harness/spec-sync.py <DD>/spec-changes.md` が 0（「未」が残っていない）
- 🔴 `scripts/harness/open-questions.sh works/<slug>/open-questions.md` が 0（`仮決定` が残っていない）。`確定` のうち次の work でも効く判断（業務ルール・表示の方針）は、`domain/` か ADR の候補としてまとめに挙げる
- プロトタイプの worktree とブランチを消す（D2-P を回した work。パックの `design/prototype.md` の片付け）
- DD 直下の works テーブルを更新する（状態・ブランチ・PR）
- 人にまとめを渡す: 実装の内容（PR）・受け入れテストとテストチケットの結果・未解決の点・コストの目安（`factory/bin/job cost`。ステップ・エージェントごとの内訳と作り直しの割合は `factory/bin/insights costs --job <チケット>/<slug>`）。施策の効果として数字を言う・コストチューニングの台帳に書くときは、`notes/harness/measurement.md`（測る前に書くこと・7 問・4 つの結論）を通す
- **コストの記録**: `notes/harness/design-docs/cost-tuning/log.md` に、この job のリスク・種別・タスク数と、エージェント × モデルごとの金額を追記する（同じ条件の以前の job と並べる）。台帳（同じフォルダの `README.md`）で「未計測」の施策に当たる job（作り直しがあった・approver が動いた等）なら、効果を台帳に転記し、確かめられた知見を「知見」に足す
- glossary に無い用語が出てきたら `notes/<プロダクト>/glossary-backlog.md` に 1 行足す
- **学びを知識に書き出す**: `design-docs/` はコミットされない。次の work でも効くもの（コードで裏を取った業務ルール・既存機能の仕様と背景・ハマりどころ）を、確信があれば `notes/<プロダクト>/domain/`・`architecture/`（状態マーカーと最終確認日）、推測を含むなら `investigations/` に短く書く。plan や台帳は写さない
- **振り返り**: `factory-improve` スキルで回す。`factory/bin/insights --job <チケット>/<slug>` で人の介入（工程ごとの数・人待ちの時間）を読み、`findings` の改善の種と、この work で起きた逸脱・手戻り・人の訂正（job の記録と会話から拾う）を、1 件ずつ指示（スキル・エージェント定義・ルール）かセンサー（スクリプト・hook）で塞ぐかを決めて、GitHub Issues に書く（`scripts/harness/factory-issue.py upsert`。同じ種類は同じ fp にまとまり、2 回目は `recurring`。**2 回目はセンサーを優先する**）。このリポの中で直せて塞ぎ方を書き切れたものは `auto-pr` を付け、Actions に改善 PR を作らせる。書いた Issue を人に見せる。開発のルールとして残すものは `rules/`（プロダクトを問わない）か `products/<名前>/rules/` に足す
- 残りの work があれば D2 に戻る
