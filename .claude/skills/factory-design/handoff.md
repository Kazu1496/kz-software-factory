# D3〜D5: 設計ゲート・問いへの答え・PR

設計セッション（[SKILL.md](SKILL.md)）が、factory に job を渡し、実装中の問いに答えるための手順。factory のオーケストレーターは別のセッションで `.claude/skills/factory/SKILL.md` を回している。

## 1. job を渡す（設計ゲート）

plan-*.md に次がそろったら、人に「設計 OK」をもらってから job を作る。

- `## 受け入れ条件`（AC-n）・`## 外部前提の確認`・`## リスク`（low / medium / high）
- `## 影響面`（money / auth / pii / ui / none のうち当てはまるもの）。レビュアーがこれで決まる: money・auth・pii → お金・権限・個人情報のレビュー、ui → 使い勝手のレビュー。個人情報（それに相当するものを含む）の列を受け取る・返す・ログや外部連携に渡すなら pii を書く（書き忘れると、コードのレビュアーが気づいたときしか、露出とマスクを見るレビュアーが入らない）。受け取るなら、リクエストのログのマスクの設定のファイルも担当パスに入れる（無いと、漏れを見つけてもこの job で直せない）
- `## タスク分割`（1 タスク = 1 リポ・1 ブランチ・1 PR）:

```markdown
## タスク分割

| タスク | リポ | ブランチ | 起点 | 依存 | 担当パス | AC | 案件 | テストチケット |
|---|---|---|---|---|---|---|---|---|
| sample-option-api | backend | release/TASK-210 | origin/master | — | apps/catalog/options/*, apps/catalog/tests/options/* | AC-1, AC-2 | TASK-208 | TASK-211 |
```

- 「案件」「テストチケット」はパックの `task_tickets` の欄（SAMPLE。無いパックでは書かない）。案件は PR が属する案件（PR が案件に紐づき、ブランチが案件の番号なら空でよい）、テストチケットは案件に紐づくもの（Jira で確かめて書く。必須）。ダッシュボードと PR の「チケット」「動作確認」のリンクになる。欄を足す前に作った job には `factory/bin/job set-ticket <job> <task> <欄> <チケット>` で後から入れる

- ブランチ名の `{ticket}` の部分が、その PR のチケット（builder がタイトルとチケットのリンクに書く番号）。job のチケット（エピック等）ではなく PR のチケット（SAMPLE はサブタスク）の番号で書き、後ろに `-<slug>` を付けない（パックの `branch.pattern` が拒否する）
- 起点はパックの `branch.bases`（SAMPLE は `origin/master`・`origin/develop`）か、同じリポの依存するタスクの id（依存にも書く）。例外として、**依存先の PR がまだマージされていないときだけ**、その PR のブランチを `origin/<ブランチ> #<PR の番号>`（`（#<番号>）`・PR の URL でもよい）で書ける。`job create` が `gh pr view` で、PR が開いていて未マージで、ブランチがその PR のものかを確かめる（マージ済み・閉じた PR・PR の無いブランチは拒否）。互いに独立した依存先が複数あるときは `,` で並べる（例 `origin/release/TASK-210 #105, origin/release/TASK-209 #113`）。マージ先がそろって `branch.bases` のどれかであること、依存先どうしがマージ先の上で衝突しないこと（`job create` が merge-tree で確かめる。衝突したら、依存先どうしを先に取り込み合うか、設計を分け直す）。factory がマージ先に依存先をすべて取り込んだローカルの起点（`factory/base-<チケット>-<slug>-<タスク>`。push しない）を作り、その上に切る。この形の PR の base はマージ先になり、依存先がマージされるまでは依存先の差分も PR に見える。依存先がマージされたら `factory/bin/job retarget <job> [<task>]` でマージ先へ載せ替える（下の「依存先がマージされたら」）。同じリポで同じブランチ名を 2 つのタスクに使わない・ほかの終わっていない job と同じブランチを使わない（拒否される）
- DD 直下に spec-changes.md（「## 変更ログ」の表）が無いと通らない（D1 で作る）
- 担当パスは fnmatch（`*` は `/` もまたぐ）。マイグレーション・`urls.py`・enum のような共有ファイルは 1 タスクだけに持たせる
- open-questions.md に `仮決定` が残っていると通らない（設計で決めきる）
- FE のタスクがあるなら、その plan に `## API 契約`（エンドポイント・リクエストとレスポンスの形・enum・nullable・権限）。FE は BE の実装を待たずにこれで作る。FE が BE の実装を使う画面確認は、統合したあとの受け入れテストで行う
- 受け入れテストは、パックの `product.json` の `accept.login_account`（テスト専用のアカウント。SAMPLE はログインリンクでログインできる E2E 専用の MEMBER）で流す。空なら、人に用意してもらってから入れる（既存のアカウントの設定は変えない）。パックに env アダプタが無ければ受け入れテストは流さない
- 起点は同じリポのタスクだけ。FE は API 項目で作るので、BE タスクへの依存は書かない（書くと BE の done まで FE が始まらない）。別のリポに依存を書くのは、本当に先に終わっている必要があるときだけ
- FE だけの job（BE のタスクが無い）は、受け入れテストの画面に、指定のブランチから切った BE を起動する（BE のコードは変えない・統合しない）。ブランチは FE の plan の `## 受け入れテストの BE` に `origin/<ブランチ>` で書く（BE のリポが複数あるパックはリポ名も）。書かなければパックの `accept.be_base`（SAMPLE は `origin/develop`）。画面に要る BE の修正が develop・master に未マージなら、その PR のブランチを書く（例 `origin/release/TASK-207`）。`job create` が origin から取れるかを確かめる。BE のタスクがある job・受け入れテストを流さないパックでは書かない（拒否される）

```markdown
## 受け入れテストの BE

`origin/release/TASK-207`（BE #115。develop に未マージ）
```

```bash
factory/bin/job create <チケット>/<slug> [--product <名前>]
```

- `--product` は、チケットの種別に合うパックが複数あるときに付ける（設計で決めたプロダクト。job.json に残り、以後の工程と `/factory run` はそれを使う）。合うパックが 1 つなら省いてよい
- パックに `requirement` がある（SAMPLE）なら、work が実装する要件のチケット（REQ）を `factory/bin/job requirement <チケット>/<slug>` で記録してから create する（引数なしで記録と抜けを出す）。資産計上の判断の依頼（Slack）の送り方は、パックの `requirement.guide`。依頼は plan の大枠が決まった時点で先に送ってよい（create まで待たない）

拒否されたら、理由の一覧を人と直してからやり直す。通ったら、出力の「チケットのステータスを進める」に沿って、チケットを job create の時点のステータスに進める（SAMPLE はサブタスクと案件を IMPLEMENTATION。手順は `.claude/skills/factory/SKILL.md`「チケットのステータス」。`job ticket-status <job>` で対象と遷移、済んだら `--synced`）。進めないまま factory を起動しても、`job next` の `sync-tickets` に出て factory が進める。続けて、ダッシュボードの「ジョブ」の木に出すチケットの種類・件名・親を記録する（`factory/bin/job ticket-tree <job>` が未記録のチケットを出すので、Jira（MCP）で issuetype・summary・parent を引き、親もエピックまでたどって `--set` で渡す。同じ親の、work の無い兄弟の案件も足してよい）。そのあと、人に実行の合意を確認し、別セッションで `python3 -m factory.orchestrate <チケット>/<slug>` を起動する。Claude の start_session で直接 /factory run を起動しない。オーケストレーターは GPT-6 Sol、ワーカーは GPT-6 Astra を使う。

### 依存先がマージされたら

未マージの PR の上に積んだタスク（起点 `origin/<ブランチ> #<PR>`）は、PR の base が依存先のブランチになる（差分は自分の分だけ）。依存先がマージされたら:

1. `factory/bin/job retarget <job> [<task>]`: PR がマージ済みかを gh で確かめ、マージ先（依存先の PR の base。`branch.bases` のどれか）を worktree に取り込んで（マージコミット。force push しない）、job の起点をマージ先に切り替える。PR があれば push して、PR の base をマージ先に変える。衝突したら取り込みをやめて拒否するので、人が解いてから流し直す
   - 通った検証（受け入れ・レビュー・approver）の記録は、タスクの差分（`git patch-id`）が載せ替えの前後で同じなら残し、次の作り直しで引き継ぐ。差分が変わった・上に積んだタスクがあるときは捨てて流し直す
   - 依存先が複数なら、マージされたものの分から流せる（1 本ずつでよい）。残りがあるうちは、起点は残りを取り込んだローカルの起点のまま。全部マージされたら起点がマージ先になり、ローカルの起点を消す
2. 上にさらに積んだタスク（起点が 1 のタスク）があれば、`scripts/harness/stack-sync.sh` で上へ流す
3. 次の統合（`advance integrating`）から、統合ブランチもマージ先から作り直される

builder が作業中（build・gate）のタスクは載せ替えない。plan の起点の欄は書き換えなくてよい（retarget の前の起点のままの plan は、版を上げるときに同じと見なす）。

## 2. 問いを見張る

builder の問いは `questions/Q-<n>.md` に起票され、open-questions.md にも `仮決定` の行で入る。builder は答えを待たずに仮決定で進んでいる。

- **`factory/bin/job watch <チケット>/<slug> --until-event` を Bash の `run_in_background` で張る**（自分の job を指定する。複数なら job ごとに 1 本）。知らせる出来事が出たら抜けて、その出力が通知で届く（`<job> Q-<n> <タスク> blocking|non-blocking: <問い>（仮決定: …）` など）。**届いたら対応して、すぐに同じコマンドで張り直す**。job が終わるまで張りっぱなしにする
  - job を省いて全 job を見張り、grep で絞らない。知らせ済みの記録は job ごとに 1 つで見張り同士が共有するので、ほかの設計セッションの job の知らせを先に読んで捨ててしまう
  - Monitor では張らない。Monitor は 30 分で切れ、切れているあいだのダッシュボードの答え・投稿が誰にも届かない（架空の例。利用先で確認する）
  - done の job の PR が Approve・マージされたら `<job> TICKETS（…）` も届く（after-pr.md「チケットのステータス」）
  - 張り直し忘れは Stop hook（`scripts/harness/watch-guard.py`）が止める。このセッションが張った job の見張りが死んでいると、止まる前に張り直しを求められる（#249）
  - POSTED・REPLY・REVIEW-OK は、片付く（take-review・job answer・before-done を始める）まで 30 分おきに `<job> REMIND（…）: <元の知らせ>` で 3 回まで届き直す。届いたら元の知らせと同じに対応する。人の判断を待っているだけなら、そう伝えて張り直す
- 張れないときは、人との会話の区切りごとに `factory/bin/job watch <チケット>/<slug> --once` を流す
- 届いたら人に見せる。blocking を先に。中身は `questions/Q-<n>.md`（選択肢・仮決定・違ったときの影響）
- 人はダッシュボード（`factory/bin/dashboard`。job のカードを開くと右の列に「答えの無い問い」が出る）からも答えられる
  - 新しい問い・判断待ち・PR は、ダッシュボードが人に通知する（ブラウザの通知。タブを閉じていれば macOS の通知）。設計セッションの `job watch` はそのまま張っておく
  - 「仮決定どおり」はダッシュボードが `job answer --matches` まで済ませる。`job watch` が `<job> A-<n> ANSWERED Q-<n>（ダッシュボードから仮決定どおり）: …` で知らせる。job が needs-human で、止まった理由がその問いだけなら `job feedback` で building に戻す。factory のセッションが `wait answers` で止まっていれば、答えが届いたと知らせる（どちらも、知らせないと job は進まない）
  - 仮決定と違う答えは `job reply` で記録され、問いは OPEN のまま。`job watch` が `<job> Q-<n> REPLY（plan を直して job answer）: <答えの 1 行目>` で知らせる。中身は `questions/Q-<n>.reply.md`。下の「3. 答える」の「仮決定と違う」の手順で、plan を直してから `job answer` する

### 人に見せる形

問い・判断待ちを人に見せるときは、人が返事 1 行で決められる形にする（factory のオーケストレーターが止まって伝えるときと同じ形）。

- 1 行目に、人を待っている件の数と種類（blocking の問い・判断待ち・PR）を書く。前に人と話してから起きたことは数行に
- 1 件ずつ: 決めること・推奨・利用者に何が変わるか・推奨の根拠・リスク（低くても書く）。問いなら、推奨は仮決定（設計セッションが違う答えを推すならそれと理由）、リスクは `Q-<n>.md` の「違ったときの影響」も使う
- 同じ判断で済む問いは、判断と推奨を 1 回書いて、問いごとに 1 行をリスクの高い順に（答えるときも 1 つにまとめる。下の「3. 答える」）
- 選択肢の間で決めてもらうときは、選択肢ごとに得るものと払うもの
- 設計セッションが plan・コードを読めば決まることは、確かめてから「確かめた結果」として伝え、人の判断に入れない
- 分からない事実は「不明」と書く。ハッシュ・パス・コマンドは、人が動くのに要るときだけ

## 3. 答える

人と（必要なら pdm-agent と）決める。同じことを聞いている問いは、まとめて 1 つの答えにする（factory は問いの重複をまとめない）。

- **仮決定どおり**: plan は直さずに

```bash
factory/bin/job answer <チケット>/<slug> Q-3 --matches <<'EOF'
仮決定どおり（null で返す）
EOF
```

- **仮決定と違う**: 先に work の plan-*.md を直してから（受け入れ条件・API の形など）

```bash
factory/bin/job answer <チケット>/<slug> Q-3 Q-5 <<'EOF'
空文字ではなく null で返す。AC-2 を直した
EOF
```

`answer` は plan を `spec-v<N+1>` に固定し、open-questions.md の行を `確定` にし、DD 直下の spec-changes.md に 1 行足す（plan は「済」、ほかの文書は「未」。PRD・SRS・DD に反映したら直す）。答えの 1 行目が台帳と spec-changes.md の要約になる。

- 作り直すのは、問いを出したタスクと、直した plan の行（AC の行・タスク分割の行・`- <タスク>` で始まる説明）が触れるタスクと、その上に積んだ後続だけ。API 契約や前提のように、どのタスクのものか決まらない行を直したときと、作り直すタスクに依存だけしているタスクがあるときは、`answer` が拒否してタスクの名前を出す。タスクごとに、直すものがあれば `--rework <タスク>`、無ければ `--keep <タスク>` を付けて打ち直す（迷ったら `--rework`）
- タスク分割（担当パス・依存・ブランチ・AC の割り当て）が変わる答えは拒否される。設計からやり直す（下の「設計からやり直す」）
- **API 項目が変わる答え**（FE タスクが前提にしている API の形が変わる）も、スクリプトは止めないが、同じく設計からやり直す
- 答えられるのは done になる前の job だけ
- 答えたら factory のセッションに知らせる（SendMessage。セッションの名前は ListAgents で確かめる）。動いている builder には hook で届くので、知らせは、作業の済んだタスクの作り直しと「答え待ち」の解除のため

## 4. 人の判断待ち（needs-human）

`job watch` は、job が人の判断待ちになったときも `<job> NEEDS-HUMAN（<どこから>）: <理由>` で知らせる。approver の ESCALATE（お金・権限・外部連携・マイグレーションなど人が決めること）もここに来る。中身は `approve/round-<N>/decision.md` の「人に確かめること」（決めること・推奨・変わること・根拠・リスクの形で書かれている）。上の「人に見せる形」で人に見せる。

`<job> TAMPERED: …` は、job.json が `factory/bin/job` の外で書き換えられた知らせ。オーケストレーターは止まっている。job.json の history・`git diff` で中身を確かめて人に見せ、人が受け入れるなら、人に端末で `factory/bin/job repair-hash <job>` を打ってもらう（エージェントからは受け付けない）。受け入れないなら、job.json を書き換えの前の中身に戻す（ハッシュが合えば、そのまま続けられる）

approver の ESCALATE で、人が決めた結果「作り直しは要らない」（今の実装のまま PR に出してよい）なら、決めたことを書いて PR へ進める:

```bash
factory/bin/job resolve <チケット>/<slug> <<'EOF'
EOF
```

レビュアーの CHANGES で止まった（レビューの周回の上限で needs-human、または reviewing のまま同じ指摘が繰り返される）とき、人が指摘を見送ると決めたら、同じ `job resolve` で先へ進める。`job feedback` はレビュアーに届かない（builder の作り直しになり、次の round のレビューがまた同じ指摘を出す）。見送りはその round のレビューだけに効き、approver を通す job は approving（approver はプロンプトの `Waived:` で見送りを知る）、通さない job は PR へ進む:

```bash
factory/bin/job resolve <チケット>/<slug> <<'EOF'
tests/test_x.py の指摘は元の PR の範囲なので見送る（この job の担当パスの外）
EOF
```

答えで plan の文言だけを直したのに、作り直しが周回の上限で止まった（タスクから needs-human）とき、今の実装のままでよいと人が決めたら、これも `job resolve` で先へ進める。レビュアー全員が今のコードを PASS していて、そのあとの答えで変わったのが文言だけ（タスク分割・AC の id・種別・リスク・影響面・回帰の範囲・API 契約は同じ）のときだけ通る。レビューのあとに変わった仕様の差分が出るので、今の実装と食い違わないかを確かめて人に見せる（approver もプロンプトの `Resolved:` で同じ差分を読む）:

```bash
factory/bin/job resolve <チケット>/<slug> <<'EOF'
AC-8 の文言を実装に合わせただけなので、作り直さない
EOF
```

作り直しが要るなら、言葉をそのまま factory に戻す:

```bash
factory/bin/job feedback <チケット>/<slug> [<task>...] <<'EOF'
<決めたこと>
EOF
```

仕様が変わるなら、先に work の plan を直してから feedback を打つ。plan が spec と違えば、feedback が spec の版を上げて固定する（FE の plan が変われば受け入れ観点も作り直す）。spec-changes.md への記録は自分で足す。タスク分割が変わる直しは拒否される（下の「設計からやり直す」）。

gate が、起点（master 等）の既存の不具合で落ちるテストのせいで止まったとき（変更と無関係なことを builder が確かめている）は、人が「既知として通す」と決めたら、テストごとに記録してからタスクを gate に戻す。直すのは別のチケット（理由に書く）。factory 自体（checks・bin）をその場で書き換えない（gate はコミット済みの factory しか認めない）。

記録は**人が端末で打つ**（理由を端末で入力する。エージェントからは打てない）。テスト名は、テストの FAIL/ERROR の行の括弧の中のドット区切りの完全な名前。人にこのコマンドを渡して打ってもらう:

```bash
factory/bin/job known-failure <チケット>/<slug> <apps.x.tests.test_y.TestY.test_z>
```

起点の不具合が直ったら `--remove` を付けて外す。

### PR の行コメント（セルフレビュー）を戻す

人が PR に投稿した行コメントは、原文を写さずに PR の URL で戻す。コメントの ID が job に残り、作り直した分を push したあと（`advance human-review`・`resolve`）に、factory が builder の対応を各スレッドへ返信する。

```bash
factory/bin/job feedback <チケット>/<slug> --from-review <PR の URL> [<review id>] <<'EOF'
<補足があれば。無ければ空>
EOF
```

- review id を省くと、まだ戻していない行コメントがある最新のレビュー。全体コメントは feedback に入るが、返信するのは行コメントのスレッドだけ
- 返信の本文は builder が build.md の「## 指摘への対応」に書いた体言止めの箇条書き（例: 「- `__init__.py` の再エクスポートを括弧で複数行に変更」「- 見送り: 担当パスの外のため別サブタスク TASK-XXXX で対応」）
- 返信済みは job に残り、同じスレッドに二重に返信しない。dry・練習の job は投稿せず `tasks/<task>/replies.md` に写しを書く
- 見送りで別のチケットに回したもの（見送りの箇条書きに、パックの `ticket.defer_patterns` に合うキーがある。SAMPLE は TASK・BUG・REQ）は、返信のあとにスレッドを resolve する。対応したもの・理由だけの見送りは resolve しない（返信を見て人が決める）。resolve 済みも job に残り、二重に打たない

### 設計からやり直す

1. `factory/bin/job abandon <チケット>/<slug> <<'EOF'` で理由を渡して取り下げる（画面を止める。出した PR は閉じないので、人が閉じる）
2. `factory/bin/job cleanup <チケット>/<slug>` で片付ける（push していないブランチは残る）
3. plan を直し、**新しい slug** の work で `job create` する（同じ slug の job は作り直せない。ブランチ名も新しくする）

## 5. PR を見る（human-review → done → cleanup）

job が human-review になったら（`job watch` は知らせないので、factory のセッションの報告か `factory/bin/job status` で気づく）、次の順に進める。

1. 人は PR ごとのレビュー画面（ダッシュボードの job のカードの「レビュー →」。factory が組み立て、ダッシュボードが出す）で採否を決めて「PR に投稿する」で投稿する。**投稿の反映は下の「5-1. ページからの投稿を反映する」**。ページの外（GitHub・会話）で受けた指摘は、言葉をそのまま `factory/bin/job feedback`（作り直し）
   - **軽い道の job はレビュー画面が無い**。人は GitHub の PR で見て、指摘は PR のコメントから `factory/bin/job feedback <チケット>/<slug> --from-review <PR の URL>` で反映する。plan（spec）を直して条件から外れると今の道に戻り、レビュー画面もできる。PR の CI が通るまで `advance done` は拒否される
2. パックが before-done に skill を宣言していれば（`product.json` の `steps`。SAMPLE・sample-secondary はテストチケットの `/sample-test-ticket <job>` → feature 環境の `/sample-feature-env <job>`。並べた skill は順に回す）、**done の前に**このセッションで回す。全 PR が OK になると `job watch` が `<job> REVIEW-OK（before-done: <工程>）: <コマンド> を回す` で知らせるので、**届いたら人に聞かずにすぐ回し始める**（1 つ目を記録すると次の skill の分が届く。作り直して OK になり直したら、もう一度 1 つ目から届く。流し直す）（[after-pr.md](after-pr.md)「done の前」）。skill が最後に `job step <job> before-done done` で記録するまで `advance done` は拒否される。画面は `factory/bin/job env <チケット>/<slug> up` で統合ブランチを起動し、終わったら `env down`。NG は `job feedback` で factory に戻せる（feedback は画面を止めて作り直しへ）。操作マニュアルを本実装の画面で撮るのもここ
3. OK なら `factory/bin/job advance <チケット>/<slug> done`（マージはしない）。spec-changes.md に「未」が残っている・job create の時点のチケットのステータスを記録していない（`job ticket-status`）と done にできない。done の出力に「チケットのステータスを進める」が出たら（SAMPLE はサブタスクを Waiting Review。🔴 人の OK で進めてよいのはここまで）、同じ手順で進めて `--synced` で記録する。done で統合ブランチの画面・開発 DB・スロットは消える（受け入れテストで作ったデータも消える）
4. `factory/bin/job cleanup <チケット>/<slug>` で worktree・ブランチ・テスト DB を片付ける
5. done のあと（[after-pr.md](after-pr.md)「done のあと」）: E2E のシナリオ・work を閉じる

### 5-1. ページからの投稿を反映する

`job watch` が、ページから投稿されるたびに `<job> <task> POSTED <種類>（直す|OK|未選択）: must 1 / ask 2 …: <投稿の URL>（job take-review <job> で反映）` で知らせる。**届いたらすぐ**反映する（PR がそろうのを待たない）。

```bash
factory/bin/job take-review <チケット>/<slug>
```

- 「直す」か「OK」かは投稿の種類で決まる: Approve → OK、Request changes → 直す、Comment → ページの「このあと」で人が選んだもの（自分の PR は Comment しか出せないので、ここで選ぶ）。**「レビューが終わった」「コメントした」は Approve ではない。** 判定は `take-review` の出力（と `review.posted.json` の `intent`）を見る
- **直す**: 投稿の原文（全体コメント・行コメント。バッジ付き）が、その PR のタスクへの `feedback-<k>.md` になり、job は building に戻る（must・imo・nits は直す、ask はコードで答えるか理由を build.md に、next は直さない）。人の言葉を書き直さない・要約しない。反映したら factory のセッションに知らせる（SendMessage）
- **OK**: 記録だけ。全 PR が OK になると `take-review` が「全 PR が OK」と出し、`job watch` が REVIEW-OK を知らせる。before-done（テストチケット）をすぐ回し、**done は人が決めて** `job advance done` を打つ（take-review は done にしない）
- 「このあと」の分からない Comment（前の版のページで投稿した）は拒否される。人に確かめて `job take-review <job> <task>=fix|ok`
- 答えの無い問い・反映していない答えが残っている・CI が通っていないときも `advance done` は拒否される。CI の失敗がこの変更と関係ないと人が確かめたなら、理由を stdin で渡す
- 反映していない投稿があると `advance done` は拒否される。作り直し中に別の PR へ投稿が来たら、human-review に戻ったときにもう一度知らせるので、そこで反映する
- `WARN <task>: 担当パスの外のファイルへの行コメント` が出たら、下の「担当パスの外を直す」を先に見る

### 担当パスの外を直す

指摘（や問いの答え）を直すのに担当パスの外（別の層の関数・共通部品など）を変える必要があると、builder は外を触らずに `STATUS: BLOCKED` で止まり、触りたいパスを理由に書く（gate が外の変更を FAIL にするため）。

- work の plan の「## タスク分割」の、そのタスクの担当パスに足してから `job feedback`（BLOCKED のタスクも戻る）か `job answer` を打つ。**担当パスの追加**だけなら job の中で受け付け、spec の版を上げて、job の担当パスにも足す（gate はそれで見る）
- 同じリポのほかのタスクの担当パスと重なる追加・担当パスを減らす・リポやブランチや AC が変わる直しは拒否される（共有のファイルは 1 タスクだけに持たせる。設計からやり直す）

## 6. 答えが要るところ

- builder は答えを読むまで gate に進めない（hook で届けば自動で読む）
- **答えの無い問いが 1 つでもあると、PR（human-review）に進めない**。factory は `wait answers` で止まって待つ
