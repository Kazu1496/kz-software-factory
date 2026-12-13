---
applies_to: {role: [be, fe], stage: [design, build, review]}
forbid:
  - pattern: '(^|[^\w.])settings\((?!.*derandomize=True)'
    paths: ['*/tests/*', '*/test_*.py', 'test_*.py']
    message: Hypothesis の settings は 1 行で書き、derandomize=True を入れて例を固定する（CI で結果が揺れないように）
  - pattern: '\brandom\.(Random\(\s*\)|(random|randint|randrange|choice|choices|sample|shuffle|uniform)\()'
    paths: ['*/tests/*', '*/test_*.py', 'test_*.py']
    message: テストの乱数は random.Random(<固定のシード>) のインスタンスから引く（モジュールの random やシードなしの Random は CI で結果が揺れる）
  - pattern: '\bfc\.(assert|check)\((?!.*seed)'
    paths: ['*.spec.ts', '*.spec.tsx', '*.test.ts', '*.test.tsx']
    message: fast-check の fc.assert / fc.check は、プロパティを変数に置いて 1 行で書き、{ seed } で例を固定する（CI で結果が揺れないように）
  - pattern: '\bMath\.random\('
    paths: ['*.spec.ts', '*.spec.tsx', '*.test.ts', '*.test.tsx']
    message: テストで Math.random を使わない。入力は全部並べるか、シードを固定した乱数の関数から引く（CI で結果が揺れないように）
---
# PBT の書き方と道具（sample-product）

共通ルール `property-based-tests.md` で PBT を書くときの道具。2026-12 の時点では、Hypothesis・fast-check はどのリポの依存にも入っていない。依存のファイル（`pyproject.toml`・`uv.lock`・`package-lock.json`）は保護パスで、job では足せない（足すのは人が別の PR で）。

## ライブラリなしで書く（今の既定）

- backend は `subTest` のループ、FE は `it.each` で書く
- 入力の範囲が小さければ全部並べる（例: 期間の全日 × 選択肢）。全部並べられないときは、境界値と、`random.Random(<固定のシード>)` から引いた値を混ぜる
- テストの docstring（FE はテストの直前のコメント）の 1 行目を `不変条件: <受け入れ条件の言葉で>` にする。gate はこの目印で PBT と見なす
- DB を使うテストは、1 本の組み合わせを数百までに抑える（1 通りごとに計算と比較が走る）

## ライブラリが入ったら

- **backend**: Hypothesis
  - DB を使うテストは `hypothesis.extra.django.TestCase` を継承する（例ごとにロールバックされる）。共通のデータは `setUpTestData` で作る
  - `@settings(derandomize=True, deadline=None, max_examples=<100〜300>)` を 1 行で書く（gate が derandomize の無い settings を止める）
  - リリーストグル・settings の切り替えは、例の中で `ReleaseToggle` を作るか `override_settings` を使う
- **FE（Console・web-app・CRM）**: fast-check。`fc.assert(property, { seed: <固定値> })` を 1 行で書く（gate が seed の無い呼び出しを止める）

## gate

影響面に money がある job の本番コードを変えたタスクで、PBT（`不変条件:` の目印、またはライブラリの呼び出し）か、build.md の「## PBT」（書かない理由）を求める。例のテストは各リポの書き方のまま残す。
