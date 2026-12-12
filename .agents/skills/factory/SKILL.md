---
name: factory
description: Start the GPT-6 Sol orchestrator with GPT-6 Astra workers.
---

The orchestrator must run in Codex with GPT-6 Sol (`gpt-6-sol`).
Tell the user to launch `python -m factory.orchestrate <job>` in an interactive terminal,
or use an available interactive-terminal facility. Do not silently use the current
chat's model instead. All workers use independent GPT-6 Astra processes.
Read [routing](../../../factory/runtimes/orchestrator.md).
