"""Launch GPT-6 Sol against the full Unix Factory engine."""
import argparse,json,os,re,shutil,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def command(executable,job,headless=False,output=None,worker_network=False):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*-[0-9]+/[a-zA-Z0-9][a-zA-Z0-9_-]*",job):
        raise ValueError("job must be TICKET-123/slug")
    config=json.loads((ROOT/'factory/models.json').read_text(encoding='utf-8'))
    prompt=(ROOT/'factory/runtimes/orchestrator.md').read_text(encoding='utf-8')
    prompt+=f"\nCoordinate existing job {job}. Inspect: python3 factory/bin/job status {job}."
    args=[executable]+(['exec'] if headless else [])
    args+=['--model',config['orchestrator']['model'],'--cd',str(ROOT),'--sandbox','workspace-write']
    if worker_network:
        args+=['-c','sandbox_workspace_write.network_access=true']
    if output:
        if not headless:raise ValueError('--output requires --headless')
        args+=['--output-last-message',str(output)]
    return args+['--',prompt]
def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job');parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--hosted',action='store_true',help='Run practice jobs with Sol and sibling workers')
    parser.add_argument('--playwright',type=Path,help='Installed Playwright ES module for browser acceptance')
    parser.add_argument('--dashboard-port',type=int,default=18900)
    parser.add_argument('--headless',action='store_true',help='Use codex exec and wait for its final result')
    parser.add_argument('--output',type=Path,help='Final message file (with --headless)')
    parser.add_argument('--worker-network',action='store_true',help='Allow orchestrator shell networking for independent Codex workers and authorized local browser checks')
    args=parser.parse_args(argv)
    try:
        cmd=command('codex',args.job,args.headless,args.output,args.worker_network)
        if args.dry_run:
            print(json.dumps(cmd,ensure_ascii=False,indent=2));return 0
        if os.name=='nt':raise ValueError('Run the full Factory inside WSL2 on Windows; see docs/codex.md.')
        executable=shutil.which('codex')
        if not executable:raise ValueError('Codex CLI is required; install it and sign in first.')
        env={**os.environ,'FACTORY_NO_USAGE':'1'}
        check=subprocess.run([sys.executable,str(ROOT/'factory/bin/job'),'status',args.job],cwd=ROOT,env=env)
        if check.returncode:return check.returncode
        if args.hosted:
            from factory.lib.host_runner import Supervisor
            summary=Supervisor(args.job,args.worker_network,args.playwright,args.dashboard_port).run()
            if args.output:args.output.write_text(summary+'\n',encoding='utf-8')
            print(summary)
            return 0
        result=subprocess.run(command(executable,args.job,args.headless,args.output,args.worker_network),cwd=ROOT,env=env)
        return result.returncode if result.returncode>=0 else 1
    except (OSError,ValueError,subprocess.CalledProcessError) as exc:
        print(f'orchestrator: {exc}',file=sys.stderr);return 2
if __name__=='__main__':sys.exit(main())
