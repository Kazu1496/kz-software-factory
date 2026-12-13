# ファイルと問いのループ

[README](README.md) に戻る

## 置き場所

```
<workspace>/
  .claude/skills/factory/SKILL.md     factory セッションの手順（オーケストレーター）
  factory/
    config.json                          並列・周回・ルーティング・保護パス・価格
    bin/job                              job.json の唯一の書き手。遷移の検査と副作用
    bin/gate                             task gate / integration gate
    bin/route                            リスク・影響面 → レビュアーとモデル
    checks/backend.sh ほか               リポごとのチェック
notes/sample-product/design-docs/TASK-XXXX/works/<slug>/   （コミットしない）
  plan-be.md ほか                        設計セッションの成果物（今と同じ）
  open-questions.md                      未確定事項の台帳（今と同じ。Q-n もここに起票）
  spec-changes.md                        仕様の変更の記録（今と同じ）
  job/
    job.json                             job と全タスクの状態
    spec-v1.md, spec-v2.md ...           固定した版
    questions/Q-<n>.md                   実装からの問い
    answers/A-<n>.md                     設計セッションの答え
    tasks/<task-id>/build.md             builder の記録
    tasks/<task-id>/round-<N>/checks.md  task gate
    integration/round-<N>/checks.md      integration gate
    acceptance/round-<N>/result.md       acceptance-runner
    review/round-<N>/review-<r>.md       レビュアーごと
    decision.md                          approver
    feedback-<k>.md                      人の PR レビューの指摘
```

## エージェントのファイルの書式（共通）

```markdown
<1 行目: 機械が読む判定>
（必要なら 2〜4 行目もヘッダー）

## Summary
- 3〜5 点。人がダッシュボードで流し読みする

## （詳細の節）
```

| ファイル | 1 行目 |
|---|---|
| build.md | `STATUS: READY` / `STATUS: BLOCKED` |
| checks.md | `GATE: PASS` / `GATE: FAIL` |
| result.md | `ACCEPT: PASS` / `ACCEPT: NG`（NG の観点に AC-n を付ける） |
| review-<r>.md | `VERDICT: PASS` / `VERDICT: CHANGES`（指摘に path:line を付ける） |
| decision.md | `APPROVE` / `ESCALATE` |
| Q-n.md | `OPEN blocking` / `OPEN non-blocking` |
| A-n.md | `ANSWERED spec-v<N>` |

エージェントの返事は 1 行目と同じ 1 行だけ。factory セッションのプロンプトはすべて次のヘッダーで始める（コストの集計がこの文字列で拾う）。

```
Job: <TASK>/<slug>. Job folder: <path>/job/. Task: <task-id>. Worktree: <path>. Branch: <branch>. Spec: v<N>.
```

## 問いのループ

実装を止めずに、人と設計エージェントで決めて、すぐ戻す。

```
builder（factory）            bin/job                 設計セッション
  │ Q-n.md を書く（仮決定つき）  │                          │
  │ そのまま仮決定で進む   ──▶  │ ask: 重複をまとめ、       │
  │                            │ open-questions.md に起票 ─▶│ Monitor で届く
  │                            │                          │ 人 ⇄ メイン ⇄ pdm-agent
  │                            │ ◀── answer Q-n ──────────│ A-n を書き、spec の版を上げ、
  │                            │   spec-changes.md に記録  │ spec-changes.md に記録
  │ ◀ hook で A-n が届く ───── │                          │
  │  食い違えば直す             │ 作業が済んだタスクで食い違えば rework
```

### 1. 問いを出す（builder）

- 仕様から決めきれない点に当たったら、`questions/Q-<n>.md` を書く。中身は問い、関係する spec の節・AC、選択肢、**仮決定**、仮決定と違う答えだったときの影響範囲
- blocking か non-blocking かは手戻りの大きさで決める。DB スキーマ・マイグレーション・API 項目・お金の計算は blocking、文言・表示順・バリデーションの細部は non-blocking
- **どちらでも止まらない**。non-blocking は仮決定で進める。blocking も仮決定で進め、その部分の作りを後から差し替えやすくしておく（決定: 答えが来ないときは仮決定で進める）
- 書いたことを build.md の `## 仮決定` に Q-n で残す

### 2. 届ける（bin/job → 設計セッション）

- builder の `PostToolUse`（Write）hook が `questions/` への書き込みを拾い、`bin/job ask` を実行する
- `bin/job ask` は、同じ spec の節への同じ趣旨の問いを 1 つにまとめ（まとめた先の Q を返す）、`open-questions.md` に `Q-n` として起票する
- 設計セッションは `bin/job watch` を **Monitor** で見張る。新しい Q が 1 行ずつ届くので、人に見せて、pdm-agent と一緒に決める。人がその場にいなければプッシュ通知を送る

### 3. 答える（設計セッション）

- `bin/job answer <Q-n>` に答えを渡す（stdin）。`answers/A-n.md` を書き、plan を直して spec の版を上げ（`spec-v<N+1>.md`）、`spec-changes.md` に記録する
- 答えが設計の作り直しになるとき（タスク分割や API 項目が変わる）は、`answer` ではなく `bin/job replan` にする。影響するタスクを止めて設計ゲートをもう一度通す

### 4. 戻す（bin/job → builder）

- **動いている builder へは hook で渡す**。builder の `PreToolUse`（Bash の `git commit` と Edit）hook が `bin/job inbox <task>` を呼び、まだ見ていない A-n を追加の文脈として渡す。仮決定と違えば、その場で直す
- **済んだタスクは gate で拾う**。`bin/job answer` が、その Q を参照するタスクの仮決定と答えを比べ、食い違えば `rework` に戻す。factory セッションには設計セッションから SendMessage で起こす（起こさなくても、次の遷移の検査で拾う）
- approving に進む条件に、`OPEN` の Q が 0、仮決定と答えの食い違いが 0（`open-questions.sh`・`spec-sync.py`）を入れる

### ESCALATE も同じ道を通る

approver の ESCALATE と、needs-human になった job は、`Q-n`（blocking）として設計セッションに届く。人の答えは `bin/job feedback` で building に戻す。
