# プロトタイプ用のモックの土台

BE を起動せずに FE をモックデータで起動し、画面を触って仕様を擦り合わせるための土台。**チームのリポには入れない**（`proto/` ブランチの worktree に当てて使い捨てる）。

factory-design の D2-P（プロトタイプで擦り合わせる）と R3 で使う。流れは `.claude/skills/factory-design/plan.md` の D2-P、SAMPLE の手順は `products/sample-product/design/prototype.md`。


## Console（web-console）

```bash
# 1. 使い捨ての worktree（develop 起点）
cd repos/web-console && git wt proto/<slug> origin/develop
# 2. 土台を当てる（proto/ ブランチ以外には当たらない）
scripts/prototype-kit/web-console/apply.sh <worktree>
# 3. node_modules はメインのチェックアウトから借りる（npm ci を省く）
ln -s <web-console のメイン>/ConsoleApp/node_modules <worktree>/ConsoleApp/node_modules
# 4. 起動（初回ビルド 10 秒ほど。ポートはブランチごとに決まる → scripts/dev/wt.sh status）
scripts/dev/wt.sh up --mock <worktree>
```

- `http://localhost:<14200+n>/manage/home` などを直接開く（ログイン画面を通らない）
- 既存ファイルの変更は `main.ts`（2 行）と `angular.json`（`mock` 構成）だけ。通常のビルドではモックのコードは入らない
- 画面用のモックは `src/mock/handlers/screens.ts` に足す。定義の無い API は「200 + `{}`」で返り、コンソールに `[mock] 未定義の API` と出る
- 動かないもの: Google Maps は外部読み込み（ネットワークがあれば出る）

## 画面の確認（エージェントも使う）

```bash
scripts/prototype-kit/shot.sh http://localhost:<14200+n>/manage/home /tmp/home.png
```

1 画面のスクリーンショットと、未定義の API・エラーの一覧を出す。未定義の API の一覧が、その画面のために足すモックのリストになる。

操作を伴う確認と、人に渡す操作マニュアルは `manual/`（Playwright。[manual/README.md](manual/README.md)）。

## web-app（web-app）


```bash
# 1. 使い捨ての worktree（develop 起点）
cd repos/web-app && git wt proto/<slug> origin/develop
# 2. 土台を当てる（proto/ ブランチ以外には当たらない）
scripts/prototype-kit/web-app/apply.sh <worktree>
# 3. 依存を入れる（メインのチェックアウトに node_modules があれば Console と同じく symlink で借りてもよい）
cd <worktree>/sample-product-web-app && npm ci
# 4. 起動（.env は触らず、環境変数 NEXT_PUBLIC_SAMPLE_MOCK=1 で有効にする。ログは .dev/logs/<n>-web-app.log に出るので manual.mjs の --server-log に渡す）
scripts/dev/wt.sh up --mock <worktree>
```

- BE への呼び出しは全部 `src/libs/Axios.ts` と `member-http-client.ts` の 2 つの axios を通る。その 2 つのアダプタを差し替えるので、getServerSideProps（SSR）とブラウザの両方が同じ定義で返る
- 既存ファイルの変更は、この 2 ファイルの末尾 2 行ずつだけ。`NEXT_PUBLIC_SAMPLE_MOCK=1` が無ければ何もしない
- 画面用のモックは `src/mock/handlers/screens.ts` に足す。定義の無い API は「200 + `{}`」で返り、`[mock] 未定義の API: GET api/... [SSR]` のように出る（SSR 分は dev サーバのログ、CSR 分はブラウザのコンソール）
- `base.ts` にはトップページの 2 本（件数・エリア）と、全ページで呼ばれる `api/release_toggle_states/` を入れてある
- 日本地図（トップ・エリア）は 7 エリアすべてが無いと SSR が落ちるので、エリアのデータは `data/area.ts` に全エリア分を置いている
- 例: 東京のエリアページ（`/area/tokyo`）は SSR で 3 本（エリア・路線・サンプル施設一覧）が未定義だと 404 になる。ページを作るときはこの 3 本を足す
