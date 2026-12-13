---
applies_to: {role: [fe], stage: [build, review]}
---
# sample-product-web-console（Console）の Angular 20 での書き方
Console（web-console）のタスクだけに当てはまる（web-app は対象外）。develop の Angular が v18 から v20 に上がった（2026-11、ARCH の告知）。ゼロダウンタイムリリース等で v18 のブランチに書くときも同じに書く。新しく書くコードだけが対象で、既存のコードを書き換えて回らない。

- 新しいコンポーネント・ディレクティブ・パイプは standalone で作る（NgModule に declarations で足さない）。作り方は Confluence「Standalone Components」（SAMPLE 7702610288）
- `Select2Module` は廃止になるので使わない。代わりに `Select2` を import する（例: `ConsoleApp/src/app/atoms/search-form/search-field/search-field.component.ts`）
- DI はコンストラクタの引数で受けず、`inject()` を使う（`private readonly foo = inject(FooService)`）
- 単体テストで `TestBed.get` は廃止になるので使わない。`TestBed.inject` を使う
- 周りの既存コードが古い書き方でも、新しく足す部分はこの書き方にする。レビューでは、新しく足した部分が古い書き方なら指摘する
