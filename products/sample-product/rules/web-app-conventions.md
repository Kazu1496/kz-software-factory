---
applies_to: {role: [fe], stage: [build, review]}
---
# sample-product-web-app（募集サイト PC）のアーキテクチャ・コーディング規約
web-app のタスクだけに当てはまる（Console（web-console）は対象外）。出どころ: Confluence「SampleProductCustomerPCの開発に必要な情報」（5968855045）の子ページ（各節に page id）。Confluence は 2024-03 ごろの記述が多いため、origin/develop（架空の例。利用先で確認する）と照らして食い違いを注記した。食い違うときはコード（と lint）を正とし、迷ったら問いに出す。
リポ側の決まり: 依存の向きと Effect の書き方は `.eslintrc.js` と `rules/`（カスタムルール）が機械的に止める。PR の見出しは `docs/pull_request_template.md`。ここに写さない。

## アーキテクチャ（ディレクトリの役割・依存の向き・置き場所）（6525944035・6126501912）
- `src/pages/**` にはルーティングと `getServerSideProps` 等の宣言だけを書き、ロジック・パラメータ変換・API 呼び出しを書かない。処理は `src/features/pages/<path>/<Path>/contextToParams.ts` の `apiContextToParams` に委ね、Props の型もそこで定義する（循環 import を避けるため）
- 新しいページは SSR（`getServerSideProps`）で作る。SSR でリダイレクトしているため（現状 `getStaticProps` は 404.tsx だけ）
- `pages` が import してよい `features/pages` は、同じパスに対応するフォルダのものだけ（例: `pages/line/.../[line-name]` → `features/pages/line-name/LineName`）
- 層の依存は下向きだけ: `pages` → `features/pages` → `shared-features` → `parts/wrapped` → `parts/combinations` → `parts/primitives`。上向きの import は lint（`rulesdir/no-shared-features-dependency`）で落ちる
- コンポーネントの置き場所は次で決める: 1 ページ専用 → `features/pages/<path>/<Child>/`、ドメイン知識あり・再利用 → `shared-features`、ドメイン知識なし・複数要素 → `parts/combinations`、単一要素 → `parts/primitives`、外部 UI ライブラリを包む → `parts/wrapped`
- 1 ページ専用でも、読みやすさのため子コンポーネントに切り出し、`features/pages/<path>/<ChildName>/` に置く
- コンポーネントは `<kebab-name>/<PascalName>/` に `index.tsx`（公開だけ）・`<PascalName>.tsx`・`<PascalName>.css.ts` を置く（現状のコードと食い違い: Confluence は `.css.tsx`・parts は `<parts-name>.tsx` と書くが、実際は `<PascalName>.css.ts`・`<PascalName>.tsx`）
- メインコンポーネントは同じ階層のサブコンポーネントに依存してよい。サブ同士・メインからサブのサブへの直接依存は避ける（そうなったら `shared-features` へ移すか、kebab フォルダを掘って入れ子にする）
- コンポーネント専用のロジック（フォームのロジック・スキーマ等）は `<PascalName>/logic/` に置く（現状のコードと食い違い: Confluence の `{feature-name}/hooks/{FeatureName}/logic/` は使われておらず、実際は `<PascalName>/logic/formLogic.ts` 等）
- 複数コンポーネントが使う共通ロジックは `src/shared-features/logic/`、SSR で使うものは `src/shared-features/logic/server-side-service/` に置く。`src/service/` は廃止済みで作らない
- サーバー専用モジュール（`server-side-service/geocoding` 等、キーを使うもの）を `contextToParams.ts` 以外から import しない（lint の `no-restricted-imports` で止まる）
- 汎用の custom hook は `src/hooks/`、どのプロジェクトでも使える汎用関数は `src/utils/`、外部ライブラリの設定は `src/libs/` に置く
- 定数は `src/constants/` に種類ごとのファイルで置く（現状のコードと食い違い: Confluence の `src/shared-features/constants/` は存在しない）
- `shared-features` は `responsive/`・`pc-only/`・`sp-only/`・`logic/` の下に `<kebab-name>/<PascalName>/` で切る。新規は PC・SP 両対応なら `responsive/` に置く（現状のコードと食い違い: Confluence の「ドメイン名 > 抽象コンポーネント名 > 具象」の切り方は使われていない）
- 新しいデザイン（デザインシステム）の部品は `src/transition-design/parts/` にある。既存画面は従来の `src/parts`、どちらを使うかは周りのコードと Figma に合わせ、迷ったら問いに出す（Confluence に記載なし。2024-08 から導入）

## コーディング規約（6525060576・6126239952・6184206377）
- フォルダは kebab-case、コンポーネントフォルダと FC 名は PascalCase。文字列はダブルクオート（prettier 設定済み）
- class コンポーネントを使わない。FC はアロー関数で書く（lint で強制）
- Props には必ず型を付け、コンポーネントのファイル内で `type` で定義する。他層の Props 型の import は許可の表に従う（`features/pages` は `features/pages`・`shared-features`・`contextToParams` から可、`parts` や API の型は不可。`shared-features`・`parts` は自分の層の中だけ）
- `const` を使い、`var` は使わない。`let` はスコープを小さく（関数を分ける）
- `any` と `as` は避ける。直和型で表し、API の取りうる型を洗い出す。やむを得ず使うときは理由をコメントに書く（現状のコードと食い違い: `any`・`as` は既存に多数あり、`no-explicit-any` も warn 止まり。新規のコードで増やさない）
- non-null assertion（`!`）を使わない（lint で error）
- 推論できる型は書かなくてよいが、関数の戻り値の型はできる限り明示する
- 関数・コンポーネントに JSDoc を書く。public は「何をするか・使う場面・注意（副作用）・引数・戻り値」、private は「何をするか・注意」。型はコメントでなく型で書く
- 考えて決めたところには why / why not のコメントを残し、what は文中に書かない
- 1 ファイル 300 行まで（lint の `max-lines`）。超えるならコンポーネント・ロジックを切り出す
- `useEffect` 等の Effect 系フックのコールバックはブロック文で書く（式形式だと戻り値が cleanup 扱いになる。lint `rulesdir/require-effect-block-body`）
- CSS は vanilla-extract で `*.css.ts` に書き、`className` に渡す。複数・条件付きの適用は `clsx`、値の出し分けは `styleVariants`（`.css.ts` 内で条件分岐して `style` を返す関数は期待どおり動かない）
- style モジュールは同じ階層のコンポーネントからだけ参照する
- 色・フォントサイズは `src/styles/theme.css.ts`（新デザインは `src/styles/transition-style/` のトークン）の定数を使い、足りなければそこに足す（現状のコードと食い違い: Confluence の `src/styles/theme.ts` は無く、`theme.css.ts`）
- PC・SP の出し分けは `src/styles/responsive.ts` の `pcOnlyStyle`・`spOnlyStyle`、要素ごと隠すのは `responsive.css.ts` の `pcHidden`・`spHidden` を使う。1 つの `style` に両方を展開しない（`notes/sample-product/architecture/web-app-responsive-style.md`）
- リンク（a タグ）は `parts/primitives/link/Link` を使う（Storybook でクラスが付かない問題のため `legacyBehavior` で包んでいる）（現状のコードと食い違い: `next/link` を直接使うファイルも 40 ほどある。周りに合わせる）
- フォームは `src/hooks/form/useExampleForm` で Controlled Component として作る。全フィールドに `defaultValue` を与える
- 複雑なバリデーションは関数に切り出して単体テストできるようにする。共通化は節度を持つ。メッセージはできるだけ共通のものを使い、項目ラベルを足すためだけにカスタマイズしない
- フォームの型を API リクエストの型に流用しない。別の型を作り、`handleSubmit` の中でマッピングしてから呼ぶ
- 区分値はキー → 値のマッピングオブジェクト（`as const`）とラベルのマッピングを作り、フォーム上は文字列のキーで持つ
- パスワード等の秘匿情報・トークン由来の値のフィールドには `noCache: true` を付け、sessionStorage に残さない

### API 呼び出し（6126338094）
- エンドポイントの URL は `src/constants/ApiPaths.ts` に足し、分かりやすい定数名を付ける
- API ごとに `src/shared-features/logic/api/<ApiName>.ts` を作り、リクエスト・レスポンスの型と `async` 関数を置く。リクエストは `src/libs/Axios.ts` の `httpClient` を使う
- 型は API が受け取る・返すものを愚直に定義し、レスポンスの全プロパティにアクセスできるようにする。画面都合の変換は別の場所（contextToParams・logic）で行う
- 同じエンドポイントでも HTTP メソッドが違えば別ファイルにする
- 新しい型は `type` で書く（現状のコードと食い違い: 既存の api の約半数は `interface`。統一は済んでいない）

### ページに必ず要るもの（6126501912・6525256937）
- 各 `features/pages/<path>/<Path>/<Path>.tsx` で `PageSeo` を使う。インデックスさせるページは `title`・`description` 必須、させないページは `noindex`・`nofollow` 必須。canonical を別パスにするときだけ上書きする
- SEO に関わるページの title・description は PdM・Mkt と決める（決まっていなければ問いに出す）。関わらないページも内容を表す文言にし、他ページと同じ文言や「説明なし」にしない
- 流入経路の `useInflow` は `PageWrapper` で全ページ共通に呼ばれている。クライアントで非同期に描画してリンクを出すコンポーネントでは、その中でも呼ぶ

## 開発規約（ブランチ・PR・テスト等で factory に関係するもの）（6525256937・6068832204）
- Next のサーバーサイド処理（getServerSideProps 等）で secret を使って外部 API を呼ばない。API ルート（`src/pages/api`）を足して BFF にしない。外部連携は BE に実装する
- SP 対応ページは幅 320px まで横スクロールが出ないようにする（カラム落ち・改行で対応）
- テストはテスト対象と同じ階層に `xx.test.ts(x)` で置く。`/test` や `__tests__` フォルダを作らない
- 単体テストは少なくとも、複雑なバリデーション・API レスポンス → Props の変換・複雑な hook に書く
- `npm run test` は `--watch` なので factory では使わない。`npx jest <パス>`（または `npm run test:ci`）で流す
- push の前に lint・型チェックを通す。Confluence は `npm run build` を挙げるが、factory では playbook どおり `npm run lint && npm run typecheck` で代える
- PR の本文は `docs/pull_request_template.md` の見出しで書く。マージは PR を出した人が行う（factory はマージしない）

## コード変更のガイドライン（6068832204・6126239819・6526926854）
- 既存ページを直すときは `src/pages/<path>` から参照を辿り、直す層に応じて影響範囲を調べる
- `features/pages` の変更は 1 か所からしか使われない前提でよい（`src/pages` の 1 か所から参照されていることだけ確かめる）。サブコンポーネントは複数回呼ばれ得るので注意する
- `shared-features` を変えるときは参照元をすべて洗い出す。一部の画面だけ変えたいなら、フラグや optional 引数を増やすより、細かく分けて組み合わせを features に委ねる
- `parts/combinations` は、使っている全ページを変えたいのでない限り、別名の combination を作ってそちらを使う
- `parts/primitives` は変更せず「追加」で対応する（optional な引数を足す・選択肢を増やす）
- `parts/*`・`shared-features` に新しいコンポーネントを足したら `*.stories.tsx` も作り、props は `args` で指定して画面で見えるようにする（現状のコードと食い違い: shared-features/responsive は index 171 に対し stories 113、parts/wrapped も 9 に対し 5。既存の欠けは埋めなくてよいが、新規には付ける）
- 新しいコンポーネントのひな形は `npx ts-node tools/generator/index.ts {parts {primitives|combinations}|features {features|shared-features}} <path/to/folder> <PascalName>` で作れる。不要なファイルは消す
- アイコンを足すときは `public/svgs/sprite-set.svg` に追記し、`parts/primitives/icon/Icon/Icon.tsx` の `IconName` に型名、`Icon.stories.tsx` に Story を足す（手順は `Icon.tsx` 冒頭のコメント）（現状のコードと食い違い: Confluence と Icon.tsx のコメントは `src/svgs/spite-set.svg`・`public/svgs/spite-set.svg` と書くが、実ファイルは `public/svgs/sprite-set.svg`）
- SSR と CSR で分ける layout effect は `src/hooks/util/useIsomorphicLayoutEffect.ts` を使う
- 新しい DOM 要素・画面を足したら、アクセシビリティ（axe）と Web Vitals（Lighthouse）に明らかな劣化がないかを人の確認事項として PR に書く（factory は画面を起動しないため、自分では確かめない）
