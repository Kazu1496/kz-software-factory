---
name: factory
model: claude-opus-5-5
description: Generic factory workflow for development tasks.
---

README.md の状態遷移に従って合意済みの仕事を進める。状態は python -m factory.job status で確認する。実装者とレビュアーは別セッションにする。チェックの失敗や未回答の問いを迂回しない。承認報告は人の確認を得た後だけ登録する。

オーケストレーターは Claude Opus 5.5。factory/runtimes/orchestrator.md を読み、すべての作業者を Codex GPT-6 Astra で起動する。Claude の Agent / Task は使わない。
