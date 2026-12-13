# パイプライン（ステージ・遷移・並列・ゲート）

[README](README.md) に戻る

## 単位

- **job** = work 1 つ。`notes/sample-product/design-docs/TASK-XXXX/works/<slug>/job/` に状態を置く
- **task** = job の中の実装の単位。**1 リポ・1 ブランチ・1 PR（= Jira のサブタスク）**にそろえる。担当パス・依存タスク・担当 AC を持つ
- タスクの切り方は**設計セッションで人と決める**（plan の `## タスク分割`）。factory は分けない

## 設計ゲート（設計 OK → job を作る）

`bin/job create TASK-XXXX <slug>` は、次が揃わなければ拒否する。

| 条件 | 確かめ方 |
|---|---|
| plan に `## 受け入れ条件`（AC-n）がある | `trace-ac.py` |
| FE があれば `## API 契約` がある（FE連携メモを前倒しで書く） | 見出しの有無 |
| `## タスク分割` の表がある（id・リポ・種別・担当パス・依存・AC） | 書式の検証 |
| タスクの担当パスが重ならない。共有ファイル（マイグレーション・`urls.py`・enum・ルーティング・i18n）は 1 タスクだけが持つ | パターンの重なりを検査 |
| 依存が循環していない | DAG の検査 |
| plan の外部前提に確かめた場所がある・採番が取られていない | `premise-check.py`・`taken-ids.sh` |
| 人の判断待ちの問い（設計段階の `open-questions.md` の OPEN）が無い | `open-questions.sh` |

作成時に plan を `spec-v1.md` として写し、版を固定する。以後、答えで spec が変わるたびに版を上げる（[protocol.md](protocol.md)）。

## job のステージ

```
building ─▶ integrating ─▶ accepting ─▶ reviewing ─▶ approving ─▶ human-review ─▶ done
   ▲              │              │             │             │              │
   └──────────────┴──NG / CHANGES / 食い違い───┴─────────────┘◀─ feedback ──┘
任意のステージ ─▶ needs-human（周回の上限・BLOCKED・スクリプトの拒否が 2 回）
```

| ステージ | やること | 次へ進む条件（`bin/job advance` が確かめる） |
|---|---|---|
| building | タスクの DAG を並列に回す（下記） | 全タスクが `done` |
| integrating | ローカルの統合 worktree に、依存順にタスクのブランチを取り込む（`stack-sync.sh` の仕組み。push しない） | 衝突なし・integration gate が PASS |
| accepting | `wt.sh up` で統合 worktree を起動し、acceptance-runner が観点を流す。FE だけの job は、plan の `## 受け入れテストの BE`（無ければパックの `accept.be_base`）から統合ブランチと同じ名前の BE の worktree を切って一緒に起動する。観点は job の開始時に acceptance-designer が spec だけから作っておく | 全観点 OK。NG は AC → タスクの対応で該当タスクを `rework` に戻す |
| reviewing | ルーティングされたレビュアーを並列に起動し、全員を待つ | 全員 PASS。CHANGES は指摘のファイル → 担当タスクで戻す |
| approving | approver が全ファイルを読んで判断 | APPROVE。ESCALATE は設計セッションに問いとして上げる |
| human-review | 各タスクの PR を出し（依存があるものだけ積む）、`pr-review` で人が見る | 人が OK。指摘は `bin/job feedback` で building に戻す（周回の予算は戻す）。ページからの投稿は `bin/job take-review` が種類（Approve → OK / Request changes → 直す / Comment → ページで選んだ「このあと」）で分け、直すものは原文を feedback に。OK は記録だけで、done は人が決める |
| done | works テーブルを更新。W4.8（テストチケット）・W5（E2E・振り返り）は当面 旧フロー のまま人と行う | — |

周回の上限（`config.json` の `max_rounds`、初期値 3）は、job 全体で数える。上限を超えたら needs-human にして設計セッションに上げる。

人の PR レビューの行コメント（セルフレビュー）は、`bin/job feedback <job> --from-review <PR の URL> [<review id>]` で GitHub から取り、コメントの ID を job.json の `review_threads` に結び付ける。builder は build.md の「## 指摘への対応」にコメントごとの 対応 / 見送り を体言止めの箇条書きで書き（揃うまで `task gate` が拒否）、作り直した分を push したとき（`advance human-review`・`resolve`）に factory が各スレッドへ返信する。返信済みは `review_threads` に残して二重に返信しない。見送りで別のチケット（パックの `ticket.defer_patterns`）に回したものだけ、返信のあとに `resolveReviewThread` でスレッドを resolve し、resolve 済みも残す。それ以外の resolve は人が決める。dry・練習の job は `tasks/<task>/replies.md` に写し（resolve するものはその旨）を書くだけ。

## task のステージ

```
queued ─▶ build ─▶ gate ─PASS─▶ done
            ▲        │FAIL
            └────────┘（上限まで）
done ─▶ rework（受け入れ NG・レビュー指摘・答えとの食い違い）─▶ build
```

- `queued` から `build` へは、依存タスクが全部 `done` かつ並列の枠が空いているときだけ（`bin/job queue` が出す）
- **FE タスクは BE タスクを待たない**。設計ゲートで API 項目が決まっているので、`wt.sh up --mock`（W2-P の仕組み）のモック BE で作る。実 BE との突き合わせは integrating と accepting で行う
- builder の中で Red → Green を守る。ただし人の承認は挟まない。テストだけのコミットを先に作り、task gate が「テストのコミットが実装より先にある」「AC ごとにテストがある（`trace-ac.py tests`）」を確かめる

## task gate

main 側（ワークスペース）のチェックを、タスクの worktree で流す。

| 検査 | 中身 |
|---|---|
| リポのチェック | `products/<名前>/checks/<repo>.sh`。lint・型・**変更に関係するテストだけ**。`--fix` などの書き換えは禁止 |
| 担当パス | 担当パスの外のファイルを変えていたら FAIL |
| 保護パス | `factory/` 自身・チェック・CI 設定 |
| テスト | AC ごとのテストがある、Red が先（上記） |
| spec の版 | タスクが作った版より新しい答えがあり、その答えが自分の仮決定と食い違うなら FAIL（rework） |
| コミット | 作業ツリーがきれい。secret は gitleaks |

結果は `tasks/<id>/round-N/checks.md`（1 行目 `GATE: PASS|FAIL`）。

## 並列と資源

| 資源 | 上限（`config.json`） | 扱い |
|---|---|---|
| 同時に build するタスク | `task_concurrency`: 3 | 依存の無いものから |
| 画面を起動する環境（`wt.sh up`） | `env_slots`: 2 | `bin/job` が枠を貸し出す。FE builder の画面確認と accepting が使う |
| テスト DB | タスクごと | `sample_<TASK>_<task>` |
| Playwright のテスト用アカウント | job ごと | タスク間で共有しない |
| 同時に動かす job | `job_concurrency`: 1 から始める | 慣れたら 2 |

## ルーティング（レビュアーとモデル）

plan の `## リスク`（low / medium / high）と影響面で決める。SAMPLE はお金と項目の領域が多いので、既定は medium にする。

| | コード（sample-review） | セキュリティ | UX・UI |
|---|---|---|---|
| low | sonnet | | |
| medium / high | opus | | |
| 影響面 `money`（請求・精算・仕訳・決済） | | opus（お金の計算・冪等性・権限） | |
| 影響面 `auth`・`pii` | | opus | |
| 影響面 `ui` | | | sonnet（acceptance-runner の結果を材料に） |

builder は opus、approver は opus。表は `config.json` にあり、プロンプトを触らずに変えられる。

## タスク種別

job は種別（feature / bugfix / refactor。plan の `## 種別`、設計ゲートで固定）を持ち、設計ゲートの必須の節・テスト先行と AC の照合・gate のテストの範囲と起点との比較・受け入れテストと回帰の E2E の有無・レビュアー・approver・周回の上限が、種別のプロファイル（`config.json` の `kinds`）で変わる。詳細は [task-kinds.md](task-kinds.md)。
