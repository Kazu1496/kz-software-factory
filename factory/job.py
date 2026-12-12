"""Portable, local workflow records. No network operations or application rules."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STAGES = ['design', 'build', 'verify', 'review', 'approve', 'done']


class WorkflowError(Exception):
    pass


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def head(repo):
    result = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'],
                            capture_output=True, text=True, encoding='utf-8')
    if result.returncode:
        raise WorkflowError('Target must be a Git repository with a commit')
    status = subprocess.run(['git', '-C', str(repo), 'status', '--porcelain', '--untracked-files=all'],
                            capture_output=True, text=True, encoding='utf-8')
    if status.returncode or status.stdout.strip():
        raise WorkflowError('Commit or resolve target changes before recording evidence')
    return result.stdout.strip()


class Store:
    def __init__(self, root):
        self.root = Path(root)

    def directory(self, name):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', name):
            raise WorkflowError('Job name must contain only letters, digits, _ or -')
        return self.root / name

    @contextlib.contextmanager
    def lock(self, name):
        folder = self.directory(name)
        folder.mkdir(parents=True, exist_ok=True)
        lock = folder / '.lock'
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise WorkflowError('Job is busy; if a process crashed, inspect it before removing .lock') from None
        try:
            os.close(fd)
            yield folder
        finally:
            lock.unlink()

    def load(self, folder):
        path = folder / 'job.json'
        if not path.exists():
            raise WorkflowError('Job does not exist; use create first')
        return json.loads(path.read_text(encoding='utf-8'))

    def save(self, folder, job):
        fd, name = tempfile.mkstemp(dir=folder, prefix='.job-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
                json.dump(job, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
            os.replace(name, folder / 'job.json')
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def create(self, name, repo, plan):
        repo, plan = Path(repo).resolve(), Path(plan).resolve()
        if not plan.is_file() or not plan.read_text(encoding='utf-8').strip():
            raise WorkflowError('A nonempty agreed plan is required')
        with self.lock(name) as folder:
            if (folder / 'job.json').exists():
                raise WorkflowError('Job already exists')
            initial = head(repo)
            (folder / 'plan.md').write_bytes(plan.read_bytes())
            job = dict(name=name, repo=str(repo), stage='design', initial_head=initial,
                       plan_sha=digest(folder / 'plan.md'), questions={}, checks=[],
                       review=None, approval=None)
            self.save(folder, job)
            return job

    def verify_plan(self, folder, job):
        if digest(folder / 'plan.md') != job['plan_sha']:
            raise WorkflowError('Frozen plan changed; create a new job for a revised plan')

    def question(self, name, question=None, answer=None):
        with self.lock(name) as folder:
            job = self.load(folder)
            if job['stage'] == 'done':
                raise WorkflowError('Completed job cannot be changed')
            if question is not None:
                if not question.strip():
                    raise WorkflowError('Question cannot be empty')
                key = f'Q-{len(job["questions"]) + 1}'
                job['questions'][key] = dict(text=question, answer=None)
            else:
                key, value = answer
                if key not in job['questions'] or not value.strip():
                    raise WorkflowError('Existing question and nonempty answer required')
                job['questions'][key]['answer'] = value
            job.update(checks=[], review=None, approval=None)
            if job['stage'] != 'design':
                job['stage'] = 'build'
            self.save(folder, job)
            return job

    def check(self, name, command):
        if not command:
            raise WorkflowError('Pass a check command after --')
        with self.lock(name) as folder:
            job = self.load(folder)
            self.verify_plan(folder, job)
            if job['stage'] != 'verify':
                raise WorkflowError('Checks require verify stage')
            before = head(job['repo'])
            result = subprocess.run(command, cwd=job['repo'], capture_output=True,
                                    text=True, encoding='utf-8', errors='replace', shell=False)
            log = folder / f'check-{len(job["checks"]) + 1}.txt'
            log.write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
            after = head(job['repo'])
            job['checks'].append(dict(command=command, exit_code=result.returncode,
                                      head=before, stable=before == after, log=log.name))
            job.update(review=None, approval=None)
            self.save(folder, job)
            return job

    def attest(self, name, role, report):
        with self.lock(name) as folder:
            job = self.load(folder)
            self.verify_plan(folder, job)
            expected = 'review' if role == 'review' else 'approve'
            if job['stage'] != expected:
                raise WorkflowError(f'{role} requires {expected} stage')
            content = Path(report).read_text(encoding='utf-8')
            marker = 'VERDICT: PASS' if role == 'review' else 'DECISION: APPROVE'
            if not content.startswith(marker + '\n') or not content[len(marker):].strip():
                raise WorkflowError(f'Report requires {marker} followed by supporting evidence')
            destination = folder / f'{role}.md'
            destination.write_text(content, encoding='utf-8')
            job[role] = dict(head=head(job['repo']), report=destination.name, sha=digest(destination))
            self.save(folder, job)
            return job

    def advance(self, name):
        with self.lock(name) as folder:
            job = self.load(folder)
            self.verify_plan(folder, job)
            stage = job['stage']
            if stage == 'done':
                raise WorkflowError('Already completed')
            if any(q['answer'] is None for q in job['questions'].values()):
                raise WorkflowError('Answer all open questions first')
            current = head(job['repo'])
            if stage in ('verify', 'review', 'approve'):
                checks = job['checks']
                if not checks or any(c['exit_code'] or not c['stable'] or c['head'] != current for c in checks):
                    raise WorkflowError('Passing checks for the current commit are required; use rework to retry')
            for role in (['review'] if stage == 'review' else ['review', 'approval'] if stage == 'approve' else []):
                evidence = job[role]
                if not evidence or evidence['head'] != current or digest(folder / evidence['report']) != evidence['sha']:
                    raise WorkflowError(f'Current {role} evidence required')
            job['stage'] = STAGES[STAGES.index(stage) + 1]
            self.save(folder, job)
            return job

    def rework(self, name):
        with self.lock(name) as folder:
            job = self.load(folder)
            if job['stage'] == 'done':
                raise WorkflowError('Create a new job after completion')
            job.update(stage='build', checks=[], review=None, approval=None)
            self.save(folder, job)
            return job


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT / '.factory')
    sub = parser.add_subparsers(dest='action', required=True)
    for action in ('create', 'status', 'advance', 'rework', 'ask', 'answer', 'check', 'review', 'approve'):
        cmd = sub.add_parser(action)
        cmd.add_argument('name')
        if action == 'create':
            cmd.add_argument('--repo', required=True, type=Path)
            cmd.add_argument('--plan', required=True, type=Path)
        elif action == 'ask': cmd.add_argument('text')
        elif action == 'answer':
            cmd.add_argument('question')
            cmd.add_argument('text')
        elif action == 'check': cmd.add_argument('command', nargs=argparse.REMAINDER)
        elif action in ('review', 'approve'): cmd.add_argument('--report', required=True, type=Path)
    args = parser.parse_args(argv)
    store = Store(args.root)
    try:
        if args.action == 'create': job = store.create(args.name, args.repo, args.plan)
        elif args.action == 'status': job = store.load(store.directory(args.name))
        elif args.action == 'ask': job = store.question(args.name, question=args.text)
        elif args.action == 'answer': job = store.question(args.name, answer=(args.question, args.text))
        elif args.action == 'check':
            command = args.command[1:] if args.command[:1] == ['--'] else args.command
            job = store.check(args.name, command)
        elif args.action in ('review', 'approve'):
            job = store.attest(args.name, 'review' if args.action == 'review' else 'approval', args.report)
        else: job = getattr(store, args.action)(args.name)
        print(json.dumps(job, ensure_ascii=False, indent=2))
        if args.action == 'check' and job['checks'][-1]['exit_code']:
            return 1
        return 0
    except (WorkflowError, OSError, ValueError) as exc:
        print(f'factory: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
