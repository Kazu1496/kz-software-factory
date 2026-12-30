"""sample-board の手元の API（メモリの見本データ）と Vite の画面を、ブランチごとに空いているポートで起動・停止する。

使い方は env.sh。画面は http://127.0.0.1:<ポート>/ で、サインインは画面の URL の /auth/as?email=<見本の人のメール>。
起動の形はリポの e2e/run.mjs と同じ。起動したものは <ワークスペース>/.dev/dsb/<ブランチ>.json に残し、記録したものだけを止める。
"""

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("FACTORY_ROOT") or Path(__file__).resolve().parents[3])
REPO = "sample-board"
STATE = ROOT / ".dev" / "dsb"
NODE = os.environ.get("FACTORY_NODE") or "node"  # テストの差し替え
READY_SEC = float(os.environ.get("FACTORY_BOARD_READY_SEC") or 60)


def die(message):
    print(f"env.sh: {message}", file=sys.stderr)
    sys.exit(1)


def worktree_of(branch):
    out = subprocess.run(["git", "-C", str(ROOT / "repos" / REPO), "worktree", "list", "--porcelain"],
                         capture_output=True, text=True, check=True).stdout
    for block in out.split("\n\n"):
        lines = block.splitlines()
        if f"branch refs/heads/{branch}" in lines:
            return Path(lines[0].removeprefix("worktree "))
    return die(f"worktree が無い: {branch}")


def free_ports(n):
    socks = [socket.socket() for _ in range(n)]
    try:
        for s in socks:
            s.bind(("127.0.0.1", 0))
        return [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()


def state_file(branch):
    return STATE / (branch.replace("/", "__") + ".json")


def started_at(pid):
    """プロセスの開始時刻。無ければ空（pid が別のプロセスに使い回されたのを見分ける）。"""
    return subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def stop(branch):
    path = state_file(branch)
    if not path.exists():
        return
    for proc in json.loads(path.read_text())["procs"]:
        if proc["started"] and started_at(proc["pid"]) == proc["started"]:
            try:
                os.killpg(proc["pid"], signal.SIGTERM)
            except (ProcessLookupError, PermissionError):  # もう終わっている（macOS は終わりかけのグループに EPERM を返す）
                pass
    path.unlink()


def wait_ready(name, proc, url, log):
    deadline = time.monotonic() + READY_SEC
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        try:
            urllib.request.urlopen(url, timeout=2).close()
            return
        except urllib.error.HTTPError:
            return  # 応答が返ればよい（サインイン前の API は 401）
        except OSError:
            time.sleep(0.2)
    die(f"{name}が起動しなかった。{log} の最後:\n" + "\n".join(log.read_text(errors="replace").splitlines()[-20:]))


def up(branch):
    wt = worktree_of(branch)
    stop(branch)
    STATE.mkdir(parents=True, exist_ok=True)
    api_port, web_port = free_ports(2)
    api_url, web_url = f"http://127.0.0.1:{api_port}", f"http://127.0.0.1:{web_port}"
    specs = [
        ("手元の API", ["--import", "tsx", "packages/api/src/handlers/local-server.ts"], wt, {"PORT": str(api_port)}, f"{api_url}/rpc/me"),
        ("手元の画面", [str(wt / "node_modules" / "vite" / "bin" / "vite.js"), "--port", str(web_port), "--strictPort", "--host", "127.0.0.1"],
         wt / "packages" / "web", {"BOARD_API_URL": api_url}, web_url),
    ]
    running, procs = [], []
    try:
        for i, (name, args, cwd, extra, url) in enumerate(specs):
            log = state_file(branch).with_suffix(f".{i}.log")
            with log.open("w") as out:
                proc = subprocess.Popen([NODE, *args], cwd=cwd, env={**os.environ, **extra}, stdin=subprocess.DEVNULL,
                                        stdout=out, stderr=out, start_new_session=True)
            procs.append({"pid": proc.pid, "started": started_at(proc.pid)})
            state_file(branch).write_text(json.dumps({"url": web_url, "procs": procs}))
            running.append((name, proc, url, log))
        for item in running:
            wait_ready(*item)
    except BaseException:
        stop(branch)
        raise
    print(f"slot={branch}")
    print(f"{REPO}={web_url}")


def main(argv):
    if len(argv) >= 2 and argv[0] == "up":
        unknown = [r for r in argv[2:] if r != REPO]
        if unknown:
            die(f"知らないリポ: {', '.join(unknown)}")
        up(argv[1])
    elif len(argv) == 2 and argv[0] in ("down", "destroy"):
        stop(argv[1])
    else:
        die(f"up / down / destroy <ブランチ> のどれか: {' '.join(argv)}")


if __name__ == "__main__":
    main(sys.argv[1:])
