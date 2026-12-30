"""scripts/e2e/lib.mjs: ログインの使い回しと、観点ごとの新しい画面。

本物の Chrome で小さなサイトを開く。Chrome か playwright-core（scripts/manual で npm install）が無ければ飛ばす。
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get("FACTORY_CHROME_PATH") or shutil.which("google-chrome") or
              shutil.which("chromium") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def node_modules():
    """worktree には node_modules が無いので、本体のチェックアウトのものも探す。"""
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            cwd=ROOT, capture_output=True, text=True).stdout.strip()
    for root in (ROOT, Path(common).parent):
        d = root / "scripts" / "manual" / "node_modules"
        if (d / "playwright-core" / "index.mjs").exists():
            return d
    return None


NODE_MODULES = node_modules()

HOME = """<!doctype html><input id="memo"><script>
const t = new URLSearchParams(location.search).get("token");
(async () => {
  if (t) {
    const r = await fetch("/session?token=" + t);
    if (r.ok) { localStorage.setItem("session", await r.text()); history.replaceState(null, "", "/home"); }
  }
  const ok = await fetch("/check?session=" + localStorage.getItem("session"));
  if (!ok.ok) location.href = "/login";
})();
</script>"""

SCRIPT = """
import { openSession, runCases } from "%(lib)s";
const session = await openSession({ loginUrlFile: "%(url)s" });
const run = async ({ page, requests }) => {
  await page.goto("%(site)s/home");
  await page.waitForLoadState("networkidle");
  const before = await page.locator("#memo").inputValue();
  await page.locator("#memo").fill("前の観点の入力");
  const draft = await page.evaluate(() => sessionStorage.getItem("draft"));
  await page.evaluate(() => sessionStorage.setItem("draft", "x"));
  await page.evaluate(() => fetch("/api/save", { method: "POST", body: "a" }).then((r) => r.text()));
  return { ok: before === "" && draft === null, fact: page.url(), posts: requests.filter((r) => r.method).length };
};
console.log(JSON.stringify(await runCases(session, "%(dir)s/shots", [{ no: "A1", run }, { no: "A2", run }])));
await session.browser.close();
"""

OLD_SCRIPT = """
import { openSession, runCases } from "%(lib)s";
const { browser, page } = await openSession({ loginUrlFile: "%(url)s" });
await page.locator("#memo").fill("残る");
const run = async (p) => ({ ok: p === page && (await page.locator("#memo").inputValue()) === "残る", fact: "" });
console.log(JSON.stringify(await runCases(page, "%(dir)s/shots", [{ no: "A1", run }, { no: "A2", run }])));
await browser.close();
"""


@unittest.skipUnless(shutil.which("node") and NODE_MODULES and CHROME.is_file(), "node・playwright-core・Chrome のどれかが無い")
class E2eLibTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "scripts" / "manual").mkdir(parents=True)
        (self.tmp / "scripts" / "manual" / "node_modules").symlink_to(NODE_MODULES)
        (self.tmp / "scripts" / "e2e").mkdir()
        shutil.copy(ROOT / "scripts" / "e2e" / "lib.mjs", self.tmp / "scripts" / "e2e" / "lib.mjs")
        self.tokens, self.session, self.logins = set(), None, 0
        test = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, code, body=""):
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body.encode())

            def do_GET(self):
                path, _, query = self.path.partition("?")
                value = query.partition("=")[2]
                if path == "/session":  # リンクは 1 回で使い切り。ログインし直すと前のセッションは切れる
                    if value not in test.tokens:
                        return self.reply(401)
                    test.tokens.remove(value)
                    test.logins += 1
                    test.session = f"s{test.logins}"
                    return self.reply(200, test.session)
                if path == "/check":
                    return self.reply(200 if value == test.session else 401)
                self.reply(200, "login" if path == "/login" else HOME)

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.reply(200, "ok")

            def log_message(self, *a):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.site = f"http://127.0.0.1:{server.server_port}"
        self.url = self.tmp / "login-url.txt"
        self.state = self.tmp / ".login-url.txt.state.json"

    def issue(self, token):
        self.tokens.add(token)
        self.url.write_text(f"{self.site}/home?token={token}\n")

    def flow(self, script=SCRIPT):
        path = self.tmp / "run.mjs"
        path.write_text(script % {"lib": self.tmp / "scripts/e2e/lib.mjs", "url": self.url, "site": self.site, "dir": self.tmp})
        return subprocess.run(["node", str(path)], capture_output=True, text=True, timeout=90,
                              env={k: v for k, v in os.environ.items() if k != "ONLY"} | {"FACTORY_CHROME_PATH": str(CHROME)})

    def test_each_case_starts_on_a_new_logged_in_screen(self):
        self.issue("t1")
        r = self.flow()
        self.assertEqual(r.returncode, 0, r.stderr)
        for c in json.loads(r.stdout):
            self.assertEqual((c["ok"], c["fact"], c["posts"]), (True, f"{self.site}/home", 1), c)
        self.assertTrue((self.tmp / "shots" / "A2.png").exists())
        self.assertEqual(self.logins, 1)

    def test_login_is_reused_until_the_link_is_reissued(self):
        self.issue("t1")
        self.assertEqual(self.flow().returncode, 0)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        r = self.flow()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.logins, 1)
        self.issue("t2")
        r = self.flow()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.logins, 2)

    def test_stops_when_the_saved_login_is_dead(self):
        self.issue("t1")
        self.assertEqual(self.flow().returncode, 0)
        self.session = "別のログイン"
        r = self.flow()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("login-link.sh で発行し直す", r.stderr)
        self.assertNotIn("token=", r.stderr)

    def test_error_does_not_show_the_login_url(self):
        self.url.write_text("http://127.0.0.1:1/home?token=t1\n")  # 開けないポート
        r = self.flow()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("画面を開けない", r.stderr)
        self.assertNotIn("t1", r.stderr)

    def test_old_scripts_that_pass_a_page_keep_one_screen(self):
        self.issue("t1")
        r = self.flow(OLD_SCRIPT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([c["ok"] for c in json.loads(r.stdout)], [True, True])


if __name__ == "__main__":
    unittest.main()
