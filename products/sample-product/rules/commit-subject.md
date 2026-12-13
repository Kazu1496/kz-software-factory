---
applies_to: {role: [be, fe], stage: [build, review]}
forbid:
  - pattern: '^(?!{task_ticket} )'
    where: [commit_subject]
    message: 件名をこのタスクのチケットの番号で始め `<Ticket> <説明>` にする（`fix:` などを付けるなら番号のあと）。push 前のコミットは、最後なら `git commit --amend -m '<Ticket> <説明>'`、それより前なら `git reset --soft <push 前の最初のコミットの親>` で戻して件名を直して commit し直す（`rebase -i` は対話式なので使えない。push 済みのコミットは検査の対象外なので書き換えない）
---
# コミットの件名（sample-product の BE・FE）

コミットの件名は、すべて `<Ticket> <説明>` の形にする（例 `BUG-199 fix: スレッドアドレス宛の返信の照合を…`・`TASK-213 タスクに引数を足すだけにする`）。`<Ticket>` は PR のタイトルと同じ番号。`fix:`・`test:` などの種類を付けるなら、番号のあとに書く。件名が `fix:`・`test:` だけで始まるコミットを作らない（各リポの履歴がこの形で、チケットから変更を辿るため。BUG-199 の PR で 2 本漏れた）。マージコミットは対象外。
gate は起点からの件名のうち、push 前のものを検査する（push 済みのコミットは直せないため数えない）。

infra のリポ（aws-terraform・sample-product-sam）は対象外。リポの慣習（`fix: TASK-<番号> …` など）に合わせる。
