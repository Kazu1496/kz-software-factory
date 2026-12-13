---
name: notes-cleanup
description: "notes（知識）の大掃除。重複をまとめ、終わった調査を _archive に移し、コードや git で分かることを削って、知識を小さく保つ。PR のマージごとに GitHub Actions（.github/workflows/notes-cleanup.yml）から無人で呼ばれる。手元で「notes を大掃除して」と言われたときにも使う。"
---

# notes-cleanup — notes の大掃除

知識が増えるほど、エージェントが読む量が増え、古い記述や重複に引きずられて答えの精度が落ちる。**書いてある事実を変えずに、量を減らす**のがこのスキルの仕事。事実が今も正しいかをコードで確かめるのは別のループ（`harness-loop` の notes-gardening）で、ここではしない（CI にはコードのリポが無い）。

## 対象

- 触ってよい: `notes/` の下だけ。`notes/*/design-docs/` はコミットされないので対象外
- 触らない: `notes/` 以外のすべて（CLAUDE.md・`.claude/`・`scripts/`）。CI はこれ以外の変更があると失敗する

## まず測る

```bash
scripts/harness/notes-size.py
```

ファイルごとの文字数と上限、合計、壊れたリンクが出る。上限を超えたファイルと壊れたリンクを優先して片付ける。

## やること（上から順に。該当が無ければ飛ばす）

1. **重複をまとめる**: 同じ事実が複数のファイルにあれば、正の置き場所（domain / architecture > glossary > investigations）の 1 か所に残し、他からはリンクにする。sample-secondary の notes に SAMPLE と共通の事実があれば `notes/sample-product/` 側に寄せる（sample-secondary には差分だけ）
2. **終わった調査を `_archive/` に移す**（`git mv`）: `investigations/` のうち、結論が domain / architecture に昇格済みのもの、または未チェック項目（`- [ ]`）が無く 30 日以上更新されていないもの。移したら、他のファイルからのリンクを直す
3. **コードや git で分かることを削る**: 長いコードの引用・ファイル一覧・関数の中身の書き写し。「どこを見ればよいか」（ファイル名と関数名）だけ残す
4. **古い確定事実に印を付ける**: domain / architecture / glossary で最終確認日が 90 日より前のものは、状態マーカーを `needs-check` にする（消さない。確かめるのは notes-gardening）
5. **用語の補強キューを片付ける**: `glossary-backlog.md` のうち、既に `glossary.md` にある用語を消す
6. **ハーネスの失敗記録**: 失敗の記録は GitHub Issues（label `factory`）に移した。`notes/harness/` に失敗の記録が新しく書かれていたら、消さずに要約に「Issue に移す候補」として挙げる
7. **言い回しを詰める**: 経緯の長い説明・同じことの言い換え・前置きを削る。事実・判断・根拠（チケット番号・ファイル名・日付）は残す
8. **壊れたリンクを直す**: 移動・統合で切れたリンクと、`notes-size.py` が出したものを直す

## やらないこと

- 事実を足す・意味を変える・推測を確定に格上げする（`inferred` や `needs-check` を `confirmed` にしない）
- 確定事実を、別の場所にまとめずに消す
- `_archive/` の中身を書き換える（移す先としてだけ使う）
- 新しいディレクトリ構成を発明する（上の `_archive/` 以外）

## 終わったら

- もう一度 `scripts/harness/notes-size.py` を流す
- 変えたことの要約を、リポのルートの `.notes-cleanup-summary.md` に書く（CI が PR の本文に使い、コミットには含めない）。変えたものが無ければ、このファイルを作らない

```markdown
## やったこと
- 重複: <どのファイルのどの事実を、どこにまとめたか>
- アーカイブ: <移したファイルと理由>
- 削った: <ファイルと、削った種類（コードの引用 等）>
- needs-check にした: <ファイルと項目>
- その他: <言い回し・リンク>

## 人に見てほしいところ
- <消してよいか迷ったもの、まとめ方に判断が要ったもの>
```
