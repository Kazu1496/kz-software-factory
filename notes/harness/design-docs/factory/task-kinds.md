# タスク種別（feature / bugfix / refactor）

[README](README.md) に戻る


## 背景・目的

今の factory は、どの job も feature の作り方で回る。AC を丁寧に起こし、実装を見ない受け入れ観点を作り、画面で受け入れテストを流し、リスクと影響面でレビュアーを振り分ける。

バグ修正とリファクタリングでは、この投資の置き場所がずれる。

| | 主なリスク | 今の factory で厚い所 | 本当に厚くしたい所 |
|---|---|---|---|
| feature | 要件どおりに作れていない | 受け入れ観点（AC の網羅） | 同じ |
| bugfix | 直っていない・周りを壊す | 受け入れ観点 | 再現テスト・影響範囲の回帰 |
| refactor | 振る舞いが変わる | 受け入れ観点（AC が無いので書けない） | 変更前後で同じテストが通ること・広い回帰 |

job に**種別**を持たせ、実装・verification（作ったものが正しいか: gate・テスト・レビュー）・validation（作るべきものを作ったか: 受け入れ）にかける投資を、種別ごとのプロファイルで決める。

## 概要

```
/factory-design BUG-123 --kind bugfix   ← 設計の入口で種別を決める（チケットから推定し人が確定）
        │ plan の「## 種別」に書く。種別ごとに必須の節が変わる
        ▼
factory/bin/job create （設計ゲート）── 種別のプロファイルで検査し、job.json に kind を固定
        ▼
/factory run BUG-123/<slug>  ── job next がプロファイルを見て、工程の有無・回帰の範囲・レビュアーを決める
```

- 種別は**設計ゲートで固定**する（`/factory run` では変えない）。種別で設計ゲートの必須の節が変わるので、実装の途中で変えると、通っていない設計で走ることになるため
- 既定は `feature`（今の振る舞いのまま。プロファイルが無い job も feature として読む）
- プロファイルは `factory/config.json` の `kinds`（プロダクトを問わない既定）に置き、パックの `product.json` の `kinds` で上書きできる（回帰テストの流し方など、リポに依存する所）

## 種別ごとのプロファイル

| 段 | 項目 | feature | bugfix | refactor |
|---|---|---|---|---|
| 設計ゲート | 必須の節 | 今と同じ | `## 不具合`（再現手順・期待・実際・原因）・`## 回帰の範囲`。AC は「直った状態」を 1〜数件 | `## 不変条件`（変えない振る舞い・公開 IF）・`## 回帰の範囲`。AC は不要 |
| | 守るテストが無い所 | — | — | `## 回帰の範囲` で守るテストが無い振る舞いは、特性テスト（今の振る舞いを固定するテスト）を足すタスクを依存の先頭に置く。無ければ設計ゲートが拒否 |
| 実装 | テスト先行 | `red_first`（パックのリポの設定） | **必須**: 再現テストが起点で落ち、修正後に通る | なし（代わりに下の「テストを変えない」） |
| | AC とテストの対応 | `trace_ac` | `trace_ac`（AC が少ないので軽い） | なし |
| | テストを変えない | — | — | 既存テストの変更・削除は FAIL（build.md の `## テストの変更` に理由があるものだけ通す） |
| verification | タスクの gate のテスト | `related`（足した・変えたテスト） | `affected` | `affected` |
| | 統合の gate のテスト | `related` | `affected` | `full` |
| | 起点との比較 | — | 再現テストが起点で FAIL | 同じテストが起点と HEAD の両方で PASS・テスト数が減っていない |
| | コードのレビュー | リスクで振り分け | 原因に当たっているか・再発・影響範囲 | 振る舞いが変わっていないか |
| | security・ux レビュー | 影響面で | 影響面で | security だけ影響面で。ux はなし |
| validation | 受け入れ観点（実装を見ない） | factory-accept-design で作る | 作らない。plan の再現手順を観点に写す（スクリプト） | 作らない |
| | 受け入れテスト（画面） | FE があれば全 AC | FE があり、再現手順が画面のときだけ。再現手順＋周りの数点 | なし |
| | E2E のリグレッションシナリオ | なし（シナリオは D6 で足す） | 修正が触る機能のシナリオだけを流す（`## 回帰の範囲` の `E2E:`。関係するものが無ければ `なし`） | なし（単体・結合テストの `full` と起点との比較で守る） |
| | approver | あり | risk が high のときだけ | risk が high のときだけ |
| 完了前 | テストチケット（before-done） | あり | あり | あり（全種別で今と同じ） |
| 周回 | `max_rounds` | 3 | 3 | 2 |

テストの範囲の語:

| 範囲 | 中身 | 決める所 |
|---|---|---|
| `related` | 今と同じ。build.md のテスト対応表に載せたテスト | factory |
| `affected` | 変えたファイルに関係するテスト（BE: 変えた Django app のテスト全部、FE: 変えたファイルを import する spec） | パックの checks スクリプト（`FACTORY_TEST_SCOPE` で渡す） |
| `full` | リポ全体（CI 相当）。時間がかかるので統合の gate で 1 回だけ | パックの checks スクリプト |

## E2E のリグレッション（bugfix だけ）

- **関係する機能に限る**: 全シナリオは流さない。設計セッションで、sample-e2e-scenario の影響調査（読むだけ）を使い、修正が触る機能（変える画面・API・処理を通るシナリオ）だけを選んで、plan の `## 回帰の範囲` に `E2E:` として書く。関係するシナリオが無い修正（バッチだけ・文言だけ等）は `E2E: なし` と書き、流さない。factory はシナリオを選ばない
- **選んだ理由も書く**: シナリオごとに、修正のどこを通るかを 1 行。設計ゲートは `E2E:` の行があること（`なし` を含む）と、シナリオがリポにあることを確かめる
- **流す所**: accepting の中。統合ブランチを env アダプタで起動したまま、受け入れテスト（あれば）のあとに、パックのアダプタ `adapters/regression-e2e.sh <env.md> <シナリオ>...` で流す。結果は `acceptance/round-N/regression.md`（1 行目 `REGRESS: PASS|FAIL`）
- **FE の無い job も起動する**: BE だけの bugfix でも、E2E があれば accepting に入る（FE は `accept.be_base` と同じ考え方で、パックの既定の起点から切る）
- **NG のとき**: アダプタが落ちたシナリオを 1 回だけ流し直す（不安定さを吸収する）。それでも落ちたら needs-human にして、落ちたシナリオを人に見せる。作り直すか、既存の不具合・不安定なシナリオとして回帰の範囲から外すかは人が決める（自動で rework に回さない。シナリオから担当のタスクを割り出せず、起点と比べるには画面をもう 1 つ起動する必要があるため）
- **アカウント**: E2E のテスト専用アカウント（パックの設定）だけを使う

## 変えるもの

| 場所 | 変更 |
|---|---|
| `factory/config.json` | `kinds.<種別>` にプロファイル（上の表の項目）。`routing`・`max_rounds`・`approver_enabled` は種別のプロファイルで上書きできる形に |
| `products/<名前>/product.json` | `ticket.pattern` に bugfix のチケット（SAMPLE は `BUG-\d+`）を足す。`kinds` で上書き（回帰の流し方・before-done の工程を飛ばす種別など） |
| `products/<名前>/checks/*.sh` | `FACTORY_TEST_SCOPE=related|affected|full`・`FACTORY_SKIP_LINT`・`FACTORY_CHANGED_FILES` を受けて、テストの範囲を決める。対応したリポはパックで `scoped_tests: true`（起点との比較はこのリポだけ。SAMPLE・sample-secondary は BE。FE のチェックは lint・型だけなので範囲を選べない） |
| `products/<名前>/adapters/regression-e2e.sh` | 起動した画面に対して、指定の E2E シナリオを流す（SAMPLE は sample-product-playwright。sample-secondary は E2E が無いので置かない＝流さない） |
| `factory-review-code` | 種別ごとに重く見ることの表（ヘッダーの `Kind`）。パックは任意で `review/code-<種別>.md` を足せる（あれば `Kind viewpoints` で渡る） |
| `factory/bin/job` | `create` が `## 種別` を読んで kind を固定し、種別の必須の節を検査。`next`・`advance` が工程の有無（design-accept・accepting・approving）をプロファイルで決める。`brief` のヘッダーに `Kind:`・`Test scope:` を足す。`status`・`cost` に種別を出す |
| `factory/lib/kinds.py` | プロファイルの既定と重ね方（job と gate が同じものを読む） |
| `factory/bin/gate` | 再現テストの起点での FAIL、refactor のテストを変えない検査と起点との比較、テストの範囲の受け渡し |
| `factory-builder` | 種別ごとの進め方（bugfix は再現テスト → 原因 → 修正、refactor は小さなコミットで常に緑） |
| `factory-design`（plan.md・templates.md） | `--kind` の受け取り、チケットからの推定（BUG → bugfix）、種別ごとの plan のひな形。bugfix・refactor は R 工程とプロトタイプを飛ばす |
| ダッシュボード | job のカードに種別 |

## 決めたこと（架空の例。利用先で確認する）

| 論点 | 決定 | 理由 |
|---|---|---|
| 種別をどこで指定するか | 設計の入口（`/factory-design --kind`）で決め、plan の `## 種別` に書き、設計ゲートで固定。`/factory run` では変えない | 種別で設計ゲートの必須の節が変わる。実行時に変えると、通っていない設計で走る |
| bugfix の受け入れテスト | 再現手順が画面のときだけ、再現手順＋周り数点を runner で流す | 不具合の多くは画面の見え方で報告される。直ったことを報告と同じ手段で確かめる |
| refactor で守るテストが無い所 | 特性テストを足すタスクを依存の先頭に入れる。無ければ設計ゲートが拒否 | 守るテストが無いと、`full` を流しても何も守れない |
| テストチケット（before-done） | 全種別で回す（refactor も） | QA の確認は種別を問わない |
| E2E のリグレッションシナリオ | bugfix だけ、修正が触る機能のシナリオに限って流す（無ければ流さない）。refactor は流さない（上の「E2E のリグレッション」） | bugfix は直した所の周りの画面をまたぐ壊れ方を拾う。refactor は振る舞いを変えないので、単体・結合テストの `full` と起点との比較で足りる |
| 種別をまたぐ job（バグ修正のついでのリファクタ） | 1 job = 1 種別。混ざるなら work を分ける | プロファイルが 1 つに決まらないと、どの投資を薄くしたかが分からない |

## 論点（残り）

| 論点 | 案 | 判断軸 |
|---|---|---|
| E2E の不安定なシナリオ | 起点でも落ちるものは needs-human にして作り直しに回さない（上記）。何度も出るシナリオは記録し、`## 回帰の範囲` から外すかを設計セッションで決める | 不安定なシナリオで rework が回ると、周回の予算を食いつぶす |
| E2E の時間と枠 | `env_slots` を受け入れテストと共有。関係する機能に限るので数は少ない想定だが、念のため 1 job あたりの上限（config）を設けるか | 他の job の受け入れテストを長く待たせない |

## 効果を測る

`job cost` と計測に種別を足し、種別ごとに「コスト・周回・人の指摘の数」を並べる。プロファイルの数字（テストの範囲・レビュアーのモデル・周回）は、この結果を見て `config.json` だけで調整する。

## 作る順番

1. `kind` の器（config のプロファイル・`job create` の `## 種別`・`job.json`・`brief`・`status`）。feature は今と同じ振る舞いのまま（既存テストが通る）
2. 工程の有無（design-accept・accepting・approving をプロファイルで飛ばす）と、レビュアー・周回の上書き
3. gate: テストの範囲の受け渡し（SAMPLE の checks に `affected`・`full`）、bugfix の再現テスト、refactor のテストを変えない検査と起点との比較
4. bugfix の E2E のリグレッション（SAMPLE の `regression-e2e.sh`、`E2E:` の検査、accepting での実行、起点との比較、BE だけの job の起動）
5. builder・レビュー観点・factory-design のひな形（`## 回帰の範囲` の `E2E:`、特性テストのタスク）
6. ダッシュボード・コストの種別ごとの集計
