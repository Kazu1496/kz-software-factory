"""Sol selects Factory actions. Only the local supervisor launches sibling CLIs."""
import fcntl
import fnmatch
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

from . import product

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / 'factory/bin'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def execute(args, cwd=ROOT, **kwargs):
    result = subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE,
                            check=True, **kwargs)
    return result.stdout


def git(path, *args):
    return execute(['git', *args], cwd=path)


def verify_checkout(path, repo, branch):
    require(path != repo and Path(git(path, 'rev-parse', '--show-toplevel').strip()).resolve() == path,
            'Expected a separate task worktree')
    def common(p):
        return (p / git(p, 'rev-parse', '--git-common-dir').strip()).resolve()
    require(common(path) == common(repo) and git(path, 'branch', '--show-current').strip() == branch,
            'Wrong repository or branch')
    require(not git(path, 'diff', '--cached', '--name-only'), 'Index is not empty')
    return git(path, 'rev-parse', 'HEAD').strip()


def commit_task(path, repo, task, protected, previous):
    require(verify_checkout(path, repo, task['branch']) == previous, 'HEAD changed during build')
    raw = git(path, 'ls-files', '-z', '--modified', '--deleted', '--others', '--exclude-standard')
    names = sorted(set(filter(None, raw.split('\0'))))
    require(names, 'Builder requested an empty commit')
    for name in names:
        require(any(fnmatch.fnmatchcase(name, pat) for pat in task['owned'])
                and not any(fnmatch.fnmatchcase(name, pat) for pat in protected)
                and not (path / name).is_symlink() and (path / name).resolve().is_relative_to(path),
                f'Unowned, protected or linked path: {name}')
    git(path, '--literal-pathspecs', 'add', '-A', '--', *names)
    staged = git(path, 'diff', '--cached', '--no-renames', '--name-only', '-z')
    require(set(staged.rstrip('\0').split('\0')) == set(names), 'Unexpected staged paths')
    git(path, 'diff', '--cached', '--check')
    tree = git(path, 'write-tree')
    execute(['gitleaks', 'protect', '--staged', '--redact'], cwd=path)
    require(tree == git(path, 'write-tree') and previous == git(path, 'rev-parse', 'HEAD').strip(),
            'Index or HEAD changed during scan')
    git(path, 'commit', '-m', f"{task['ticket']} Implement {task['plan']} (round {task['round']})")
    require(not git(path, 'status', '--porcelain'), 'Worktree changed during commit')
    return git(path, 'rev-parse', 'HEAD').strip()


class Supervisor:
    def __init__(self, job, network, browser, port):
        self.job = job
        self.network = network
        self.browser = browser
        self.port = port
        self.pack, ticket, slug = product.parse_job_id(job)
        matches = [p for p in self.pack.job_files() if p.parts[-5:] == (ticket, 'works', slug, 'job', 'job.json')]
        require(len(matches) == 1, 'Expected one existing Factory job')
        self.folder = matches[0].parent
        self.models = json.loads((ROOT / 'factory/models.json').read_text())
        self.logs = ROOT / '.dev' / 'runs' / ticket / slug
        self.logs.mkdir(parents=True, exist_ok=True, mode=0o700)

    def state(self):
        data = json.loads((self.folder / 'job.json').read_text())
        require(data['id'] == self.job and data.get('practice') is True,
                'Hosted execution requires a practice job')
        return data

    def jobcmd(self, verb, *args, **kwargs):
        return execute([BIN / 'job', verb, self.job, *args], **kwargs).strip()

    def choose(self, actions, report):
        prompt = ('You are the GPT-6 Sol Factory orchestrator. Use no tools. '
                  'Select the next safe step(s) from the exact available actions, in order. '
                  'Select all independent ready roles together. The host runs the commands, '
                  'checks gates and commits owned files. No publish, no human approval. '
                  'Return only a JSON array of exact action strings, or [] to stop if blocked.\n'
                  f'Practice job {self.job}. Factory report:\n{report}\nAvailable: {json.dumps(actions)}')
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'choice'
            with (self.logs / 'sol.log').open('a') as log:
                execute(['codex', 'exec', '--ephemeral', '--sandbox', 'read-only', '--model',
                         self.models['orchestrator']['model'], '--output-last-message', output, '-'],
                        input=prompt, stderr=log)
            selected = json.loads(output.read_text())
        require(isinstance(selected, list) and selected and all(a in actions for a in selected)
                and len(set(selected)) == len(selected), 'Sol stopped or returned invalid actions')
        print('Sol:', selected, flush=True)
        return selected

    def worker(self, role, brief, label, path=None, browser=False):
        args = [sys.executable, BIN / 'codex-agent', 'run', role, '--model', self.models['worker']['model']]
        if path:
            args.extend(['--add-dir', path])
        if browser:
            require(self.network, 'Browser acceptance requires --worker-network')
            args.append('--network')
        with tempfile.NamedTemporaryFile(dir=self.logs, prefix=role+'-', suffix='.log', delete=False) as log:
            print('Astra:', label, log.name, flush=True)
            result = execute(args, input=brief, stderr=log).strip()
        require(result, f'{label}: no worker result')
        print(label, result[:180], flush=True)
        return result

    def build(self, verb, tid):
        if verb != 'resume':
            self.jobcmd('task', tid, 'build')
        task = self.state()['tasks'][tid]
        path = Path(task['worktree']).resolve()
        repo = self.pack.repo_path(task['repo']).resolve()
        protected = self.pack.repos[task['repo']].get('protected_paths', [])
        head = verify_checkout(path, repo, task['branch'])
        require(not git(path, 'status', '--porcelain'), 'Task worktree must start clean')
        brief = self.jobcmd('brief', tid)
        brief += ('\nHosted build. Read the frozen plan and any current feedback, review findings, '
                  'acceptance failures and prior checks. Follow inbox and question rules. '
                  'The host owns staging, gitleaks and local commit. Do not write Git metadata. '
                  'Implement and test, then return exactly COMMIT_REQUEST as the final message '
                  'before writing final build.md and pr.md. A second invocation will finalize '
                  'the artifacts after commit. If blocked return STATUS: BLOCKED.')
        result = self.worker('factory-builder', brief, tid, path)
        require(result == 'COMMIT_REQUEST', f'{tid}: {result[:180]}')
        sha = commit_task(path, repo, task, protected, head)
        print('Committed', sha, flush=True)
        finish = self.jobcmd('brief', tid) + (
            f'\nFinalize this round. The host scanned the staged diff with gitleaks and committed {sha}. '
            'Verify the diff and tests, process inbox, finish decisions, build.md and pr.md. '
            'Do not edit application files or commit again. Return STATUS: READY or STATUS: BLOCKED.')
        result = self.worker('factory-builder', finish, tid+' finalize', path)
        require(result.splitlines()[0] == 'STATUS: READY', result[:200])
        self.jobcmd('task', tid, 'gate')

    def capture_shots(self, action):
        require(self.network, 'Use --worker-network for browser screenshots')
        # Workers run synchronously. A missing manifest would leave auto at "wait shots"
        # even though the worker exited. Check each result here, including retries.
        def capture(*args, feedback=''):
            brief = self.jobcmd('shots-start', *args)
            if feedback:
                brief += '\n' + feedback
            if self.browser:
                brief += f' Playwright ES module: {self.browser}.'
            self.worker('factory-pr-shots', brief, action, browser=True)

        if action != 'resume shots':
            capture()
        for attempt in range(3):
            try:
                self.jobcmd('shots-check', stderr=subprocess.STDOUT)
                return  # auto handles valid and explicitly blocked manifests.
            except subprocess.CalledProcessError as error:
                if error.returncode != 1:
                    raise
                if attempt == 2:
                    self.jobcmd('advance', 'needs-human', input=error.output)
                    raise ValueError(error.output) from error
                capture('--again', feedback=error.output)

    def dispatch(self, action):
        verb, *args = action.split()
        state = self.state()
        prefix = f"Job: {self.job}. Job folder: {self.folder}/."
        spec = f"Spec: v{state['spec_version']}."
        if verb == 'shots' or (action == 'resume shots' and state['stage'] == 'accepting'):
            self.capture_shots(action)
        elif verb in ('start', 'rebuild', 'resume'):
            self.build(verb, args[0])
        elif verb == 'design-accept':
            out = self.jobcmd('design-accept', args[0])
            self.worker('factory-accept-design',
                        f'{prefix} {spec} Plan: {args[0]}. 書き先: {out}', action)
            require(Path(out).is_file(), 'Missing viewpoints')
        elif action == 'advance accepting':
            self.jobcmd('advance', 'accepting')
        elif action == 'env up':
            print(self.jobcmd('env', 'up'), flush=True)
        elif action == 'env before':
            try:
                print(self.jobcmd('env', 'before', stderr=subprocess.STDOUT), flush=True)
            except subprocess.CalledProcessError as error:
                if error.returncode == 1:
                    self.jobcmd('advance', 'needs-human', input=error.output)
                raise
        elif action == 'regress':
            require(self.network, 'Use --worker-network for browser regression')
            try:
                print(execute([BIN / 'gate', self.job, '--regression'], stderr=subprocess.STDOUT), flush=True)
            except subprocess.CalledProcessError as error:
                # A failed scenario writes regression.md for auto. Missing prerequisites do not.
                if error.returncode == 2:
                    self.jobcmd('advance', 'needs-human', input=error.output)
                if error.returncode != 1:
                    raise
                print(error.output, flush=True)
        elif action == 'accept':
            require(self.network, 'Use --worker-network for browser acceptance')
            out = self.jobcmd('accept-start')
            plans = list(state.get('accept_design', {}))
            brief = (f"{prefix} Accept round: {state['accept_round']}. 出力先: {out}/. {spec} "
                     f"Read {out}/env.md and current feedback. Plans: {plans}. "
                     f"Viewpoints: {sorted(str(p) for p in (self.folder/'acceptance').glob('viewpoints-*.md'))}. "
                     "Exercise all cases in real Chromium with isolated contexts and save evidence. "
                     "Use the local test environment only. No login if env.md specifies none.")
            if self.browser:
                brief += f' Playwright ES module: {self.browser}.'
            self.worker('acceptance-runner', brief, action, browser=True)
            require((Path(out) / 'result.md').is_file(), 'Missing acceptance report')
        elif verb in ('review', 'attack', 'approve'):
            name = 'approve' if verb == 'approve' else args[0]
            role = {'approve': 'factory-approver', 'attack': 'factory-review-adversarial',
                    'review': 'factory-review-' + name}[verb]
            brief = self.jobcmd('brief', 'attack' if verb == 'attack' else 'review', name)
            self.jobcmd('started', 'approve' if verb == 'approve' else verb+'-'+name)
            self.worker(role, brief, action)
        else:
            raise ValueError(f'Unsupported action: {action}')

    def run(self):
        os.environ['FACTORY_NO_USAGE'] = '1'
        with (self.logs / 'lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.state()
            for tool in ('codex', 'git', 'gitleaks'):
                require(shutil.which(tool), 'Missing tool: ' + tool)
            print(execute([BIN / 'dashboard', '--ensure', str(self.port)]), flush=True)
            for _ in range(80):
                report = execute([BIN / 'auto', self.job])
                print(report, flush=True)
                data = self.state()
                if data['stage'] == 'human-review':
                    if data.get('accept_round') and not data.get('env'):
                        print(self.jobcmd('env', 'up'), flush=True)
                    return self.jobcmd('status')
                lines = [line.partition('#')[0].strip() for line in report.splitlines()]
                if 'advance needs-human' in lines:
                    self.jobcmd('advance', 'needs-human', input=report)
                    raise ValueError(report)
                actions = [line for line in lines if line and
                           (line.split()[0] in ('design-accept', 'start', 'rebuild', 'resume',
                                                'review', 'attack', 'approve', 'accept', 'shots')
                            or line in ('advance accepting', 'env up', 'env before', 'regress'))]
                require(actions, 'Manual decision or unsupported step: ' + report)
                selected = self.choose(actions, report)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    list(pool.map(self.dispatch, selected))
            raise ValueError('Action limit exceeded')
