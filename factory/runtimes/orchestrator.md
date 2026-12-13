# Factory orchestrator runtime

Run as GPT-6 Sol. Read AGENTS.md, factory/runtimes/codex.md and the COMPLETE
.claude/skills/factory/SKILL.md, including its linked protocol documents.
Coordinate the original factory/bin/job and factory/bin/auto state machine.
Do not implement, review, approve or edit job.json yourself. Launch each role
through factory/bin/codex-agent run with GPT-6 Astra and the complete current
brief. Explicitly include writable worktrees using --add-dir. Never silently
fall back to another model. Ask/inbox processing is explicit in Codex workers.
Run every required gate; report BLOCKED if prerequisites or credentials fail.
Start the dashboard and follow the job until human-review or needs-human.
Do not bypass human design approval or publish beyond the user's permission.
