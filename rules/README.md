# 共通ルール（プロダクトを問わない）

factory の builder・レビュアー・設計セッションに渡す、プロダクトを問わない開発のルール。1 ルール 1 ファイルで、先頭に当てはまる範囲を書く。

```markdown
---
applies_to: {role: [be, fe], stage: [build, review]}
---
# ルールの名前
中身（何をするか・しないか）と、理由を 1〜2 行。
```

- `role`: `be` / `fe` / `infra`（省くと全部）。`stage`: `design` / `build` / `review`（省くと全部）
- 同じルールを builder（build）とレビュアー（review）の両方に渡すと、レビューの観点が「ルールに沿っているか」でそろう
- プロダクトに固有のものは `products/<名前>/rules/` に、リポが自分で持つ規約は各リポの CLAUDE.md・rules に置く（ここに写さない）
- 食い違ったら、コードの中身は 対象リポ ＞ プロダクト ＞ 共通 の順に強い。ただし黙って選ばずに問い（Q-n）に出す
- 渡し方は `factory/bin/job brief`（`factory/lib/rule_layers.py` が範囲で絞って並べる）。書式の誤り（閉じの `---` が無い・知らない項目や値・値を `[ ]` で囲まない）は、job create と task build で拒否される
- 守らせたい禁止は、front matter に任意の `forbid:` を足すと gate が検査する（`- pattern: '<正規表現>'`・`paths: [glob]`・`where: [added_lines | commit_subject | pr_md | replies]`・`except: '<正規表現>'`・`message: 代わりに何をするか`。値は `'` で囲む。`{ticket}` はパックの `ticket.pattern` に、`{task_ticket}` はタスクのチケット（`t["ticket"]`、無ければブランチの番号。分からなければ `{ticket}` と同じ）になる）。`added_lines` は起点から足した行、`commit_subject` は起点からの push 前のコミットの件名（`gate`）、`pr_md`・`replies`（build.md の「## 指摘への対応」）は `task gate` の拒否。正規表現が壊れていると job create・task build で拒否される。例は `comments.md`・`products/sample-product/rules/commit-subject.md`
- `references/` の下はルールではなく、ルールが指す長い資料（例: コメントのガイドライン）。範囲で絞らずに、ルールから名指しで読ませる
- パックの `repo_rules` の glob は浅く保つ（`**/` は node_modules まで辿る）

将来は 1g-dotagent の共有 rules と一致させる（今はそろえていない）。
