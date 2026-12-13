# プロダクトパック

factory（`factory/` と `.claude/skills/factory*`）は、特定のプロダクトを前提にしない汎用のエンジン。プロダクトごとの決まりは、ここに `products/<名前>/` として置く。job はチケットの形（`ticket.pattern`）からパックを選ぶ。

新しいプロダクトは、エンジンを変えずにパックを足すだけで扱える。今登録しているのは `sample-product` と、それを継承する `sample-secondary`。どちらも、パックの書き方の例として読める（画面の起動の仕組みがあるパック・無いパック）。

## 新しいプロダクトを足すとき

1. `products/<名前>/product.json` を書く（下の項目）。`ticket.pattern` はほかのパックと重なってよい（同じボードのチケットで複数のプロダクトを扱う。そのときは `job create --product` で決める）
2. リポごとに `checks/<リポ>.sh`（gate が流す lint・型・絞ったテスト）と、要れば `playbooks/<リポ>.md`・`rules/`・`review/`・`design/` を置く。近いプロダクトがあれば `extends` で継承し、違うところだけ書く
3. アダプタは、あるものだけ宣言する（env が無ければ受け入れテストを飛ばし、testdb が無ければテスト DB を用意しない）
   - env を宣言したら、受け入れの検証の手順と機能マップ（`acceptance/`）も作り、1 回通してから渡す（作り方と書式は [acceptance-map.md](acceptance-map.md)）
4. `factory/tests/run.sh` を流す（本物のパックの書式・checks の有無・repo_rules の glob を確かめるテストがある）
5. 練習の job（`job create <チケット>/<slug> --practice`）で、PR の手前まで通るかを確かめる

設計: `notes/harness/design-docs/factory/generalization.md`

## 中身

```
products/<名前>/
├── product.json      下の項目
├── rules/*.md        プロダクト単位のルール（1 ルール 1 ファイル。書式は rules/README.md）
├── playbooks/<リポ>.md  builder がそのリポで読む勘所（リポの CLAUDE.md の写しは置かない）
├── review/<kind>.md  レビューの観点のプロダクト固有の部分（code・security・ux・comments、approver は approve。adversarial は無ければ security を読む）
├── checks/<リポ>.sh  task gate・integration gate が worktree で流すチェック（lint・型・絞ったテスト）
├── setup/<リポ>.sh   worktree を切ったあとの準備（任意。repos.<リポ>.setup で宣言する）
├── design/           設計セッション（factory-design）が読むプロダクトの決まり
├── acceptance/       受け入れテストの検証の手順（README.md）と機能マップ（features/）。env があるパックだけ。継承しない（acceptance-map.md）
└── adapters/         無いものは宣言しない（その工程を飛ばす）
    ├── env.sh        受け入れテストの画面を起動・停止する
    ├── login.sh      ログイン URL をファイルに書く
    └── testdb.sh     タスク専用のテスト DB を用意する
```

## product.json

| 項目 | 意味 |
|---|---|
| `name` | パックの名前（job.json の `product`） |
| `ticket.pattern` | チケットの正規表現（例 `TASK-\\d+`）。job は `<チケット>/<work-slug>`。パック同士で重なってよい。重なるチケットの job は、`job create --product <名前>` か、work を置いたパックで決まり、job.json の `product` に残る（どれでも決まらなければ拒否） |
| `extends` | 継承するパックの名前（任意）。rules・playbook・review を継承元から引き継ぎ、同じ名前で上書き、`disabled: true` で打ち消す。product.json の項目・checks・adapters・design は継承しない（ラッパーで継承元のスクリプトを呼んでよい。gate の改変チェックは継承元のパックも見る） |
| `knowledge` | プロダクトの知識の場所（ワークスペースからの相対）。builder のヘッダーに並べ、触る領域のものだけ読ませる |
| `ticket.defer_patterns` | 任意。人の PR レビューの指摘を「見送り」で別のチケットに回したと読むキーの正規表現の一覧。builder の見送りの箇条書きにこれに合うキーがあれば、factory がスレッドに返信したあとに resolve する。無ければ `ticket.pattern` だけ |
| `ticket.design_docs` | 設計資料の置き場所（ワークスペースからの相対）。work は `<ここ>/<チケット>/works/<slug>/` |
| `ticket.url` | 任意。チケットの URL（`{ticket}` がチケット番号に置き換わる）。ダッシュボードでカードを開いたときにリンクを出す |
| `branch.pattern` | タスクのブランチの正規表現。`{ticket}` は `ticket.pattern` に置き換わる。最初の `{ticket}` に合った部分がタスクの PR のチケット（job のチケットと違ってよい。builder のヘッダーの `Ticket:`・PR の形の確かめに使う）。`{ticket}` が無いパックは job のチケット |
| `branch.hint` | ブランチが合わないときの説明 |
| `branch.bases` | タスクの起点にしてよいリモートのブランチ。例外として、依存先の未マージの PR のブランチを `origin/<ブランチ> #<PR>` で書ける（`,` で複数。`job create` が gh で確かめ、マージ後に `job retarget` でここのどれかへ載せ替える） |
| `pr.title_pattern` | 任意。PR のタイトル（`pr.md` の 1 行目から `# ` を除いたもの）の正規表現。`{ticket}` はタスクの PR のチケットに置き換わる。合わなければ task gate と PR を出す前に止める |
| `pr.title_hint` | タイトルが合わないときの説明 |
| `pr.ticket_link` | 任意。true なら PR の本文で最初の `ticket.url` のリンクがタスクの PR のチケットでないと止める（リポの Actions が最初のリンクをブランチ名の番号に書き換えるため）。どのパックでも、`ticket.url` の形のリンクのキーがチケットの番号のあとに文字を続けていたら（ブランチ名・job 名）止める。タイトルにブランチ名・`<job のチケット>-<slug>` が入っていても止める |
| `task_tickets` | 任意。タスク分割に足す、タスクに紐づくチケットの欄の一覧。1 件は `column`（欄の名前）・`required`（空なら job create が拒否）・`default: "pr"`（空なら PR のチケット）・`pr_section`（pr.md のこの見出しの節にそのチケットのリンクが要る）・`dashboard`（ダッシュボードのリンクに出す）・`hint`。builder のヘッダーの `Linked tickets:` に出る。欄を足す前に作った job は `job set-ticket <job> <task> <欄> <チケット>` で入れる。無いパック（sample-secondary など）は欄を出さない |
| `steps` | 任意。工程 → 呼ぶ skill（`{"skill": "<.claude/skills の名前>", "label": "<表示名>"}`。順に回すならその並び）。`done_check`（任意。ワークスペースからの相対の実行ファイル）を書くと、`job step ... done` が job のフォルダを引数に流し、0 以外なら記録を拒否する（skill の成果物の検査。人の判断で飛ばすなら skip）。宣言の無い工程は飛ばす。工程は下の「工程の skill」。継承しない（継承元と同じものを呼ぶなら同じように書く） |
| `pbt_surfaces` | 任意。影響面（plan の「## 影響面」）のうち、gate がプロパティベーステストを求めるもの（例 `["money"]`）。リポの `pbt` と組で効く。継承しない |
| `ticket_status` | 任意。job の時点ごとに進めるチケットのステータス（下の「チケットのステータス」）。継承しない。無いパックはステータスを扱わない |
| `design_records` | 任意。設計の段で Jira に書く項目のリスト。各項目は `item`（名前）・`kinds`（求める job の種別。feature / bugfix / refactor）・`where`（書く場所）・`rule`（従うルール。パックからの相対。継承元のルールは `../<継承元>/rules/…`）・`headings`（本文に要る見出し）・`link_pattern`（正規表現。本文に合う箇所があれば headings を求めない。まとめを DesignDoc 等の別の文書に書いたとき。参考のリンクで通らないよう、ラベルとリンクの組で書く）・`forbidden`（残ってはいけない語。自動化の文。括弧の全角・半角と空白の違いは無視して照合）。あれば `job create` が、その種別の項目の記録（`job design-record`。書いた本文を stdin で渡して検査する）の抜けを拒否で求める。書く対象が無い work は `--none`。継承しない |
| `requirement` | 任意。work が実装する要件のチケット（SAMPLE は REQ）に求める記録。`pattern`（キーの形）・`fields`（`business`・`size` の項目 ID）・`asset`（資産計上の判断の対象: `business`・`sizes`（開発規模の値に含む語）・`notify`（判断の依頼を送る Slack のチャンネルの URL））・`guide`。あれば `job create` が記録（`job requirement`）の抜けを、`job abandon` が要件の扱いの指定を拒否で求める。継承しない |
| `test_db_prefix` | テスト DB の名前の頭。名前は `<頭><チケット（小文字・- を除く）>_<タスク（- を _ に）>`（例 `sample_task_key9001_calc`）。統合は `<タスク>` が `<slug>_int` |
| `repos.<リポ>.path` | リポの場所（ワークスペースからの相対） |
| `repos.<リポ>.remote` | **必須**。リポの origin の `owner/name`（https・ssh・`.git` 付きは同じに扱い、大文字小文字は区別しない）。無いパックは読めない。`job create` が、タスクのリポの origin がこれと違えば拒否する（`repos/` の symlink の取り違え。#223） |
| `repos.<リポ>.role` | `be`・`fe`・`infra`。fe は plan に「## API 契約」が要り、受け入れテストの対象。infra（Terraform・Lambda などアプリの外の構成）は BE の起動先に数えず、ルールの `role` もこの値で分ける |
| `repos.<リポ>.pr` | 任意。そのリポの PR だけ、パックの `pr`（`title_pattern`・`title_hint`・`ticket_link`）を項目ごとに上書きする（PR のタイトルの慣習がリポごとに違うとき）。`template_keep` は、リポの pull_request_template の HTML コメントのうち PR に残すもの（ツールへの指示など。ほかのコメントは残っていると task gate が拒否する） |
| `repos.<リポ>.playbook` | builder が読む playbook（パックからの相対） |
| `repos.<リポ>.repo_rules` | 対象リポのルールの glob（worktree からの相対）。写さずに原典を読ませる |
| `repos.<リポ>.red_first` | gate がテスト先行（テストだけのコミットが先）を検査する |
| `repos.<リポ>.trace_ac` | gate が build.md のテスト対応表と AC を照合し、そのテストを流す |
| `repos.<リポ>.test_db` | タスクにテスト DB を用意する（`adapters.testdb`） |
| `repos.<リポ>.login` | 受け入れテストでログイン URL を用意する（`adapters.login`。アカウントは `accept.login_account`）。今は job のリポのうち最初の 1 つだけに用意する |
| `repos.<リポ>.scoped_tests` | checks がテストの範囲（`FACTORY_TEST_SCOPE` ほか。下の「アダプタの約束」）を選べる。gate の起点との比較（bugfix の再現テスト・refactor の起点の緑）はこのリポだけで流す |
| `repos.<リポ>.test_globs` | テストのファイルの glob |
| `repos.<リポ>.pbt` | 任意。`markers`（ライブラリなしで書いた PBT の目印。テストに足した行の正規表現）・`patterns`（ライブラリの呼び出し。`requires` を満たすときだけ PBT と見なす）・`requires`（`files`: worktree からの glob、`pattern`: ライブラリが依存にあると見なす正規表現）。job の影響面が `pbt_surfaces` に当たり、本番コードを変えたタスクで、gate が PBT か build.md の「## PBT」（書かない理由）を求める（`markers` が無く、ライブラリも依存に無ければ求めない）。refactor は求めない |
| `repos.<リポ>.protected_paths` | タスクが変えてはいけないパス |
| `repos.<リポ>.setup` | 任意。worktree を切ったあとの準備のスクリプト（パックからの相対）。factory がそのリポの worktree（タスク・統合・受け入れの BE・回帰の E2E）を用意するたびと、タスクを作り直す build のたびに流す。git が追跡しない、動かすのに要るファイル（フックの補助ファイルなど）を置く。約束は下の「アダプタの約束」 |
| `adapters.env` / `login` / `testdb` / `regression-e2e` | パックからの相対パス。`env` が無いパックは受け入れテストを流さない。`regression-e2e` が無いパックは回帰の E2E を流さない（bugfix の plan に `E2E:` の行も要らない） |
| `e2e.repo` | 任意。回帰の E2E のシナリオのリポ（ワークスペースからのパス）。plan の `E2E:` のシナリオはここからの相対で、`job create` が有無を確かめる |
| `e2e.repos` | 任意。回帰の E2E の画面に要るリポと、job に無いときに切る起点（`{"web-console": "origin/develop"}`）。factory が統合ブランチと同じ名前の worktree をそこから切り、env アダプタに渡す |
| `kinds.<種別>` | 任意。タスク種別のプロファイル（`factory/config.json` の `kinds`）を、このプロダクトだけ上書きする |
| `accept.login_account` | 受け入れテストでログインするテスト専用のアカウント |
| `accept.be_base` | 任意。FE だけの job の受け入れテストで起動する BE の既定の起点（例 `origin/develop`）。plan の `## 受け入れテストの BE` が優先。factory は統合ブランチと同じ名前の BE の worktree をここから切り、env アダプタに BE のリポも渡す。無く、plan にも無ければ FE だけの job は `job create` で拒否 |

## 工程の skill（`steps`）

プロダクトごとに違う人とのやり取りのある工程を、パックが skill として差し込む。factory は skill を呼ばず、`job next`・`job status`・ダッシュボードに「どの skill を回すか」を出し、記録が済むまで先へ進めない。skill の本体は `.claude/skills/<名前>/SKILL.md` に置く（無い名前を書くと `factory/tests/run.sh` が落ちる）。

| 工程 | いつ | 誰が回す | 止めるもの |
|---|---|---|---|
| `before-done` | human-review のあと done の前 | 設計セッション（factory-design の D6） | `job advance <job> done`（記録が done か skip になるまで） |

skill との約束:

- 入力は job 名 `<チケット>/<slug>`。job から読むのは `job.json`（`cat`。タスクの `tickets`・`pr`・`branch`）・`acceptance/`・`spec-v<N>/`
- 始めたら `factory/bin/job step <job> <工程> start`、終わったら `... done`（結果の要約を stdin。`job/steps/<工程>.md` に残り、1 行目がダッシュボードに出る）。人が飛ばすと決めたら `... skip`（理由を stdin）
- 1 つの工程に skill を並べたら、並びの順に回す。前の skill が done か skip になるまで、次は記録できない。`--skill` を省くと 1 つ目の skill、2 つ目からは `--skill <skill>` を付けて記録する（`job/steps/<工程>.<skill>.md`）。`job watch` は、前の skill が済むと次の skill の分を知らせる
- 記録のあとに `job feedback` で作り直すと、記録は効かなくなる（今の review round の記録だけが効く）。流し直して記録し直す
- 練習の job（`--practice`）は工程を持たない

今のマップ: sample-product・sample-secondary の `before-done` → `sample-test-ticket`（テストチケット）→ `sample-feature-env`（feature 環境。立つところまで）。

## チケットのステータス（`ticket_status`）

job の工程を進めるときは、その work のチケットのステータスもパックの対応表に沿って進める（工程とチケットがずれないように）。対応表はプロダクト（ボードのワークフロー）ごとに違うので、パックが `ticket_status` に書く。factory は Jira 等を叩かない（認証を持たない）。`factory/bin/job ticket-status <job>` が今の時点で進めておくチケットと遷移名を出し、設計セッション・オーケストレーターが MCP で進めて `--synced` で記録する。

| 項目 | 意味 |
|---|---|
| `roles` | タスクのチケットの欄 → 役（`workflows` の名前）。欄は `pr`（PR のチケット。ブランチ名の `{ticket}`）か `task_tickets` の `column` か `design_records` の `item`（`job design-record` で記録したチケット。job 全体のチケットとして、どのタスクの時点にも掛かる。SAMPLE は設計チケット）。同じチケットが `pr` とほかの欄の両方に当たれば、ほかの欄の役を使う（SAMPLE は案件に直接の PR） |
| `workflows.<役>` | `[{"status", "next"}]`。先頭から順のステータスと、次へ進む遷移名（最後は `next` 無し）。遷移は 1 段ずつ進める前提。途中の段で `next` が無いのは遷移名が未確認の段（`ticket-status` は「未確認。見つからなければ人に伝えて止まる」と出す） |
| `order` | 任意。役の一覧。`ticket-status` はこの順にチケットを出し、上から進める（SAMPLE は案件 → サブタスク。親の案件が着手していないとサブタスクを動かせないため）。無い役は後ろ |
| `direct_prs_only` | 任意。役の一覧。その役のチケットは、base が `branch.bases` の PR（ほかの PR のブランチに積んでいない PR）の事実だけで進める。積んだ PR しか無ければ `created` のまま（SAMPLE は案件。サブタスクの PR を案件のブランチに積む形） |
| `targets.<時点>.<役>` | その時点までに進めておくステータス。時点の無い役は前の時点の値のまま |
| `by_step.<欄>` | 任意。工程の skill が進めるチケット（SAMPLE はテストチケット → `before-done`）。`ticket-status` は対象に入れず、そう表示する |
| `guide` | 任意。理由・自動化との関係・設計の間のことを書いたパックの文書 |

時点（`factory/lib/product.py` の `MILESTONES`。順に進む。同じチケットに複数のタスクがあれば、いちばん遅れているタスクの時点）:

| 時点 | いつ |
|---|---|
| `created` | `job create`（設計ゲートを通した） |
| `pr-opened` | PR を出した（human-review） |
| `human-ok` | 人の OK（`job advance done`） |
| `reviewed` | PR がほかの人のレビューで Approve された（gh で見る） |
| `merged` | PR がマージされた（gh で見る） |

スクリプトが担保すること:

- `job create`・`job advance` の出力と `job next`（`sync-tickets` の行）・`job status` に、まだ進めていないチケットが出る
- `job advance done` は、その時点までのステータス（`created` の分）を記録していないと拒否する
- `reviewed`・`merged` は GitHub の事実が無ければ出さない（人の OK だけで先へ進めない）。gh が失敗したタスクは「PR の状態を見られない（理由）」と出し、全 job 版も「無い」と言い切らない
- done のあとの Approve・マージは、`job watch` が gh で 10 分おきに見て `<job> TICKETS（…）: <チケット> → <行き先>` で 1 回知らせる。`job ticket-status`（job を省くと全 job）でも拾える
- 最後の時点（`merged`）の行き先まで記録済みの job は gh を呼ばない。この仕組みより前に done にした job（`ticket_sync` が無い）は扱わない

今のマップ: sample-product は `products/sample-product/design/ticket-status.md`。sample-secondary は宣言しない（DEMO のワークフローを確かめていない）。

## アダプタの約束

| アダプタ | 呼び方 | 返すもの |
|---|---|---|
| `env.sh` | `up <ブランチ> <リポ>...` / `down <ブランチ>` / `destroy <ブランチ>` | `up` は stdout に `slot=<n>`（任意）と `<リポ>=<URL>` を 1 行ずつ。失敗は終了コード 1 と stderr。`<ブランチ>` は統合ブランチ。そのブランチ名の worktree をリポごとに起動する（FE だけの job では、factory が BE のリポにも同じ名前の worktree を `accept_be` の起点から切り、`<リポ>` に BE も渡す） |
| `login.sh` | `<BE のブランチ> <アカウント> <画面の URL> <書き先>` | 書き先にログイン URL を書く。stdout に URL を出さない |
| `testdb.sh` | `<DB 名> <worktree>`（スキーマはその worktree のコードから作る）/ `--drop <DB 名>` | 用意できたら（消せたら・無ければ）終了コード 0。`--drop` は `job cleanup` が呼ぶ |
| `checks/<リポ>.sh` | `<起点> <テスト DB 名か空> [<テストモジュール>...]`（worktree が作業ディレクトリ）。環境変数 `FACTORY_TEST_SCOPE`（`related`: 渡したモジュールだけ / `affected`: 変えたファイルに関係するテスト / `full`: リポ全体）・`FACTORY_SKIP_LINT=1`（テストだけ）・`FACTORY_CHANGED_FILES`（変えたファイル。起点に切り替えて流すときに渡る）。選べないリポは無視してよい（`scoped_tests` を付けない） | 通れば 0。ファイルを書き換えない |
| `repos.<リポ>.setup` | 引数なし。worktree が作業ディレクトリ。環境変数 `FACTORY_MAIN_CHECKOUT`（元のクローン。写す元に使う） | 用意できたら（もうあれば）0。失敗は 0 以外と stderr（job がそこで止まる）。何度流してもよいこと。置くファイルは git の追跡外にする（未コミットの変更があると gate が止まる）。フックを `--no-verify` で迂回する代わりに、フックが動く状態を作る |
| `regression-e2e.sh` | `<env.md> <出力先> <シナリオ>...`（`factory/bin/gate <job> --regression` が、画面を起動したあとに呼ぶ） | 全部通れば 0、落ちたら 1 と stdout に `failed=<シナリオ>` を 1 行ずつ、前提が無い（シナリオのリポ・設定）なら 2 と stderr。落ちたものの流し直しはアダプタが行う |
