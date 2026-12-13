# 操作マニュアルの自動作成

手順書（JSON）を Playwright で実行し、手順ごとのスクリーンショット付きの `manual.md` を作る。手順を最後まで実行できたか・未定義の API・エラーも一覧にするので、プロトタイプの確認（センサー）を兼ねる。


## 準備（初回だけ）

```bash
cd scripts/manual && npm install   # playwright-core だけ。ブラウザはインストール済みの Google Chrome を使う
```

## 使い方

```bash
node scripts/manual/manual.mjs <手順書.json> <出力ディレクトリ> [--server-log <dev サーバのログ>] [--video]
```

- 出力: `<出力ディレクトリ>/manual.md` と `step-NN.png`（失敗した手順は `step-NN-failed.png`）
- 終了コード: 0 = 全手順を実行でき、エラーなし / 1 = 失敗した手順かエラーがある / 2 = 手順書の形式エラー
- 未定義の API は終了コードに含めない（一覧だけ出す）。モックを足す候補として使う
- `--video` を付けると、手順を通しで録画して `manual.webm`（手順の見出しが章）・`poster.jpg`・`manual.marks.json` と、動画と静止画を 1 枚にした `manual.html` も作る。ステークホルダーへの共有（factory-design の D2-S）と利用者向けの操作マニュアル用。入力は 1 文字ずつ打ち、操作の前に対象を枠で示す。最初の `goto` は録画しない。通信待ちで 5 秒を超えて止まった区間は 3 秒に詰める。失敗した手順があると動画は作らない
- `manual.html` は外部の読み込みをしないので、`manual.webm`・`poster.jpg`・`step-NN.png` と一緒にそのまま Artifact に載せられる（公開はメインが行う）
- web-app の getServerSideProps で呼ばれた API はブラウザに出ない。dev サーバの出力をファイルに書き出しておき、`--server-log` に渡すと、実行中に追記された `[mock] 未定義の API ... [SSR]` も一覧に入る

## 手順書

```json
{
  "title": "項目グループにオプション料金を登録する",
  "description": "（任意）マニュアルの冒頭に出す説明",
  "baseUrl": "http://localhost:14201",
  "localStorage": { "mock:permissions": "example_viewer" },
  "ignoreConsole": ["無視するコンソールエラーの正規表現"],
  "steps": [
    { "caption": "項目グループの詳細を開く", "goto": "/manage/catalogitem_division", "expect": "text=項目グループ詳細" },
    { "caption": "オプション料金を入力する", "ac": "AC-1", "fill": { "locator": "#sample_option", "value": "3000" } },
    { "caption": "「保存」を押す", "ac": ["AC-1", "AC-2"], "click": "role=button[name='保存']", "note": "保存後に一覧へ戻る" }
  ]
}
```

| 項目 | 内容 |
|---|---|
| 操作（1 手順にちょうど 1 つ） | `goto`（パス）/ `click`（ロケータ）/ `fill` {locator, value} / `select` {locator, value} / `press` {locator, key} / `wait`（ミリ秒） |
| `caption` | 見出しになる説明（必須） |
| `ac` | 対応する受け入れ条件の ID（plan の `## 受け入れ条件`）。見出しに「（AC-1）」と出る |
| `expect` | 操作のあと、このロケータが見えるまで待つ。見えなければ失敗 |
| `expectHidden` | 操作のあと、このロケータ（配列で複数可）が見えていないこと。見えていれば失敗（「ボタンが出ない」などの確認） |
| `expectUrl` | 操作のあと、URL のパスがこれになるまで待つ（画面の移動を伴う `click` に付ける） |
| `highlight` | 赤枠で囲む要素。省略すると `click` / `fill` / `select` の対象を囲む |
| `note` | 画像の下に出す補足 |
| `fullPage` / `timeout` / `settle` | ページ全体を撮る / 待ちの上限（既定 30 秒。dev サーバは初めて開くページをその場でコンパイルするため）/ 操作後の待ち（既定 400ms） |

- `baseUrl` は `scripts/dev/wt.sh status` に出るその worktree のポート（Console 14200+n / web-app 14400+n。例の 14201 / 14401 はスロット 1 のとき）
- 日付は今日から決める書き方が使える: `{{today}}` / `{{today+30d}}` / `{{today-1d}}` / `{{today+6m}}` / `{{monthEnd+1m}}`（その月の末日）。末尾に `:slash` で `YYYY/MM/DD`（無ければ `YYYY-MM-DD`）。固定の日付は日が経つと最短日などの条件から外れて通らなくなる
- ロケータは Playwright の書き方（`text=保存`、`role=button[name='保存']`、CSS、`.sidebar-nav >> text=拠点・サンプル施設管理` など）
- `localStorage` は画面のスクリプトより先に入る。Console のモックの権限の切り替えはこれで行う

### 本実装の画面で使うときの項目（手順書の最上位）

| 項目 | 内容 |
|---|---|
| `login` | `{ "urlFile": "<scripts/e2e/login-link.sh が書いたファイル>" }` か `{ "url": "..." }`。手順の前にこの URL を開いてログインする（手順にも動画にも入れない） |
| `mask` | `[{ "from": "<MEMBER の会社名>", "to": "動作確認サンプル組織" }]`。画面に出る文字を置き換える。共有する動画・画像に、動作確認に使った MEMBER の名前や個人名を残さない |
| `block` | 止める送信先の正規表現（追加分）。GA・GTM・Zendesk は既定で止める（Console はログイン URL を GA に送るため） |
| `viewport` | 画面の大きさ。既定は 1440×900、`--video` のときは 1280×860 |

## 案を並べる（compare.mjs）

プロトタイプを 2〜3 案作ったとき（factory-design の D2-P「案を並べる」）に、案ごとの操作マニュアルを 1 枚に並べた `compare.html` を作る。比べる軸の表と、案ごとの動画（`--video` で作っていれば）・手順の画面を横に並べる。

```bash
node scripts/manual/compare.mjs <compare.json>   # compare.html は compare.json と同じフォルダに書く
```

- 終了コード: 0 = 作れた / 1 = 案の `manual.md` が無い（先に案ごとに `manual.mjs` を流す）/ 2 = compare.json の形式エラー
- 外部の読み込みはしない。Artifact に載せるときは `compare.html` を本体に、案のフォルダの `manual.webm`・`poster.jpg`・`step-NN.png` を同じ相対パスで `files` に載せる

```json
{
  "title": "更新登録の入り口（案の比較）",
  "question": "更新登録をどの画面から始めるか",
  "description": "（任意）見てほしい点・フィードバックの返し方",
  "axes": ["操作の手数", "誤操作の起きにくさ", "既存の画面とのそろい"],
  "recommend": "a",
  "variants": [
    { "id": "a", "name": "案 A: 項目詳細のボタン", "dir": "a", "idea": "項目詳細から 1 件ずつ登録する",
      "axes": { "操作の手数": "3 クリック", "誤操作の起きにくさ": "確認モーダルあり" } },
    { "id": "b", "name": "案 B: 一覧で選んで一括", "dir": "b", "idea": "項目一覧でチェックして一括で登録する",
      "axes": { "操作の手数": "2 クリック＋選択" } }
  ]
}
```

| 項目 | 内容 |
|---|---|
| `title` / `question` | 見出しと、この比較で決めたいこと（必須） |
| `axes` | 比べる軸（必須）。案を作る前に決めたもの |
| `variants` | 2〜3 案。`id`・`name`・`dir`（`manual.mjs` の出力先。compare.json からの相対パス）・`idea`（案の方針 1 行）は必須。`axes` は軸ごとの見え方（事実で書く。空なら「—」） |
| `recommend` | （任意）推す案の `id`。表に「推す案」と出る |
