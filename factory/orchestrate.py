"""Launch the GPT-6 Sol orchestrator; independent workers use GPT-6 Astra."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def command(executable, job):
    config = json.loads((ROOT / 'factory/models.json').read_text(encoding='utf-8'))
    instructions = (ROOT / 'factory/runtimes/orchestrator.md').read_text(encoding='utf-8')
    prompt = instructions + f'\n\nCoordinate job {job}. Read README.md and inspect it using python -m factory.job status {job}.'
    return [executable, '--model', config['orchestrator']['model'],
            '--cd', str(ROOT), '--sandbox', 'workspace-write', '--', prompt]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    from factory.job import Store, WorkflowError
    try:
        store = Store(ROOT / '.factory')
        store.load(store.directory(args.job))
        if args.dry_run:
            print(json.dumps(command('codex', args.job), ensure_ascii=False, indent=2))
            return 0
        executable = shutil.which('codex')
        if not executable:
            raise WorkflowError('Codex CLI is required. Install it and sign in before running the orchestrator.')
        result = subprocess.run(command(executable, args.job), cwd=ROOT)
        return result.returncode if result.returncode >= 0 else 1
    except (WorkflowError, OSError, ValueError) as exc:
        print(f'orchestrator: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
