---
name: pr-review
description: GitHub の PR を、AI が先に読んで指摘を出し、人がブラウザのレビューページで採否を決めて自分のコメントも足し、まとめて PR に投稿するレビュー。差分・要件・全体像・AI の指摘を 1 枚のローカルページにまとめ、指摘は差分の行の下に出す。投稿は TextBlaze のバッジ（must / ask / nits / imo / next）付き。「PR #170 をレビューして」「この PR を GUI でレビューしたい」「PR の URL を渡してレビュー」と言われたときに使う。
---

# PR レビューページ

PR を渡されたら、**AI が先にレビューして指摘を出し、人がそれを GUI で採否・修正し、自分の指摘も足してから投稿する**。

| 担い手 | やること |
|---|---|
| AI | 要件を集め、差分を読んで指摘を出し、読む順番と全体像を付けてページにする |
| 人 | ページで AI の指摘を **採用 / 不採用** にし（本文・バッジは直せる）、差分の行をクリックして自分のコメントを足す |
| AI | 人が決めた内容だけを PR に投稿する |

**投稿するのは人が採用したものだけ。** AI の指摘は下書きで、未判断・不採用のものは投稿しない。

**レビューの道具はターミナルに置かない。** 差分・指摘・コメント欄はすべてページに置き、ターミナルには URL と短い案内だけを返す。ターミナルに指摘を並べ直したり、指摘ごとに AskUserQuestion で採否を聞いたりしない（選択肢が 1 行に潰れて中身を判断できないため）。

同梱物（このファイルと同じディレクトリ。以下 `$SKILL_DIR` = ワークスペースの `.claude/skills/pr-review`）:

| ファイル | 役割 |
|---|---|
| `build-review-page.py` | `content.json` と `gh pr diff` からページを組み立てる。隣に画面用のデータ `review.data.json` も書く（`--data-only` はページを書かない）。`content.json` の形式は冒頭の docstring |
| `template.html` | ページ本体（要件 / 全体像 / AI の指摘 / ファイル / 投稿 のタブ） |
| `serve-review-page.py` | ページをローカルで配信し、人の書き込みを state ファイルに保存する |
| `review_store.py` | 書き込みの保存と投稿の組み立て・確かめ・記録。`serve-review-page.py` と factory のダッシュボードが共通で使う |
| `metrics.py` | レビューの計測を SQLite（`~/.claude/pr-review/metrics.sqlite`）に貯める。ビルドと配信が自動で記録し、投稿だけ Phase 4 で記録する。`report` で集計を出す |

作業ファイルはセッションの scratchpad の `pr-review/<repo名>-<PR番号>/` に置く（以下 `$WORK`）。定期タスク（jira-assigned-watch）から呼ぶときは、そちらが指定する消えない場所に置く。

## factory の job の PR（human-review）

factory の job が human-review に入ると、factory のセッションが PR ごとに Phase 0〜2 を済ませ、画面用のデータを組み立てる（`factory/bin/job review-page` → エージェント `factory-review-page` → `build-review-page.py --data-only` が `review.data.json` を書く）。**サーバは立てない**。人はダッシュボード（`factory/bin/dashboard`）の job のカードの「レビュー →」でレビュー画面（`#review/<job>/<task>`）を開き、採否と投稿だけをする（Phase 3・4 の操作と投稿の組み立ては、このスキルのページと同じ `review_store.py`）。作業フォルダは `$WORK` ではなく job フォルダの `review-page/<task>/`。

- 要件は Jira・Confluence を集め直さず、job に固定した spec（`spec-v<N>/plan-*.md` のやること・タスクの AC・やらないこと）・問いの答え（`answers/A-*.md`）・台帳（`open-questions.md` の確定の行）から作る。`requirements_source` は `factory_spec`
- AI の指摘は、factory のレビュアー（最後の round の `review-*.md` の Findings・Notes）と approver（`decision.md`）を種にする。差分全体から指摘を出し直すのは、レビューの結果が揃っていないときだけ。`must`・`ask` は根拠を確かめてから載せる（1-c と同じ）
- 片付け: 配信するサーバは無い。移行前に `serve-review-page.py` で配信していたページは、job を done にする（`job advance done`）か `job cleanup` で止まる
- 投稿タブの「このあと」: factory のページ（`content.json` の `factory_job`）は、Comment のとき「直してもらう / next も直してもらう / OK」を選ばないと投稿できない（自分の PR は Comment しか出せず、Comment だけでは factory が直すのか OK なのかを決められないため）。Approve は OK、Request changes は直してもらう、として扱う
- 投稿の記録（`review.posted.json`）には、種類・「このあと」（`intent`）と、投稿した原文（`review`: 全体コメントと行コメント）が残る。設計セッションの `job watch` が投稿を知らせ、`job take-review` で反映する（直してもらう → 原文をそのタスクへの `job feedback` にして作り直し / OK → 記録。全 PR が OK なら before-done へ。done は人が決める）
- ページの外で受けた指摘は `/factory`・設計セッションに伝える（`job feedback`）。作り直したあと human-review に戻ると、ページは前回投稿した head を `previous_head` にして作り直される

## Phase 0: 対象と要件を集める

引数は PR の URL か番号。

- URL ならそこから `owner/repo` と番号を取る
- 番号だけなら、ワークスペースの `repos/` のどのリポかを決める。会話やカレントディレクトリから決まらなければ AskUserQuestion で 1 問だけ聞く（sample-product-backend / sample-product-web-console / sample-product-web-app / sample-secondary-*）

```bash
REPO=example/sample-product-backend   # 例
N=1234
gh pr view $N -R $REPO --json title,body,author,baseRefName,headRefName,headRefOid,files,url
gh pr diff $N -R $REPO
ME=$(gh api user --jq .login)     # author と同じなら self_pr: true
```

**要件を取る。** レビューで最上位の観点は「合意した要件どおりか」なので、差分より先に集める。

1. ブランチ名・タイトル・本文からチケット番号（`TASK-` `REQ-` `BUG-` `DEMO-`）を拾い、Atlassian MCP の `getJiraIssue` で本文と親を読む
2. チケットや PR 本文に DD・PRD（Confluence）へのリンクがあれば `getConfluenceContent` で「背景・目的」「対応概要 / DoD」「やらないこと」を読む
3. どちらも無ければ PR 本文の背景・概要を要件にする。それも無ければ人に 1 問だけ聞く: 「この PR で合意している要件を 1〜2 行で教えてください」

`content.json` の `requirements`（goal / done / not_doing / context / quotes）に構造化して入れる。要件をどこから取ったかを `requirements_source`（`jira` / `dd` / `pr_body` / `asked`。factory が組み立てたページは `factory_spec`）に入れる（要件が薄い PR ほど判断が難しいかを計測で追う）。チケットと DD で重なる完了条件は 1 件にまとめ、`src` に出典を並べる。

**周辺のコードは PR の head で読む。** `repos/<x>` の作業ツリーは別の作業中のことがあるので checkout しない。

```bash
git -C repos/backend fetch origin <headRefName>
git -C repos/backend show FETCH_HEAD:<path>          # head 時点のファイル
git -C repos/backend grep -n <symbol> FETCH_HEAD     # 呼び出し元を探す
```

## Phase 1: AI がレビューする

2 つを**並行**で進める。

### 1-a. 指摘を出す（サブエージェント）

指摘は `general-purpose` のサブエージェントに出させる（差分の全量と周辺コードの読み込みを、ページを組み立てるメインの文脈から外すため）。プロンプトに渡すもの:

- リポ（`repos/<x>` のパス）・PR 番号・head のブランチ名と、上の「周辺のコードは PR の head で読む」の方法
- Phase 0 でまとめた要件（goal / done / not_doing）
- 対象リポの `CLAUDE.md` と `.claude/rules/`（あれば）を読んでから見ること
- ユーザーのレビュー方針として、MEMORY.md のうち設計・テストに関する feedback（テストの層の分け方、既存実装にならう、共通化は同じ処理だけ、customers の新規はオニオン 等）の要点
- 次の観点と出力形式

**観点**（上から優先）: 要件の過不足 / バグ・データ不整合・権限漏れ / 既存の呼び出し元への影響 / 失敗時の振る舞い / テストの不足（層の置き場所を含む）/ 既存実装との食い違い / 命名・可読性。規約違反は CLAUDE.md に書かれているものだけ。lint・型チェックで機械的に落ちるものは出さない（CI に任せる）。

**出力**: `ai_findings` の JSON 配列だけを返させる（形式は `build-review-page.py` の docstring）。

- `line` は**差分に含まれる行**（追加行・文脈行は変更後 `R`、削除行は変更前 `L`）。差分外の箇所に言いたいことは、いちばん近い差分の行に付けるか、`path` / `line` を省いて PR 全体への指摘にする
- `confidence`: その指摘に対する AI の確信度を 1〜5 で付ける。ページは 1〜2 を黄色で目立たせ、先頭に並べる（人の時間をそこに集中させるため）
  - 5: 該当行と呼び出し元・再現条件をコードで確かめた
  - 4: コードで確かめたが、実行時の条件（データ・設定）に依る部分がある
  - 3: 規約・既存実装との食い違いなど、根拠はあるが判断の幅がある
  - 2: 要件・業務ルールの解釈に依る。チケット・DD に書かれていないことを推している
  - 1: 確信なし。違和感はあるが根拠を示せない。人に見てほしい
- `category`: 観点。`requirement` 要件の過不足 / `rule` 業務ルール・ドメイン知識 / `bug` バグ・データ不整合 / `permission` 権限・セキュリティ / `impact` 既存の呼び出し元への影響 / `failure` 失敗時の振る舞い / `test` テスト / `consistency` 既存実装との食い違い / `readability` 命名・可読性 / `other`
- `domain`（任意）: 業務ルール・ドメイン知識に依る指摘には、業務領域をチケット・用語集の言葉で短く付ける（例: サンプル更新、精算、割引計算）。どの業務領域で AI が迷うかを計測で追う
- `uncertainty`（`confidence` が 1〜2 のとき必須）: 迷いの理由。`business_rule` 業務ルールがコード・ドキュメントから読み取れない / `requirement_gap` 要件に書かれていない / `runtime_data` 実データ・設定に依る / `external` 外部システム・他リポに依る / `intent` 作者の意図が読み取れない / `other`
- `badge`: `must` 修正必須（バグ・要件漏れ・データ破損）/ `ask` 意図の確認 / `nits` 細かい指摘 / `imo` 意見・提案 / `next` 次回以降でよいもの。断定できないものは `must` にせず `ask` で質問の形に書く
- `body` は PR にそのまま載る本文。コメント単体で意味が通るように、「X のために Y した方が Z の理由で良い」の形で書く。バッジは書かない（投稿時に付ける）
- `why_html` は人が採否を決めるための根拠で、投稿しない。呼び出し元の `path:line`、壊れる入力の例など、確かめられる事実を書く。`must` には何がいつ起きるかを `<pre class="mermaid">` で 1 枚付ける

### 1-b. ページの骨組みを書く（メイン）

メインは差分を読んで `content.json` の残りを書く。評価は書かない（指摘は 1-a の担当）。

- `overview`: 要求 → 合意 → 方針（どう実現したか 2〜5 項目、実現した step の番号付き）→ 構造の図（`container` / `component` / `dynamic`。外部境界をまたぐ・実行時の流れが変わるときだけ）→ データの変化 → 外部との約束事（API・画面・定期実行等）の変化
- `steps`: 読む順番。1 step 1〜2 ファイル。BE は model → domain → usecase / service → view → テスト、FE は API クライアント → 状態 → コンポーネント、を原則に、共通部分は使う側より前に置く。**PR の変更ファイルをすべてどれかの step に入れる**
- `steps[].summary_html`: その step で何が変わるかを 2〜3 文
- `trace`（任意）: 完了条件ごとの実装箇所と確認方法。状態は `ok` / `no_test` / `missing` / `ask` / `out_of_scope`
- `author_asks_html`: PR 本文で作者がレビューを求めている点（あれば）
- `self_pr`: PR の author が自分なら `true`

### 1-c. 指摘を確かめてから載せる

サブエージェントの指摘のうち `must` と `ask` は、メインが `why_html` の根拠（呼び出し元・該当行）を開いて事実か確かめる。事実でないものは落とし、言い過ぎのものはバッジを下げる。確かめずに `must` を載せない。確かめた結果に合わせて `confidence` も付け直す（確かめられなかったものは 2 以下にして、人に判断を渡す）。

### 1-d. 再レビュー（前回投稿した後に PR が更新されたとき）

**ラウンド**: 投稿に成功すると、そのページの head がラウンドとして `$WORK/review.rounds.json` に確定する（ページのボタンはサーバが、会話からの投稿は Phase 4 の `record-post` が書く）。確定したページは読み取り専用になり、PR の head がそのラウンドの head から変わったら、次のラウンドとしてページを作り直す。投稿したかどうかは `review.rounds.json` で決める（無い前のページは `review.posted.json` から起こす。`review_store.read_rounds`）。

`content.json` に `previous_head`（確定した最後のラウンドの head）を入れる。前回の `content.json` の `ai_findings` は引き継がず、指摘は出し直す（次の 1 つ目）。ページに「前回から」タブが出て、前回からの差分と、前回付けた行コメントの行方（該当箇所が変わった / 別の箇所だけ変わった / 変わっていない）と作者の返信が並ぶ。人は GitHub を開かずに直り具合を確かめられる。

- 指摘は前回からの差分を中心に出す（前回と同じ指摘を繰り返さない。直っていない前回の指摘は「前回から」タブで見えるので、AI の指摘にはしない）
- 前回の head が履歴に無い（force push・rebase）ときは、タブにその旨が出る。ファイルのタブで全体を読む

## Phase 2: ページを組み立てて渡す

```bash
SKILL_DIR=<ワークスペース>/.claude/skills/pr-review
python3 "$SKILL_DIR/build-review-page.py" "$WORK/content.json" "$WORK/review.html"
```

- `ERROR: ... は差分に含まれない行です` → その指摘の `line` を差分の行に付け直す（または PR 全体への指摘にする）
- `WARN: どの step にも入っていない変更ファイル` → steps に足して再ビルド（読み漏れ防止）

ビルドできたら、サーバを `run_in_background` で起動し、出力ファイルの `READY` 行の URL を開く。起動したタスクの ID を控える（片付けで止める）。

```bash
python3 "$SKILL_DIR/serve-review-page.py" "$WORK/review.html"
# stdout: READY http://127.0.0.1:<port>/
#         STATE $WORK/review.state.json
open "<READY の URL>"
```

起動中は `~/.claude/pr-review/pages/` にページの URL が登録される（止めると消える）。factory のダッシュボードは、画面のデータ（`review.data.json`）が無い job の PR にだけ、このページへのリンクを出す。

ターミナルには次の形で短く返す（ページの中身を再掲しない）。

```
**レビューページ:** <URL>

AI の指摘 N 件（must X / ask X / …）を差分の行の下に出しています。採用 / 不採用を決め、差分の行をクリックすれば自分のコメントも書けます。
「投稿」タブで内容を確かめ、「PR に投稿する」を押せば投稿されます。
```

## Phase 3: 人が読む

**採否を決めている間に PR が更新されたら**（まだ投稿していない）、ページを新しい head に合わせて作り直す。投稿してラウンドが確定したあとの更新は、付け替えではなく 1-d の再レビューにする（ページは「ラウンド N の投稿のあと PR が更新されました」と出して、ランチャーへ移る）。

- ページは開いている間、2 分おきとタブに戻ったときにサーバの `GET /head` で PR の今の head を確かめる（gh は 60 秒に 1 回まで）。投稿が head の変化で断られたときも確かめ直す。変わっていれば上に帯を出して投稿を止め、サーバを `--rebuild-url <URL>` で起動していればその URL（定期タスクのランチャーの open の URL）へ移って作り直させる
- 作り直しは `rebase-review.py`。前の head から今の head までの差分で、AI の指摘と人の行コメントの行を付け替え、更新で増えたファイルを末尾の step「更新で増えたファイル」に入れて同じパスへ再ビルドする。指摘の並び順（採否が付いている id）は変わらないので、決めた採否は残る。state を書き換えるので、ページのサーバを止めてから呼び、終わったら起動し直す

```bash
python3 "$SKILL_DIR/rebase-review.py" "$WORK/content.json" "$WORK/review.html"
# 0: 作り直した / 2: 行そのものが変わった指摘がある / 3: force push・rebase / 4: ビルド失敗
```

0 以外なら、差分を読んで `content.json` を直す。並び順と件数は変えず、当てはまらなくなった指摘も消さずに近い差分の行へ付け直し、`why_html` に「PR の更新で当てはまらなくなった可能性」と書いて `confidence` を 1 にする。行が変わった人の行コメントは付け替えないので、投稿の前に「差分に無い行」として止まる（ページの「消す」で外すか書き直す）。


人がページを読んでいる間は待つ。催促しない。

- **調査の依頼**（「呼び出し元を調べて」等）には事実で答える
- **指摘の追加依頼**（「この観点でも見て」）には、指摘を `ai_findings` の**末尾に**足して同じパスへ再ビルドする。途中に挟むと、ページが振る id（並び順）がずれて、人が付けた採否が別の指摘に付く。サーバはリクエストごとに HTML を読み直すので、ブラウザのリロードで反映される（書いた内容も残る）
- **表示の不具合**も直して再ビルドする

## Phase 4: 投稿する

**ふつうはページの「PR に投稿する」ボタンで人が投稿する。** サーバ（`serve-review-page.py` の `POST /post`）が下の表と同じ組み立てで投稿し、head が変わっていないか・ページが見せた件数と合うかを確かめ、同じ head への 2 回目は確認してからにする。結果（種類・件数・URL と、投稿した原文 `review`・factory のページなら「このあと」`intent`）は `$WORK/review.posted.json` に追記し、計測（`metrics.py posted` 相当）も記録する。投稿したもの（`lines`・`ai`・`submit`）は state から外して `archived` に退避する（state は再ビルドで消えないので、残すと作り直したページの次の投稿に前の行コメントが混ざる）。差分に無い行への行コメント（前のラウンドのもの・作り直しで消えた行）があると投稿せず、ページに一覧と「消す」ボタンを出す。Claude は何もしなくてよい。ボタンで投稿したと言われたら、`review.posted.json` の最後の記録（`url`・件数）を読んで伝える。

ターミナルで「投稿して」と言われたとき（ページを開けない等）だけ、Claude が次の手順で投稿する。`$WORK/review.state.json` を読む。

| キー | 中身 | 投稿先 |
|---|---|---|
| `ai.<id>` | `{decision, badge, text}`。id は `ai_findings` の並び順で `a01`, `a02`, … | `decision == "accept"` のものだけ。`path` 付きは行コメント、無しは全体コメントの後ろ |
| `lines.<key>` | 人の行コメント `{file, line, side, badge, text}` | 本文があるものはすべて行コメント |
| `submit.main` | `{event, body}` | レビューの種類と全体コメント |
| `notes.<step>` | 自分用メモ | **投稿しない** |

**投稿前に確かめる:**

1. head が変わっていないか: `gh pr view $N -R $REPO --json headRefOid` がビルド時と同じか。変わっていたら行がずれうるので、投稿せずに人へ伝え、再ビルドするか聞く
2. 行: 人の行コメントの `file`・`line`・`side` が今の差分（`review.meta.json` の `diff_lines`）にあるか。無いもの（前のラウンドのもの）は GitHub が 422 で断るので、投稿せずに人へ伝え、消すか聞く
3. 件数: 「採用した AI の指摘 + 本文のある人の行コメント」= 投稿する行コメント数 + 全体コメントに回した数、になっているか
4. `self_pr` なら event は `COMMENT` に固定する

**本文の組み立て:** 各コメントの 1 行目にバッジ画像、1 行空けて本文。人の書いたもの・人が直した AI の文面は書き換えない（誤字の修正もしない）。

| badge | 1 行目 |
|---|---|
| must | `![must](https://img.shields.io/badge/review-must-red.svg)` |
| ask | `![ask-badge](https://img.shields.io/badge/review-ask-yellowgreen.svg)` |
| nits | `![nits-badge](https://img.shields.io/badge/review-nits-green.svg)` |
| imo | `![imo-badge](https://img.shields.io/badge/review-imo-orange.svg)` |
| next | `![next-badge](https://img.shields.io/badge/review-next-blueviolet)` |

全体コメントは `submit.main.body` に、採用した PR 全体への AI の指摘を（バッジ付きで）続ける。短く保ち、確認した事項の羅列は足さない。**AI 由来か人由来かは書かない**（作者に要るのは指摘の中身だけ）。

```bash
# $WORK/review-payload.json を組み立てて投稿する（特殊文字対策でファイル経由）
# {
#   "commit_id": "<ビルド時の headRefOid>",
#   "event": "COMMENT" | "APPROVE" | "REQUEST_CHANGES",
#   "body": "<全体コメント>",
#   "comments": [
#     {"path": "...", "line": 42, "side": "RIGHT", "body": "<バッジ>\n\n<本文>"},
#     {"path": "...", "start_line": 38, "start_side": "RIGHT", "line": 42, "side": "RIGHT", "body": "..."}
#   ]
# }
# side は R → RIGHT / L → LEFT
gh api --method POST "repos/$REPO/pulls/$N/reviews" --input "$WORK/review-payload.json" --jq .html_url
```

全体コメントも行コメントも空なら投稿しない（`APPROVE` だけのときは body 空で投稿してよい）。

投稿したら計測に記録し、投稿の記録とラウンドの確定を行う。`record-post` は `review.posted.json` に足し、`review.rounds.json` にラウンドを確定し、投稿した `lines`・`ai`・`submit` を state から `archived` へ移す（ページのボタンと同じ。サーバが動いていれば止めてから書き換える）。

```bash
python3 "$SKILL_DIR/metrics.py" posted --meta "$WORK/review.meta.json" --state "$WORK/review.state.json" --event <event> --url <html_url>
python3 "$SKILL_DIR/review_store.py" record-post "$WORK/review.html" --event <event> --url <html_url>
```

投稿したら、ターミナルに返すのは次だけ。

```
投稿しました: <html_url>
行コメント N 件（must X / ask X / …）・全体コメント あり/なし・種類 Comment
未判断のまま投稿しなかった AI の指摘: N 件
```

## 片付け

次のどちらかで、Phase 2 のサーバを `TaskStop` で止め、`$WORK` を削除する。

- `APPROVE` で投稿した
- 人が「承認した」「マージされた」と伝えた

`COMMENT` / `REQUEST_CHANGES` の後は止めずに残す（再レビューで同じページと書き込みを使う）。再レビューでは `content.json` を差分の更新に合わせて直して再ビルドする。

## 計測

ビルド（ラウンド・大きさを本体 / テスト / migration / 新規ファイルに分けて・変更した領域・要件の出どころ・AI の指摘の観点・業務領域・確信度・迷いの理由）、ページの操作（開いた回数・実働時間とそれをどの step のファイルで使ったか・タブ移動・採否と決めるまでの時間・行コメント）、投稿（種類・採否の数・直した数・人が足したコメントの場所とバッジ）を `metrics.py` の SQLite に貯める。本文は保存しない。

集計では、AI が判断しづらい領域（確信度の低い指摘・人が足したコメントが多い業務領域とファイルの領域）、大きさごと・領域ごとの 100 行あたりの実働時間、観点ごとの採用率、確信度が低い理由を出す。集計は `python3 "$SKILL_DIR/metrics.py" report --days 30`。

## 守ること

- **採用されていない AI の指摘を投稿しない。** 未判断は「投稿しない」として扱い、件数だけ伝える
- **人の書き込みを落とさない。** 本文のある行コメントはすべて投稿する。件数を突き合わせてから投稿する
- **ページの外で採否を聞かない。** 指摘の中身は図と根拠付きでページにあり、そこで決めてもらう。AskUserQuestion は対象リポの特定のような 1 行で分かる分岐だけに使う
- **ページの本文（要件・全体像・step の説明）に評価を書かない。** 評価は AI の指摘の欄にだけ書く（どこからが AI の意見か、人が区別できるように）
- 機密情報（認証情報・顧客の個人情報）を `content.json`・指摘本文・投稿に書かない
