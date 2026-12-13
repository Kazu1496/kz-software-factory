"""Adapt shared role instructions to Codex without importing the Unix job engine."""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]


def role_body(workspace, role):
    if not re.fullmatch(r"[a-z][a-z0-9-]*", role):
        raise ValueError("role must be a name from .claude/agents")
    path = workspace / ".claude" / "agents" / (role + ".md")
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"missing frontmatter: {path}")
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "".join(lines[index + 1:]).strip()
    raise ValueError(f"unclosed frontmatter: {path}")


def prompt(workspace, role, brief):
    if not brief.strip():
        raise ValueError("brief is empty; pass the complete job brief on stdin")
    body = role_body(workspace, role)
    runtime = (workspace / "factory" / "runtimes" / "codex-worker.md").read_text(encoding="utf-8")
    # Keep Job: first: acceptance-runner uses it to select its factory protocol.
    return (brief.rstrip() + "\n\n# Shared role: " + role + "\n\n" + body
            + "\n\n# Codex runtime adaptation\n\n" + runtime.rstrip() + "\n")


def command(executable, workspace, output, model=None, add_dirs=(), network=False):
    if model is None:
        model = json.loads((WORKSPACE / 'factory/models.json').read_text(encoding='utf-8'))['worker']['model']
    args = [executable, "exec", "--cd", str(workspace), "--sandbox", "workspace-write",
            "--ephemeral", "--output-last-message", str(output),
            "-c", "sqlite_home=" + json.dumps(str(Path(output).resolve().parent)),
            "-c", "log_dir=" + json.dumps(str(Path(output).resolve().parent))]
    if model:
        if model in ("sonnet", "opus", "haiku") or model.startswith(("claude-", "gemini:")):
            raise ValueError("--model requires a Codex model; omit it to use your Codex configuration")
        args += ["--model", model]
    for directory in add_dirs:
        args += ["--add-dir", str(directory)]
    if network:
        args += ["-c", "sandbox_workspace_write.network_access=true"]
    return args + ["-"]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create a Codex worker prompt or run an independent Codex worker")
    parser.add_argument("mode", choices=("prompt", "run"))
    parser.add_argument("role", help="role filename from .claude/agents, without .md")
    parser.add_argument("--model", help="Explicit override; default: worker model from factory/models.json")
    parser.add_argument("--brief", type=Path, help="UTF-8 brief file; otherwise read stdin")
    parser.add_argument("--add-dir", action="append", default=[], help="explicit writable worktree directory (repeatable)")
    parser.add_argument("--network", action="store_true", help="Allow shell networking when needed for authorized browser or integration checks")
    args = parser.parse_args(argv)
    try:
        brief = args.brief.read_text(encoding='utf-8') if args.brief else sys.stdin.read()
        content = prompt(WORKSPACE, args.role, brief)
        if args.mode == "prompt":
            if args.model or args.add_dir or args.network:
                parser.error("--model, --add-dir and --network apply only to run")
            sys.stdout.write(content)
            return 0
        executable = shutil.which("codex")
        if not executable:
            raise ValueError("codex CLI not found; install it and log in before running workers")
        with tempfile.TemporaryDirectory(prefix="factory-codex-") as tmp:
            output = Path(tmp) / "last-message.txt"
            cmd = command(executable, WORKSPACE, output, args.model, args.add_dir, args.network)
            # No shell interpolation, permission bypass, implicit trust, or Claude fallback.
            result = subprocess.run(cmd, input=content, text=True, encoding="utf-8",
                                    cwd=WORKSPACE, stdout=sys.stderr)
            if result.returncode:
                return result.returncode if result.returncode > 0 else 1
            message = output.read_text(encoding="utf-8") if output.exists() else ""
            if not message.strip():
                raise ValueError("Codex exited without a final message; inspect the worker output before retrying")
            print(message.rstrip())
            return 0
    except (OSError, ValueError) as exc:
        print(f"codex-agent: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
