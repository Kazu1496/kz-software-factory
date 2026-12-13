---
applies_to: {role: [fe], stage: [build, review]}
---
# FE（TypeScript）: 型で不正な状態と取り違えを止める

Console・web-app（sample-secondary では web-console・web-secondary）の新しく書くコードに当てる。周りの既存コードは書き換えない。例のパスは sample-product のリポのもので、sample-secondary に無ければ同じ書き方の既存コードを探す。`any`・`as`・非 null の `!` の扱いは各リポの lint・CLAUDE.md と `web-app-conventions.md` が正（ここに写さない）。その上で:

- API の応答は、API ごとの型（Console `core/apis/`・web-app `shared-features/logic/api/`）が境界。画面で使う形への変換はその手前の 1 か所（web-app は `contextToParams`・`logic`）で行い、コンポーネントの中で同じ確認を繰り返さない。`JSON.parse` 等の型の無い値は `unknown` で受けて絞り込む
- 場合ごとに持つ値が違うものは、共通のリテラルのフィールドで分けた共用体にする（例: Console `core/apis/get-application-by-id/get-application-by-id.ts` の `condition_kind`）。真偽値と optional の値を並べた型にしない
- 共用体を switch で全部の場合に分けるときは、default で `satisfies never` を置き、場合を足したら型エラーになるようにする（例: Console `molecules/start-date-restrictions/start-date-restrictions.component.ts` の default）
- 型の絞り込みは、判別のフィールド → `in` → `typeof`・`instanceof` → 型ガードの順で選び、`as` を新しく書かない。型ガード（`isX`）は名前どおりに中身を確かめる。リテラルの値が型に合うかの確認は `as` でなく `satisfies` にする
- 同じ形を持つ型があれば、並べて手書きせず `Pick`・`Omit`・`ReturnType`・`Awaited`・`typeof` で導く（Console の `core/services/sample-generated-api/` は OpenAPI からの生成型）。ただし意味の違う型（web-app のフォームの型と API リクエストの型）は分けたままにする
- 実行時のスキーマのライブラリ（zod 等）と branded type は、どちらのリポにも前例が無いので持ち込まない

理由: `as` や optional の寄せ集めは、型チェックを通ったまま実行時に壊れる。共用体と網羅のチェックなら、場合を足したときの直し漏れをコンパイラが見つける。
