# 今の部品との対応・作る順番・要確認

[README](README.md) に戻る

## エージェント

| 今 | sample-factory での役 | 変えること |
|---|---|---|
| pdm-agent | 設計セッションの相棒（R 工程・plan）、Q-n への答えを人と決める | 問いを受けたときの節を足す |
| （メイン） | 設計セッション: plan・タスク分割・設計ゲート・答え。factory セッション: オーケストレーター | factory 側は新しいスキル `sample-factory` |
| sample-be / sample-fe-console / sample-fe-web-app | タスクの builder | 「factory で呼ばれたとき」の節を足す（今の「プロトタイプとして呼ばれたとき」と同じやり方）。コミットしてよい、未ステージに戻さない、担当パスの外を触らない、問いは Q-n で出して止まらない、build.md の書式、1 行の返事 |
| acceptance-designer | job の開始時に spec だけから観点を作る | 起動の時期だけ変わる |
| acceptance-runner | accepting | 結果を result.md の書式に、AC-n を付ける |
| sample-review | reviewing のコード担当 | review-code.md の書式、指摘に path:line |
| （新規）reviewer-security | 影響面 money / auth / pii | SAMPLE のお金・権限の勘所を書く |
| （新規）approver | approving | ESCALATE の条件を SAMPLE 向けに（下記） |
| manual-writer・sample-e2e-scenario | 当面は 旧フロー のまま（W2-S・W5） | — |

approver が必ず人に上げるもの（ESCALATE）: マイグレーションで既存データを書き換える、請求・精算・仕訳の金額が変わる、権限の範囲が変わる、外部連携（メール配信・外部カレンダーなど）の送信内容が変わる、依存パッケージの追加、Q-n の答えが「仮決定のまま」のもの。

## スクリプト

| 今 | sample-factory での役 |
|---|---|
| `gate.sh` | `products/<名前>/checks/<repo>.sh` の中身に移す |
| `verify-handoff.sh` | factory では不要（コミットしてよい）。Red 先行の検査だけ task gate に移す |
| `trace-ac.py` | 設計ゲート（AC がある）・task gate（tests）・accepting（accept） |
| `premise-check.py`・`taken-ids.sh` | 設計ゲート |
| `open-questions.sh`・`spec-sync.py` | 設計ゲートと approving の条件 |
| `stack-sync.sh` | integrating（ローカル統合）と human-review（積む PR） |
| `commit-guard.py` | そのまま（builder にも効く） |
| `loops.md` の上限 | `config.json` の `max_rounds` に寄せる |
| `wt.sh` | タスクごとの worktree と env の枠 |

旧フロー は factory が回るまで今のまま残す。factory は 旧フロー の「W2 の後」を置き換える形で入れ、W4.8・W5 は当面 旧フロー で行う。

## 作る順番

| 段 | 中身 | 終わりの判定 |
|---|---|---|
| P1 | `bin/job` の骨組み（状態機械・設計ゲート・create/queue/advance/sync）、タスク 1 つを直列で build → gate | 小さい BE だけの work 1 つが human-review まで届く |
| P2 | 問いのループ（ask/watch/answer/inbox、hook 2 つ） | 実装中に出した Q に答えて、動いている builder が直す |
| P3 | タスクの並列・env の枠・integrating | BE 1 + FE 1 の work が並列に回り、統合して受け入れまで届く |
| P4 | reviewing のルーティング・approver・PR の出し分け・`pr-review` への受け渡し・コスト | 人の確認が `pr-review` のページだけになる |
| P5 | ダッシュボード、W4.8・W5 を factory に入れるか判断 | — |

各段で 1 つの work を通し、詰まったところは `notes/harness/incidents.md` に書いて、スクリプトで塞げないかを先に考える。

## 要確認

- [ ] **動いているバックグラウンドのサブエージェントに SendMessage が途中で届くか**。届かない前提で、答えは hook（`bin/job inbox`）で渡す設計にしてある
- [ ] **設計セッションで Monitor を長く張っておけるか**（会話と並行して Q が届くか）。だめなら設計セッションのターンの頭で `bin/job watch --once` を流す
- [ ] サブエージェントのトランスクリプトの置き場所と書式（コストの集計）。文書化された仕様ではないので壊れうる
- [ ] Opus の builder を 3 並列で動かしたときの利用上限の減り方。まず `task_concurrency: 2` で測る
- [ ] FE をモック BE で作って、統合で実 BE とずれたときの手戻りの量（API 項目の粒度が足りるか）
- [ ] PR の出し方: タスク = サブタスク = PR で、依存があるものだけ積む。統合 worktree は push しない。この形で `release/TASK-<サブタスク>` の命名とずれないか
- [ ] factory セッションが自分の遷移で止まらないこと（サブエージェントの起動は、イベントで始まったターンでもできる前提。セッションの起動とは違う）
