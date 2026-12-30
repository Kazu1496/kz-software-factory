#!/usr/bin/env node
// ポート 80 の振り分けプロキシ。Console は接続先が http://localhost:80（master は :8000）で固定なので、
// リクエスト元の FE のポート（Origin、無ければ Referer）から worktree のスロットを決め、その BE（18000+n）に転送する。
//   FE ポート 14200+n（Console）/ 14400+n（web-app）→ BE 18000+n
//   それ以外（従来の 4200 / 4400、Origin なし）→ `wt.sh default` で選んだスロット
// スロットの対応は .dev/slots.tsv を毎回読む（wt.sh で増減しても再起動不要）。
// あわせて :4200（Console）/ :4400（web-app）で待ち受け、遷移元と同じスロットの FE（14200+n / 14400+n）へ
// パスとクエリを保ったままリダイレクトする。Console の environment.hostingUrl / customerUrl が :4200 / :4400 固定で、
// 代行ログイン後の遷移などがスロットの FE に戻れないため。ポートが使用中（従来の ng serve 等）ならその分は待ち受けない。
// :8000 でも同じ振り分けをする（master の Console は接続先が localhost:8000、develop は :80）。使用中（手で起動した runserver 等）なら待ち受けない。
// --product sample-secondary のときは、同じことを sample-secondary のポートで行う (管理画面の接続先が localhost:8085 固定のため :8085 で待ち受ける)。
//   FE ポート 14300+n (管理画面) / 14500+n (募集サイト) → BE 18100+n。:4210 / :4410 宛ての遷移を 14300+n / 14500+n へリダイレクト
// 使い方: node scripts/dev/router.mjs [--port 80] [--product sample-product|sample-secondary]（通常は wt.sh が起動する）
import http from "node:http";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const PRODUCTS = {
  "sample-product": {
    label: "sample router", port: 80, extraPorts: [8000], defaultFile: "default", be: 18000, fe: [14200, 14400],
    legacy: [[4200, 14200, "Console"], [4400, 14400, "web-app"]],
  },
  "sample-secondary": {
    label: "sample-secondary router", port: 8085, defaultFile: "default-sample-secondary", be: 18100, fe: [14300, 14500],
    legacy: [[4210, 14300, "管理画面"], [4410, 14500, "募集サイト"]],
  },
};

const WS = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const STATE = join(WS, ".dev");
const arg = (name) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : undefined; };
const PRODUCT = PRODUCTS[arg("--product") ?? "sample-product"];
if (!PRODUCT) { console.error(`--product は ${Object.keys(PRODUCTS).join(" / ")} のどれか`); process.exit(2); }
const LISTEN = arg("--port") ? Number(arg("--port")) : PRODUCT.port;
const BE_BASE = PRODUCT.be;
const LABEL = PRODUCT.label;

function readSlots() {
  try {
    return readFileSync(join(STATE, "slots.tsv"), "utf8").split("\n").filter(Boolean)
      .map((l) => { const [slot, branch] = l.split("\t"); return { slot: Number(slot), branch }; });
  } catch { return []; }
}

function defaultSlot() {
  try { return Number(readFileSync(join(STATE, PRODUCT.defaultFile), "utf8").trim()) || null; } catch { return null; }
}

function slotFor(req) {
  const src = req.headers.origin || req.headers.referer || "";
  const m = src.match(/^https?:\/\/(?:localhost|127\.0\.0\.1):(\d+)/);
  if (m) {
    const port = Number(m[1]);
    for (const base of PRODUCT.fe) {
      if (port > base && port < base + 100) return { slot: port - base, how: `origin :${port}` };
    }
  }
  const d = defaultSlot();
  return d ? { slot: d, how: "default" } : null;
}

const server = http.createServer((req, res) => {
  const route = slotFor(req);
  const known = readSlots();
  if (!route || !known.some((s) => s.slot === route.slot)) {
    res.writeHead(502, { "content-type": "text/plain; charset=utf-8" });
    res.end(
      `${LABEL}: 振り分け先の BE がありません（${route ? `スロット ${route.slot} は未登録` : "Origin が worktree の FE ではなく、default も未設定"}）\n` +
      `登録済み: ${known.map((s) => `${s.slot}=${s.branch}`).join(", ") || "なし"}\n` +
      "scripts/dev/wt.sh up <backend の worktree> / wt.sh default <worktree> を確認してください\n",
    );
    return;
  }
  const upstream = http.request(
    { host: "127.0.0.1", port: BE_BASE + route.slot, method: req.method, path: req.url, headers: req.headers },
    (up) => { res.writeHead(up.statusCode ?? 502, up.headers); up.pipe(res); },
  );
  upstream.on("error", (e) => {
    if (res.headersSent) { res.destroy(); return; }
    res.writeHead(502, { "content-type": "text/plain; charset=utf-8" });
    res.end(`${LABEL}: スロット ${route.slot}（${route.how}）の BE :${BE_BASE + route.slot} に接続できません: ${e.code}\n`);
  });
  req.pipe(upstream);
});

server.listen(LISTEN, "127.0.0.1", () => console.log(`${LABEL} listening on :${LISTEN}`));

// ---- 同じ振り分けを別のポートでも ----
for (const extra of (PRODUCT.extraPorts ?? []).filter((p) => p !== LISTEN)) {
  const s = http.createServer((req, res) => server.emit("request", req, res));
  s.on("error", (e) => console.log(`${LABEL}: :${extra} は待ち受けません: ${e.code}`));
  s.listen(extra, "127.0.0.1", () => console.log(`${LABEL} listening on :${extra}`));
}

// ---- 従来の FE ポート → スロットの FE へのリダイレクト ----
for (const [legacy, base, label] of PRODUCT.legacy) {
  const redirector = http.createServer((req, res) => {
    const route = slotFor(req);
    if (!route) {
      res.writeHead(502, { "content-type": "text/plain; charset=utf-8" });
      res.end(`${LABEL}: :${legacy} の転送先のスロットが決まりません（遷移元が worktree の FE ではなく、default も未設定）\n`);
      return;
    }
    res.writeHead(302, { location: `http://localhost:${base + route.slot}${req.url}` });
    res.end();
  });
  redirector.on("error", (e) => console.log(`${LABEL}: :${legacy}（${label} のリダイレクト）は待ち受けません: ${e.code}`));
  redirector.listen(legacy, "127.0.0.1", () => console.log(`${LABEL} redirecting :${legacy} → ${label} ${base}+n`));
}
