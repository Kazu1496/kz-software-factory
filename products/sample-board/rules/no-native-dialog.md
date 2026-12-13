---
applies_to: {stage: [build, review]}
forbid:
  - pattern: '(?<![\w$.])(?:alert|confirm|prompt)\s*\(|(?<![\w$])(?:window|self|top|parent|globalThis)\s*(?:\.\s*(?:alert|confirm|prompt)\s*\(|\[\s*[^\w\s\]]\s*(?:alert|confirm|prompt)\s*[^\w\s\]]\s*\]\s*\()'
    paths: ['src/*.html', 'src/*.js']
    where: [added_lines]
    message: Apps Script の Web アプリでは iframe の中でダイアログが出ず、confirm は常に false を返す。画面の中の `<dialog>`（showModal）で確かめる
---
# ブラウザ標準のダイアログ（alert・confirm・prompt）を使わない

- Apps Script は画面を別ドメインの iframe に出すので、`alert()`・`confirm()`・`prompt()` は出ずに（confirm は false を返して）操作が必ず取り消される。確認・通知・入力は画面の中の `<dialog>`（`showModal()`）で作る
- gate が、足した行の素の呼び出し・`window.` / `self.` / `top.` / `parent.` / `globalThis.` 付き・`window['confirm'](` のような添字の呼び出しを止める。`dialog.confirm(` のような自前のオブジェクトのメソッドは止めない
- 例: 埋め込み画面でタスク削除を確認するときは、ページ内のダイアログを使う。
