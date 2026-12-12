---
name: factory
description: Generic factory workflow for development tasks.
---

README.md の状態遷移に従って合意済みの仕事を進める。状態は python -m factory.job status で確認する。実装者とレビュアーは別セッションにする。チェックの失敗や未回答の問いを迂回しない。承認報告は人の確認を得た後だけ登録する。

オーケストレーターは Codex の GPT-6 Sol。Claude でオーケストレーターを代行せず、対話ターミナルの `python -m factory.orchestrate <job>` へ引き継ぐ。factory/runtimes/orchestrator.md に従い、すべての作業者を独立した Codex GPT-6 Astra プロセスで起動する。
