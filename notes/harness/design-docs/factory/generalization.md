# factory の汎用化（エンジンとプロダクトパック）

> [README](README.md) に戻る

## 目的

- 開発の回し方を factory に統一する。範囲は**設計から PR まで**。旧フロー（factory-environment）と secondary-workflow は役目を終えたら外す
- factory はプロダクトを問わず動く**エンジン**にする。プロダクトの知識とルールは**プロダクトパック**として外から注入する
- 対象リポにすでにあるルール（CLAUDE.md・rules 等）は、パックに写さずに、その場で読みに行く

## 決めたこと（架空の例。利用先で確認する）

| 論点 | 決定 |
|---|---|
| パックの置き場所 | このワークスペースの `products/<名前>/`。対象リポに定義済みのルールは、パックから**読みに行く場所を指す**（写さない） |
| 実装担当（builder） | 汎用の builder 1 つ。リポごとの規約・手順は、パックの playbook をプロンプトで読ませる |
| 統一の範囲 | 設計（R 工程〜plan〜設計ゲート）から PR まで。旧フロー と secondary-workflow は退役 |
| 順番 | SAMPLE をパックに切り出して今の動きを保つ → sample-secondary のパックを足して汎用性を確かめる |
| スキルの名前 | `factory`（`/sample-factory` から改名。設計セッションは `factory-design`） |
| 共通ルール（②） | 当面はこのワークスペースの `rules/` で育てる。将来は 1g-dotagent の共有 rules と一致させる（今は揃えない） |
| sample-secondary の受け入れテスト | env アダプタは後で作る。それまで sample-secondary の job は受け入れテストを飛ばす |

## 今どこが SAMPLE に結び付いているか

| 場所 | SAMPLE 固有のもの |
|---|---|
| `factory/bin/job`・`gate`・`hook` | ID の形（`TASK-\d+`）、ブランチ名（`release\|feature/TASK-`）、起点（`origin/master\|develop`）、設計資料の場所（`notes/sample-product/design-docs`）、FE のリポ名、「backend なら Red 先行・テスト DB・trace-ac」、wt.sh のポート、E2E 用の MEMBER とログインリンク |
| `factory/config.json`・`checks/` | リポの一覧・テストの glob・保護パス・リポごとのチェック |
| 実装エージェント | `sample-be`・`sample-fe-console`・`sample-fe-web-app`（各 200〜300 行の SAMPLE の規約と手順） |
| レビュー | `factory-review-code` が `sample-review` の観点を読む。security の勘所（請求・精算・仕訳、外部連携） |
| 設計 | 旧フロー の `requirements.md`（R 工程）・`workflow.md`（W1〜W2）・`templates.md`、`pdm-agent`（Confluence・Jira の場所） |

## 全体像

```
┌─ エンジン（プロダクトの名前を持たない）──────────────────────┐
│ factory/bin/*   状態機械・gate の枠・問いのループ・承認・ダッシュボード   │
│ .claude/agents/ factory-builder・factory-review-*・approver・accept-*    │
│ .claude/skills/factory/        オーケストレーター（今の sample-factory）     │
│ .claude/skills/factory-design/ 設計セッション（R 工程〜設計ゲート）      │
│ rules/          共通ルール（プロダクトを問わない。1 ルール 1 ファイル）   │
└───────────────┬────────────────────────────────┘
                │ job が使うパックと版を固定して読む
┌───────────────▼─ products/<名前>/ ──────────────────────┐
│ product.json   ID・ブランチ・リポ・設計資料の場所・アダプタ・影響面・継承 │
│ rules/         プロダクト単位のルール（1 ルール 1 ファイル）              │
│ playbooks/     リポごとの実装の約束（今の sample-be.md 等の中身）           │
│ review/        レビューの観点・security の勘所・approver の ESCALATE 条件 │
│ design/        PRD・plan のテンプレート、要件の出どころ（Confluence 等）  │
│ adapters/      env（画面の起動）・testdb・login・checks/<repo>.sh        │
└───────────────┬────────────────────────────────┘
                │ repo_rules が指す場所を、その場で読む
        対象リポ: CLAUDE.md・AGENTS.md・.claude/rules・<app>/rules・PR テンプレート
```

## プロダクトパック

### product.json（例: sample-product）

```json
{
  "name": "sample-product",
  "ticket": {"pattern": "TASK-\\d+", "design_docs": "notes/sample-product/design-docs"},
  "branch": {"pattern": "(release|feature)/{ticket}(-[a-z0-9-]+)?", "bases": ["origin/master", "origin/develop"]},
  "knowledge": ["notes/sample-product/glossary.md", "notes/sample-product/domain/", "notes/sample-product/architecture/"],
  "repos": {
    "backend": {
      "path": "repos/backend", "role": "be",
      "test_globs": ["*/tests/*", "test_*.py"], "protected_paths": [".github/*", "pyproject.toml", "uv.lock"],
      "red_first": true, "trace_ac": true, "test_db": true,
      "playbook": "playbooks/backend.md",
      "repo_rules": ["CLAUDE.md", ".claude/skills/*/SKILL.md"],
      "pr_template": ".github/pull_request_template.md"
    },
    "web-console": {"path": "repos/web-console", "role": "fe", "...": "..."}
  },
  "adapters": {"env": "adapters/env.sh", "testdb": "adapters/testdb.sh", "login": "adapters/login.sh"},
  "accept": {"login_account": ""},
  "surfaces": {"money": "請求・精算・仕訳・割引計算", "external": "メール配信・外部カレンダー"}
}
```

- **アダプタは無くてよい**。`env` が無いパックは受け入れテストの工程を飛ばす（approver はそれだけを理由に ESCALATE せず、画面は人の PR レビューで見ると書く）。`testdb` が無ければテスト DB を用意しない
- アダプタは決まった引数と出力で呼ぶ（`env.sh up <ブランチ> <リポ...>` が `repo=URL` を 1 行ずつ出す、など）。エンジンはポート番号やログインの仕組みを知らない
- `checks/<repo>.sh` は今の `factory/checks/` をパックに移したもの。gate は**ワークスペース側（main の版）**を流す決まりのまま

### ルールの層（共通とプロダクト単位を分ける）

開発のルールは 4 つの層に分けて定義し、job がタスクごとに重ねて渡す。

| 層 | 置き場所 | 中身の例 |
|---|---|---|
| ① エンジンの約束 | `.claude/skills/factory/builder.md` ほか | factory の中での振る舞い: コミットする、担当パスの外を触らない、問いは Q-n で出して止まらない、build.md の書式 |
| ② 共通ルール | `rules/`（ワークスペース直下） | プロダクトを問わない開発のルール: コメントの書き方、テストの層の分け方、PR の説明はテンプレートに沿う、秘密情報・個人情報、共通化は同じ処理だけ、既存実装にならう |
| ③ プロダクトのルール | `products/<名前>/rules/`・`playbooks/` | そのプロダクトの業務の勘所・設計の決まり: 例）SAMPLE のタスク情報は TaskRepository 経由、tasks の新規はオニオン、入力上限は BE にそろえる |
| ④ 対象リポのルール | 各リポの `CLAUDE.md`・`AGENTS.md`・`.claude/rules/**`・`<app>/rules/**` | リポが自分で持つ規約。写さずに `repo_rules` で場所を指して読む |

- **ルールのファイルは 1 ルール 1 ファイル**で、先頭に当てはまる範囲を書く。job は範囲に合うものだけを渡す

```markdown
---
applies_to: {role: [be], stage: [build, review]}   # 役割（be / fe / design）と工程（design / build / review）
---
# テストの層の分け方
View のテストはリクエストとレスポンスだけ。データの変更は usecase / service のテストで確かめる。
```

- **同じルールを builder とレビュアーの両方に渡す**（`stage` に build と review）。レビューの観点が「ルールに沿っているか」で揃う
- **プロダクトは別のプロダクトを継承できる**（`product.json` の `"extends": "sample-product"`）。sample-secondary は SAMPLE を履歴ごとフォークしたプロダクトなので、SAMPLE の ③ を引き継ぎ、文言（サンプル施設→拠点 等）や固有の追加分だけを持つ。継承元のルールを打ち消すときは、同じファイル名で `disabled: true` を置く
- 今メモリ（`~/.claude/projects/.../memory/`）にある「働き方への指示」のうち、開発のルールに当たるもの（テストの層・共通化・既存実装にならう 等）は ② か ③ に移す。メモリはエージェントに渡らないので、factory の builder には効いていない

**渡し方**: builder とレビュアーは、プロンプトのヘッダーの `Rules:` に並んだファイルを最初に読む。並べるのはエンジン（`job` がタスクの worktree で ④ の glob を解決し、②③ を `applies_to` で絞る）。サブエージェントはワークスペースを作業場所にして動くので、worktree の CLAUDE.md は自動では読まれない。だから明示して読ませる。

**食い違ったとき**:

- 進め方（コミットするか・人の確認で止まるか 等）は ① が勝つ
- コードの中身は **④ ＞ ③ ＞ ②** の順に強い。ただし食い違いを見つけたら、黙って選ばずに問い（Q-n）に出す（どちらかのルールが古い合図なので、人が直す）

### playbook に残すもの・消すもの

今の `sample-be.md` 等から、次のように分ける。

| 中身 | 行き先 |
|---|---|
| リポの CLAUDE.md の要約（「BE 実装の規約」等） | 消す（原典を `repo_rules` で読ませる） |
| ワークスペースで育てた勘所（テスト対応表・FE連携メモの書式、Figma の見方、よくある失敗） | playbook |
| 人の確認で止まる・未ステージで返す・メインに報告する | 消す（factory ではエンジンの約束が決める） |
| TDD の手順・Red 先行 | エンジンの約束（`red_first` のリポだけ） |

## 設計セッション（factory-design）

旧フロー の R 工程・W1〜W2・W2-P・W2-S を、プロダクトを問わない手順にまとめる。プロダクトの違いはパックの `design/` から読む。

- R 工程（PRD・SRS のドラフト）→ work に分ける → plan（AC・タスク分割・API 項目・影響面）→ プロトタイプ（パックに `env` のモックがあれば）→ 設計 OK → `job create`
- `pdm-agent` は汎用の相棒にし、要件の出どころ（Confluence のスペース・Jira のプロジェクト）は `design/sources.md` から読む
- W4.8（テストチケット）・W5（E2E シナリオ・振り返り）は、PR のあとの手順として factory-design の後半に置く

## エンジンの変更

- `job create <チケット>/<slug>`: チケットの形からパックを選ぶ（パック同士のチケットの形は重ねない。2 つに合えば拒否）。job.json に `product` と、パックの版（`product_version`: ワークスペースのコミットと、パックに未コミットの変更があるか）を記録する
- 読めないパック（product.json が壊れている）は飛ばし、ほかのプロダクトの job は止めない。そのチケットの job だけが「合うパックが無い（読めないパックがある）」で拒否される
- `FE_REPOS`・`"backend"` の決め打ちをやめ、`role` と `red_first`・`trace_ac`・`test_db` のフラグで判断する
- 設計ゲートの「FE だけの job は拒否」は、`env` アダプタがあるパックだけに掛ける
- ダッシュボード・コストはそのまま（job の置き場所はパックの `design_docs` から集める）

## 作る順番

| 段 | 中身 | 終わりの判定 |
|---|---|---|
| G1 | エンジンから SAMPLE の決め打ちを抜き、`products/sample-product/product.json` とアダプタに移す。スキルを `sample-factory` → `factory` に改名 | 今のテスト 75 件が通る。練習 job が今と同じに回る |
| G2 | 汎用の `factory-builder`。sample-be 等を playbook に分け、`repo_rules` を読ませる。ルールの層（`rules/` と `products/<名前>/rules/`、`applies_to`）を作り、メモリの開発ルールを移す。レビューの観点をパックへ | 練習 job（BE＋Console）が新しい builder で通る |
| G3 | `factory-design`（設計セッション）。旧フロー の設計工程とテンプレートを移し、旧フロー を退役 | 本物の work を 1 つ、設計から PR まで factory で通す |
| G4 | `products/sample-secondary/`（`extends: sample-product`。env アダプタ無しで始める）。secondary-workflow を退役 | sample-secondary の練習 job が受け入れテスト抜きで PR まで通る |
| G5 | README・CLAUDE.md・ダッシュボードの表記を直す（スキル名の `factory` への改名は G1 で行う） | — |

## 後でやること

- sample-secondary の env アダプタ（wt.sh の sample-secondary 版）。できたら `products/sample-secondary/product.json` の `adapters.env` に足すだけで受け入れテストが入る
- 共通ルール（②）と 1g-dotagent の共有 rules を一致させる
