# 成果物の書式（DD の構造・works テーブル・台帳・plan の節・spec-changes.md）

`<design_docs>` はパックの `ticket.design_docs`（SAMPLE は `notes/sample-product/design-docs`）。例は SAMPLE のもの。

## DD ディレクトリの構造

```
<design_docs>/<チケット>/
  README.md                    ← DD 全体の説明 + works テーブル
  spec-changes.md              ← 仕様の変更の記録（文書の一覧 + 変更ログ。spec-sync.py が見る。D1 で作る）
  <調査・設計成果物>.md          ← DD 共通（物理モデル・影響範囲の調査など。work をまたいで参照される）
  works/
    <work-slug>/               ← 作業単位 1 つ = 要件（画面要素・機能）1 つ = job 1 つ
      plan-<…>.md              ← plan（SAMPLE は plan-be.md・plan-fe-console.md・plan-fe-customer.md）
      open-questions.md        ← 未確定事項の台帳（D2 で作る。書式は下記）
      prototype/               ← D2-P を回したときだけ（擦り合わせの記録）
        <画面>.json            ← 操作マニュアルの手順書（プロトタイプのエージェントが書く）
        <画面>/                ← manual.md と手順ごとのスクリーンショット（manual.mjs で作る）
          <案>/ compare.json compare.html ← 案を並べたとき（案ごとの manual.md と、並べた比較。plan.md「案を並べる」）
      stakeholder/<画面>/      ← D2-S（manual-writer の動画付きの簡易マニュアル）
      manual/<名前>/           ← D6 の利用者向け操作マニュアル（本実装の画面）
      job/                     ← factory の job フォルダ（job create が作る。spec-v<N>・tasks・review・acceptance・questions ほか）
    <別の work-slug>/
```

- **`work-slug`** は要件の内容を表す kebab-case（例: `sample-option` / `sample-option-reservation`）。job は `<チケット>/<work-slug>`
- **DD 直下の調査・設計成果物は共通資産**。work 固有の plan だけ `works/<slug>/` に入れる

> 既存の DD（`works/` を切る前に作ったもの）は plan が DD 直下に平置きされている。過去の分は移さなくてよい。新しい work から `works/<slug>/` に乗せる

## works テーブルの書式（DD の README.md）

DD に属する work を一望するテーブル。job を作ったとき・PR が出たとき・状態が変わったときに更新する。

```markdown
## works（作業単位＝要件）

| work | 要件（実装する画面要素・機能） | 状態 | ブランチ / PR | 対象リポ |
|---|---|---|---|---|
| [sample-option](./works/sample-option/) | TODOの項目追加 | 設計中 | — | web-console |
| [sample-option-reservation](./works/sample-option-reservation/) | TODOの項目編集 | 設計中 | — | web-console |
```

- **状態**: `設計中` → `プロトタイプ`（D2-P）→ `ステークホルダー確認`（D2-S）→ job を作ったら factory の job のステージ（`building` … `human-review` → `done`）→ `テストチケット`（D6）→ `完了`
- **ブランチ**はパックの `design/branching.md`（無ければ `design/README.md`）の決まりで、plan のタスク分割に書いたもの

## 未確定事項の台帳（open-questions.md）

仕様が決めきれない点を、**AI が仮に決めたこと**と**人が決めたこと**に分けて記録する。置き場所は `works/<slug>/open-questions.md`（要件の段階は `<要件のチケット>/open-questions.md`）。設計セッションが D2 で下記の雛形から作る（未確定事項が無くても作っておく。factory が builder の問いを書き込むため）。

```markdown
# 未確定事項: <slug>

AI が仮に決めて先へ進んだ点と、人の判断の記録。`scripts/harness/open-questions.sh` が「仮決定」の行を数える。

- 書くのは: 仕様（plan・Figma・API 契約）から決められず、AI が仮に決めて進めた点
- 書かないのは: コードや既存の仕様を調べれば分かること（調べて決める）、plan に書いてあること
- ID の接頭辞（並行で書いても重ならないように書き手で分ける）: `P` 設計セッション（plan）/ `Q` factory の builder の問い（`job ask` が起票。答えは `job answer`）/ `MEMBER`・`CS` などプロトタイプのエージェント（D2-P）/ `SH` ステークホルダーのフィードバック（D2-S。問いに誰の指摘かを書く）/ `PM` pdm-agent（R。要件のチケットの台帳）
- 状態: `仮決定`（人の判断待ち）→ `確定`（人が決めた。仮決定どおりでも変えても）/ `取り下げ`（論点ではなくなった）
- エージェントは行を追加するだけ。状態を `確定` / `取り下げ` にするのは、人の判断を受けた設計セッションだけ（`Q-n` は `job answer` が変える）
- 1 行に収める（セルの中で改行しない、`|` を使わない）。長い経緯は表の下の「メモ」に ID 付きで書く

| ID | 問い | 仮決定 | 根拠 | 状態 | 決定 |
|---|---|---|---|---|---|

## メモ
```

記入例:

```markdown
| Q-1 | TODOの表示順を作成順にするか | 作成順 | プロトタイプの例 | 仮決定 | |
| MEMBER-1 | 空のリストの表示文言をどうするか | 「項目はありません」 | プロトタイプの例 | 仮決定 | |
```

- **「問い」は人が答えられる形で書く**（「〜でよいか」「A と B のどちらか」）。何を決めてほしいのかが読み取れないと、人が全文を読み直すことになる
- **「根拠」には仮決定の理由と出どころ**（plan の節・ファイル・Figma など）を書く

## 受け入れ条件（plan に書く）

plan の受け入れ条件に ID を振る。factory の gate が、builder のテスト対応表（`Trace AC` のリポ）と受け入れ観点を、この ID で照合する。**テストコードには AC の ID を書かない**（ワークスペースにしかない ID がチームのリポに残るため。[comment-guideline.md](../../../rules/references/comment-guideline.md)「ローカルラベルを書かない」）。対応は plan 側の表に持たせる。

```markdown
## 受け入れ条件

| AC | 受け入れ条件 |
|---|---|
| AC-1 | TODOを追加すると、TODO一覧に新しい項目が表示される |
| AC-2 | 空文字を入力してもTODOが増えない |
| AC-3 | 閲覧権限のみの MEMBER が オプション値を更新すると 403 になる |
```

- 1 行 = 外から確かめられる振る舞い 1 つ（「〜すると〜になる」）。実装手段（クラス名・関数名）は書かない
- ID は plan ごとに `AC-1` から振る（plan をまたいで同じ番号があってもよい。照合は plan ごと。タスク分割の AC 列は、そのタスクの plan の AC を指す）
- 後から足すときは末尾に続き番号で足し、既存の番号を振り直さない（対応表と観点が参照しているため）

## 外部前提の確認（plan に書く）

plan が当てにする既存の事実を、確かめた場所つきで書く。`scripts/harness/premise-check.py` が、節の有無と確かめた場所の形を見る。

```markdown
## 外部前提の確認

| 前提 | 確かめた場所 | 結果 |
|---|---|---|
| 入力値の上限 | src/todo.ts:1 | ローカルの仕様で確認する |
| 既存の型 | src/types.ts:1 | 実装前に確認する |
| チケットの必須項目 | https://tickets.example.com/metadata | 利用先のスキーマで確認する |
```

- 確かめた場所には、次のどれかを 1 つ以上書く: `file:line`・コミット（7 桁以上）・`#PR`・URL・バッククォートで囲んだ実行コマンド
  - コードは master か統合ブランチの最新で見る
  - 採番は未マージの PR も見る
- セルに `|` を書かない（表が崩れる）。コマンドに `|` が要るなら、表の下に書いて、セルにはその見出しを書く
- 外部前提が無い work は、前提の列に `なし`、確かめた場所の列に理由を書いた 1 行にする

## リスク・影響面・API 項目・タスク分割（plan に書く）

`factory/bin/job create`（設計ゲート）が読む節。書き方は [handoff.md](handoff.md)「1. job を渡す」。テスト対応表は plan ではなく builder が build.md に書く（`factory-builder` の定義）。

## 種別と、種別ごとの節（plan に書く）

`## 種別` は `feature` / `bugfix` / `refactor` のどれか 1 語（無ければ feature）。job の plan はすべて同じ種別にする（混ざるなら work を分ける）。種別ごとの投資（受け入れテスト・回帰のテストの範囲・レビュー・approver・周回）は `factory/config.json` の `kinds` が決める（設計: `notes/harness/design-docs/factory/task-kinds.md`）。設計ゲートは種別ごとに次の節を確かめる。

### 軽い道（任意。どの種別でも）

```markdown
## 道

light
```

人が選んだときだけ書く。無ければ `standard`（今の道）。job の plan はすべて同じにする。条件は SKILL.md「タスクの種別を決める」の軽い道。

### bugfix の plan

```markdown
## 種別

bugfix

## 不具合

- チケット: BUG-1234
- 再現手順: 1. … 2. … 3. …
- 期待: …
- 実際: …
- 原因（見立て）: `apps/foo/services.py:120` で … （確かめた場所を書く）
- 画面で再現: はい   ← はいなら、再現手順と周りを画面の受け入れテストで流す（FE のタスクがあるとき）

## 受け入れ条件

| AC | 受け入れ条件 |
|---|---|
| AC-1 | <直った状態を外から確かめられる形で。1〜数件> |

## 回帰の範囲

| 振る舞い | 守るテスト |
|---|---|
| <直した所の周りで、変わってはいけない振る舞い> | `apps/foo/tests/test_bar.py` |

E2E: tests/sample-product/xxx.spec.ts, tests/sample-product/yyy.spec.ts   ← 修正が触る機能のシナリオだけ（下記）。関係するものが無ければ `E2E: なし`
```

- **E2E の行**（パックに regression-e2e アダプタがあるときに要る。SAMPLE は sample-product-playwright）: 修正が触る機能（変える画面・API・処理を通るシナリオ）だけを、`sample-e2e-scenario` の影響調査（読むだけ）で選ぶ。全シナリオは流さない。バッチだけ・文言だけなど、関係するシナリオが無い修正は `E2E: なし`。パスはシナリオのリポのルートから。設計ゲートがシナリオの有無を確かめる
- シナリオごとに、修正のどこを通るかを表の下に 1 行ずつ書く（人とレビュアーが選び方を確かめられるように）

### refactor の plan

```markdown
## 種別

refactor

## 不変条件

- <変えない振る舞い・公開 IF（関数・API のシグネチャ、レスポンスの形、クエリの数、トランザクションの境目 等）>

## 回帰の範囲

| 振る舞い | 守るテスト |
|---|---|
| <不変条件の 1 つ> | `apps/foo/tests/test_bar.py::BarTest` |
| <守るテストが今無い振る舞い> | task: be-characterize（特性テストを足すタスク） |
```

- `## 受け入れ条件` は要らない（タスク分割の AC の列は `—`）
- **守るテストが空の行は設計ゲートが拒否する**。今のテストで守れない振る舞いは、特性テスト（今の振る舞いをそのまま固定するテスト）を足すタスクを作り、`task: <id>` と書く。そのタスクは同じリポのほかのタスクの依存の先頭に置く（ゲートが確かめる）
- refactor は E2E を流さない。統合の gate がリポ全体のテストを流し、タスクの gate が起点でも同じテストが通ることと、既存のテストを変えていないことを確かめる

## 仕様の変更の記録（spec-changes.md。DD 直下。D1 で作る）

仕様が変わるたびに 1 行を足し、関係する文書ごとに反映を消し込む。`scripts/harness/spec-sync.py` は、「未」か空欄が残っていれば NG を返す（→ [plan.md](plan.md)「仕様が変わったとき」）。factory の `job answer` も行を足し、`job advance done` は「未」が残ると拒否する。

```markdown
# 仕様の変更: TASK-XXXX

## 文書

| 文書 | 場所 |
|---|---|
| PRD | <Confluence の URL> |
| SRS | <Confluence の URL> |
| DD | <Confluence の URL> |
| Jira | TASK-XXXX と各サブタスク・エピック |
| PR | BE #… / FE #…（説明とチケットの欄） |
| マニュアル | <Artifact の URL>（D2-S の簡易版・利用者向け） |
| plan | works/<slug>/plan-*.md・open-questions.md |

## 変更ログ

| 日付 | 変更 | 根拠 | PRD | SRS | DD | Jira | PR | マニュアル | plan |
|---|---|---|---|---|---|---|---|---|---|
| 2000-01-01 | TODOの入力上限を決めた | 合意した仕様 | 不要 | 済 | 済 | 不要 | 不要 | 不要 | 済 |
| 2000-01-01 | 空リストの文言を変更 | 合意した仕様 | 不要 | 済 | 済 | 不要 | 未 | 不要 | 済 |
```

- 文書の列の値は `済` / `不要` / `未` で始める
  - 後ろに版や番号・理由を足してよい（`済 v29`・`不要（記述なし）`）
  - 空欄は `未` と同じに扱う
- 文書の一覧に無い文書が出てきたら、一覧と列の両方に足す
- 1 行に収める。経緯が長くなるなら、表の下に「メモ」の節を作って書く
