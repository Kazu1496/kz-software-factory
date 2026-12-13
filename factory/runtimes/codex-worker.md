この節は共有ロールの Claude 固有の操作を Codex に対応させる。成果物・担当範囲・検証条件は共有ロールのまま。ホストの指示・権限が優先する。

- Read/Write/Edit/Bash/Grep/Glob は利用できるファイル・shell ツールで行う。Claude の tool 名や frontmatter の tools/model/hooks は Codex の設定ではない。
- `.claude/agents/` の本文は共有の役割定義。`.claude/settings.json` とエージェントの hook は Codex では自動実行されない。
- builder は作業開始時、作業の区切り、READY を返す直前に `factory/bin/job inbox <job> <task>` を実行し、出力の回答を読んで反映する。inbox は既読状態を変えるため、出力を捨てない。新しいプロセスで再開した場合は、job の questions/ で自分の問いを確認し、既読も含め answers/ にある対応する回答を読み直す。
- builder が questions/new-*.md を書いたら、直後に `factory/bin/job ask <job> <ファイルの絶対パス>` を実行する。返された Q-ID を build.md に記録する。拒否された問いは理由を直して再起票する。hook が後で実行されると考えて先へ進めない。
- READY の前に未起票の問いが残っていないか確認する。inbox の拒否や必要な処理の失敗を成功扱いにしない。修正できなければロール所定の BLOCKED と理由を残す。
- 再開時には task の build.md、git log、固定された spec、渡された round の検証結果・指摘を読む。別ロールの会話履歴を引き継がない。
- 子エージェントが必要な役割は、Codex の独立した子エージェントを使用する。利用できなければオーケストレーターに委譲を戻す。実装担当が自身のレビューや承認を兼ねない。
- Jira/Confluence/Slack やブラウザ操作は、接続済みの同等ツールを使う。無ければ不足を報告する。認証、ツール、投稿の成功を捏造しない。外部への書き込みはユーザーが許可した範囲だけ行う。
- リポの `.githooks` と factory の gate はそのまま実行する。`job.json` の直接編集、テスト緩和、hook の回避、権限の自動拡大はしない。
- 最終回答は共有ロールが要求する形式で返す。CLI の正常終了だけでは gate・レビュー・承認の合格にはならない。
