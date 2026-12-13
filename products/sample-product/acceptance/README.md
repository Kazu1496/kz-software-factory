# sample-product の検証の手順

BE・Console・web-app をローカルで起動し、利用者と同じ操作で動かして証拠を残す手順。受け入れテスト（`acceptance-runner`）と機能マップの手入れ（`harness-loop` の `feature-map`）が読む。書き方の正は `products/acceptance-map.md`。機能ごとの行き方・操作は [features/README.md](features/README.md)。


## 起動

- 起動は必ず `scripts/dev/wt.sh`（`npm run dev`・`ng serve`・`manage.py runserver` を直接起動しない）。ブランチ名ごとにスロット n が決まり、BE `18000+n`・Console `14200+n`・web-app `14400+n`・開発 DB `sample_dev_<ブランチ>` が分かれる
  - factory の accepting: `job env <job> up` が env アダプタ経由で起動し、URL を `env.md` に書く。runner は起動・停止しない
  - 機能マップの手入れ: 検証用のブランチ `verify/feature-map`（3 リポとも `origin/develop` から `git wt verify/feature-map origin/develop`）で `scripts/dev/wt.sh up verify/feature-map`
- 初回は共有の開発 DB の複製と migrate で数分かかる。`wt.sh up` が戻り、`wt.sh status` で 3 つとも「起動中」になったら次の健康診断へ
- 停止: `scripts/dev/wt.sh down <ブランチ>`（DB とスロットは残る）。スロットごと消すのは `destroy`

## 健康診断

```bash
products/sample-product/acceptance/doctor.sh <ブランチ> [<リポ>...]
```

- 読むだけ。スロットがあるか・各ポートの持ち主がそのブランチの worktree のプロセスか・HTTP の応答（BE `/admin/login/`・FE `/` が 200）・各 worktree のブランチとコミットを見る。0 なら動かしてよい、1 なら NG 行の理由を見る
- 別の worktree（このワークスペースの `.claude/worktrees/` など）から流すときは、本体の状態を `FACTORY_WT_SLOTS=<本体>/.dev/slots.tsv` で渡す
- 最初の操作の前と、操作が失敗したあとに流す。健康診断が通るのに画面が固まっているときは、ログインし直すか `down` → `up`

## 操作

- Playwright（インストール済みの Chrome）で、`scripts/e2e/lib.mjs` を使う。使い方は `scripts/e2e/README.md`
  - `openSession({ loginUrlFile })` でログイン済みのページを受け取り、1 回の確認では 1 つのブラウザを使い回す（同じ MEMBER でログインし直すと前のセッションが切れる）
  - 観点は `runCases(page, <証拠の場所>/shots, [{ no, run }])` で流す。待つのは要素か API の応答（`waitFor`・`waitForResponse`）で、決め打ちの秒数にしない
  - web-app はページを開くたびに `hideDevOverlays(page)`
- Console のログイン: E2E 専用の MEMBER（`product.json` の `accept.login_account`。`E2E-` で始まる）のログイン URL を、パックの login アダプタで発行する。統合ブランチの開発 DB にその MEMBER が無ければ、アダプタが作る（既存の MEMBER は変えない）

  ```bash
  sh products/sample-product/adapters/login.sh <BE のブランチ> E2E-factory http://localhost:<14200+n> <書き先のファイル>
  ```

  URL の中身は画面・報告に書き写さない
- ハンドルは表示の文言・placeholder・role（`getByRole`・`getByPlaceholder`・`getByText`）で取る。座標・`nth`・id に頼らない（Console は id の重複がある）

## 証拠

- 置き場所: factory では `acceptance/round-<N>/`（`shots/` と `result.md`）。手入れのループでは `<ワークスペース>/.dev/feature-map/<YYYY-MM-DD>/`（`shots/` と `result.json`。コミットしない）
- 基準:
  - 利用者と同じ道を通る（メニュー・ボタン・URL から入る）。内部の API を直接叩いて画面の代わりにしない
  - 操作と、その結果の状態の両方を残す（押す前に何が見えていて、押したあとに何が変わったか）
  - 見た目と一緒に、呼んだ API（パス・クエリ・ステータス）を確かめる。「0 件の文言が出た」だけでは、検索が走ったことの証拠にならない画面がある
  - モックは、本番でも外部との境目になっているものだけ（`wt.sh` の銀行マスタのモック :17900）。ローカルの BE には Celery のワーカーが無く、メールや非同期の処理は画面では確かめられない（BE のテストで確かめる）
- スクリーンショットは 1 観点 1 枚。NG のときだけ全画面を足す

## 後片付け

- 自分が開いたブラウザを `browser.close()` で閉じる。プロセス名でまとめて止めない
- 作ったデータ（`E2E-` 付き）は結果に書く。既存のデータは変えない（変えたら変更前の値を書いて戻す）
- 起動を止めるのは起動した人だけ: factory は `job env <job> down`、手入れのループは `scripts/dev/wt.sh destroy verify/feature-map`（スロットは 15 枠しかないので、開発 DB ごと消して空ける）
- 後片付けは証拠を消さない。止めたあとに、証拠の場所に `shots/` と結果のファイルが残っていることを確かめる
