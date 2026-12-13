#!/usr/bin/env node
// プロトタイプの操作マニュアル（Markdown + 手順ごとのスクリーンショット）を、手順書（JSON）から作る。
// 手順を最後まで実行できたか・未定義の API・エラーも一覧にするので、画面の確認（センサー）を兼ねる。
//
// 使い方: node scripts/manual/manual.mjs <手順書.json> <出力ディレクトリ> [--server-log <dev サーバのログ>] [--video]
//   --server-log: web-app の getServerSideProps で呼ばれた未定義の API（[SSR]）も一覧に入れる
//   --video: 手順を通しで録画し、手順の見出しを章にした manual.webm と、動画と静止画を並べた manual.html も作る
//            （ステークホルダーへの共有・MEMBER 向けマニュアル用。入力はゆっくり打ち、操作の前に対象を枠で示す）
// 終了コード: 0 = 全手順を実行でき、エラーなし / 1 = 失敗した手順かエラーがある / 2 = 引数・手順書の形式エラー
//
// 手順書の形式は scripts/manual/README.md を参照。
import { chromium } from "playwright-core";
import { mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Rec, encode, poster } from "./rec.mjs";

const ACTIONS = ["goto", "click", "fill", "select", "press", "wait"];
// 外部への送信（アクセス解析・問い合わせウィジェット）は止める。Console はログインリンクの URL（トークン付き）を GA に送るため
const DEFAULT_BLOCK = ["google-analytics", "googletagmanager", "zdassets", "zendesk"];
// Angular の要素 ID 衝突の警告。既存の画面から出るもので、プロトタイプの不具合ではない
const DEFAULT_IGNORE = ["NG0912"];

const args = process.argv.slice(2);
const logIndex = args.indexOf("--server-log");
const serverLog = logIndex >= 0 ? args.splice(logIndex, 2)[1] : null;
const videoIndex = args.indexOf("--video");
const video = videoIndex >= 0;
if (video) args.splice(videoIndex, 1);
const [scenarioPath, outDir] = args;
if (!scenarioPath || !outDir || (logIndex >= 0 && !serverLog)) {
  console.error("usage: node manual.mjs <scenario.json> <out-dir> [--server-log <path>] [--video]");
  process.exit(2);
}

let scenario;
try {
  scenario = JSON.parse(expandDates(readFileSync(scenarioPath, "utf8")));
} catch (e) {
  console.error(`手順書を読めない: ${scenarioPath}: ${e.message}`);
  process.exit(2);
}
const formatErrors = validate(scenario);
if (formatErrors.length) {
  formatErrors.forEach((m) => console.error(`手順書の形式エラー: ${m}`));
  process.exit(2);
}

mkdirSync(outDir, { recursive: true });
// 前回の画像だけを消す（手順が減ったときに古い画像を残さないため）。ディレクトリと manual.md は消さない。
// mo などのビューアが開いているパスを保つため
for (const f of readdirSync(outDir)) if (/^step-\d+(-failed)?\.png$/.test(f)) rmSync(join(outDir, f));
for (const f of ["manual.webm", "manual.marks.json", "poster.jpg", "manual.html"]) rmSync(join(outDir, f), { force: true });
// 実行中にログへ追記された分だけを読む
const logStart = serverLog ? statSync(serverLog).size : 0;
const ignore = [...DEFAULT_IGNORE, ...(scenario.ignoreConsole ?? [])].map((p) => new RegExp(p));

const browser = await chromium.launch({ channel: "chrome", headless: true });
// 録画はフレームを全部メモリに持つので、動画のときは画面を少し小さくする
const viewport = scenario.viewport ?? (video ? { width: 1280, height: 860 } : { width: 1440, height: 900 });
const context = await browser.newContext({ viewport, locale: "ja-JP", deviceScaleFactor: 1 });
const block = [...DEFAULT_BLOCK, ...(scenario.block ?? [])].map((p) => new RegExp(p));
await context.route((url) => block.some((re) => re.test(url.toString())), (r) => r.abort());
// 画面に出る社名・個人名などを置き換える（動作確認用の MEMBER の名前を共有用の動画に残さない）
if (scenario.mask?.length) {
  await context.addInitScript((pairs) => {
    const fix = (root) => {
      const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      let n;
      while ((n = w.nextNode())) {
        let v = n.nodeValue;
        for (const [from, to] of pairs) v = v.split(from).join(to);
        if (v !== n.nodeValue) n.nodeValue = v;
      }
    };
    new MutationObserver(() => document.body && fix(document.body)).observe(document, {
      subtree: true,
      childList: true,
      characterData: true,
    });
  }, scenario.mask.map((m) => [m.from, m.to]));
}
// 画面のスクリプトより先に localStorage を入れる（モックの権限の切り替えなど）
if (scenario.localStorage) {
  await context.addInitScript((items) => {
    for (const [k, v] of Object.entries(items)) window.localStorage.setItem(k, v);
  }, scenario.localStorage);
}
const page = await context.newPage();
// ログインは手順の前に済ませる（録画にも手順にも入れない）。ローカルの BE はログインリンクの URL を使う（scripts/e2e/README.md）
if (scenario.login) {
  const loginUrl = scenario.login.url ?? readFileSync(scenario.login.urlFile, "utf8").trim();
  await page.goto(loginUrl, { timeout: 60000 });
  await page.waitForLoadState("networkidle", { timeout: 30000 }).catch(() => {});
  await page.waitForTimeout(scenario.login.wait ?? 3000);
}
const rec = video ? new Rec(page, viewport) : null;

const undefinedApis = new Map();
const errors = new Map(); // 1 行目 → 件数（同じエラーが再描画のたびに出るのでまとめる）
let current = 0;
page.on("console", (msg) => {
  const text = msg.text();
  if (countUndefinedApi(text)) return;
  if (msg.type() === "error" && !ignore.some((re) => re.test(text))) addError(text);
});
page.on("pageerror", (err) => addError(err.message));

function countUndefinedApi(text) {
  const m = text.match(/\[mock\] 未定義の API: (\S+ [^\s（]+(?: \[SSR\])?)/);
  if (m) undefinedApis.set(m[1], (undefinedApis.get(m[1]) ?? 0) + 1);
  return Boolean(m);
}

function addError(text) {
  const key = `手順 ${current}: ${text.split("\n")[0].slice(0, 200)}`;
  errors.set(key, (errors.get(key) ?? 0) + 1);
}

const lines = [`# ${scenario.title}`, ""];
if (scenario.description) lines.push(scenario.description, "");
let failed = null;
const shots = []; // manual.html 用: [番号, 見出し, 画像, 補足]

for (const [i, step] of scenario.steps.entries()) {
  current = i + 1;
  const num = String(current).padStart(2, "0");
  try {
    // 最初の goto は録画しない（読み込み中の白い画面を動画の頭に入れない）
    if (rec && !rec.on && !(i === 0 && step.goto !== undefined)) await rec.start();
    if (rec?.on) rec.mark(step.caption);
    await run(step);
    if (rec && !rec.on) {
      await rec.start();
      rec.mark(step.caption);
    }
    const image = `step-${num}.png`;
    const target = step.highlight ?? step.click ?? step.fill?.locator ?? step.select?.locator;
    const undo = target ? await highlight(target) : null;
    await page.screenshot({ path: join(outDir, image), fullPage: step.fullPage ?? false });
    if (undo) await undo();
    const ac = step.ac ? `（${[].concat(step.ac).join("・")}）` : "";
    lines.push(`## ${current}. ${step.caption}${ac}`, "", `![手順 ${current}](${image})`, "");
    if (step.note) lines.push(`> ${step.note}`, "");
    shots.push([current, step.caption, image, step.note ?? ""]);
  } catch (e) {
    failed = `手順 ${current}「${step.caption}」: ${e.message.split("\n")[0]}`;
    await page.screenshot({ path: join(outDir, `step-${num}-failed.png`) }).catch(() => {});
    break;
  }
}

let videoInfo = null;
if (rec?.on && !failed) {
  const r = await rec.stop();
  await encode(browser, r, join(outDir, "manual.webm"), viewport);
  poster(r, join(outDir, "poster.jpg"));
  writeFileSync(join(outDir, "manual.marks.json"), JSON.stringify({ marks: r.marks, end: r.end }));
  writeFileSync(join(outDir, "manual.html"), renderHtml(scenario, r, shots));
  videoInfo = `${r.end.toFixed(1)} 秒・章 ${r.marks.length}`;
}
await browser.close();
if (serverLog) {
  const added = readFileSync(serverLog).subarray(logStart).toString("utf8");
  for (const line of added.split("\n")) countUndefinedApi(line);
}
writeFileSync(join(outDir, "manual.md"), lines.join("\n"));

console.log(`--- マニュアル: ${join(outDir, "manual.md")}（${failed ? current - 1 : scenario.steps.length}/${scenario.steps.length} 手順）`);
if (videoInfo) console.log(`--- 動画: ${join(outDir, "manual.html")}（${videoInfo}）`);
else if (video) console.log("--- 動画: 作っていない（失敗した手順がある）");
if (failed) console.log(`--- 失敗した手順\n    ${failed}`);
console.log(`--- 未定義の API（handlers/screens に足す候補${serverLog ? "。[SSR] はサーバ側で呼ばれたもの" : "。SSR 分は --server-log を付けると出る"}）`);
for (const [api, n] of undefinedApis) console.log(`    ${n} ${api}`);
console.log(`--- エラー（${DEFAULT_IGNORE.join(", ")} と ignoreConsole は除く）`);
for (const [e, n] of errors) console.log(`    ${n} ${e}`);
process.exit(failed || errors.size ? 1 : 0);

async function run(step) {
  // dev サーバは初めて開くページをその場でコンパイルするので、既定は長めにとる
  const timeout = step.timeout ?? 30000;
  if (step.goto !== undefined) {
    await page.goto(new URL(step.goto, scenario.baseUrl).toString(), { timeout: 60000 });
    // モックの待ち時間（150ms）ぶんの通信が落ち着くまで待つ。常に通信している画面もあるので、待ちきれなくても進む
    await page.waitForLoadState("networkidle", { timeout }).catch(() => {});
  } else if (step.click !== undefined) {
    await showTarget(step.click, timeout);
    await page.locator(step.click).first().click({ timeout });
  } else if (step.fill !== undefined) {
    const el = page.locator(step.fill.locator).first();
    if (video) {
      // 動画では入力の様子が分かるように、1 文字ずつ打つ
      await showTarget(step.fill.locator, timeout);
      await el.fill("", { timeout });
      await el.pressSequentially(step.fill.value, { delay: 70, timeout });
    } else {
      await el.fill(step.fill.value, { timeout });
    }
  } else if (step.select !== undefined) {
    await showTarget(step.select.locator, timeout);
    await page.locator(step.select.locator).first().selectOption(step.select.value, { timeout });
  } else if (step.press !== undefined) {
    await page.locator(step.press.locator).first().press(step.press.key, { timeout });
  } else if (step.wait !== undefined) {
    await page.waitForTimeout(step.wait);
  }
  if (step.expectUrl) await page.waitForURL((url) => url.pathname === step.expectUrl, { timeout });
  if (step.expect) await page.locator(step.expect).first().waitFor({ state: "visible", timeout });
  // 操作後の再描画・モックの応答を待つ
  await page.waitForTimeout(step.settle ?? 400);
  // 「出ないこと」は待っても確かめられないので、再描画を待ったあとの時点で見る
  for (const locator of [].concat(step.expectHidden ?? [])) {
    if (await page.locator(locator).first().isVisible()) throw new Error(`見えないはずの要素が見えている: ${locator}`);
  }
}

// 動画のときだけ、操作の前に対象を枠で示して少し待つ（見る人が目で追えるように）
async function showTarget(locator, timeout) {
  if (!video) return;
  const el = page.locator(locator).first();
  await el.waitFor({ state: "visible", timeout }).catch(() => {});
  await el.scrollIntoViewIfNeeded().catch(() => {});
  const undo = await highlight(locator);
  await page.waitForTimeout(700);
  if (undo) await undo();
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}

// 動画（章送り付き）と、手順ごとの静止画を 1 枚にした HTML。Artifact にそのまま載せられるよう、外部の読み込みはしない
function renderHtml(s, r, shots) {
  const chapters = r.marks
    .map(([t, label], i) => `<li><button data-t="${t}">${i + 1}. ${escapeHtml(label)}</button><span>${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}</span></li>`)
    .join("\n");
  const steps = shots
    .map(([n, caption, image, note]) => `<section><h3>${n}. ${escapeHtml(caption)}</h3><img src="${image}" alt="手順 ${n}" loading="lazy">${note ? `<p class="note">${escapeHtml(note)}</p>` : ""}</section>`)
    .join("\n");
  return `<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(s.title)}</title>
<style>
:root{--bg:#fff;--fg:#1f2328;--muted:#59636e;--line:#d1d9e0;--accent:#0969da;--chip:#f6f8fa}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--line:#3d444d;--accent:#4493f8;--chip:#151b23}}
:root[data-theme="dark"]{--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--line:#3d444d;--accent:#4493f8;--chip:#151b23}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.7 system-ui,-apple-system,"Hiragino Sans",sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0 0 8px}.desc{color:var(--muted);margin:0 0 20px}
.player{display:grid;grid-template-columns:minmax(0,1fr) 280px;gap:16px;align-items:start}
@media (max-width:820px){.player{grid-template-columns:1fr}}
video{width:100%;border:1px solid var(--line);border-radius:8px;background:#000}
ol{list-style:none;margin:0;padding:0;border:1px solid var(--line);border-radius:8px;max-height:60vh;overflow:auto}
li{display:flex;justify-content:space-between;gap:8px;padding:6px 10px;border-bottom:1px solid var(--line)}
li:last-child{border-bottom:0}li.on{background:var(--chip)}
li button{all:unset;cursor:pointer;color:var(--accent)}li span{color:var(--muted);font-variant-numeric:tabular-nums}
h2{font-size:18px;margin:36px 0 12px}section{margin:0 0 28px}h3{font-size:16px;margin:0 0 8px}
section img{max-width:100%;border:1px solid var(--line);border-radius:6px}.note{color:var(--muted);margin:6px 0 0}
</style></head><body><main>
<h1>${escapeHtml(s.title)}</h1>${s.description ? `<p class="desc">${escapeHtml(s.description)}</p>` : ""}
<div class="player"><video id="v" src="manual.webm" poster="poster.jpg" controls playsinline preload="metadata"></video><ol id="ch">
${chapters}
</ol></div>
<h2>手順ごとの画面</h2>
${steps}
</main><script>
const v=document.getElementById("v"),items=[...document.querySelectorAll("#ch li")];
items.forEach(li=>li.querySelector("button").addEventListener("click",e=>{v.currentTime=+e.target.dataset.t;v.play()}));
v.addEventListener("timeupdate",()=>{let k=0;items.forEach((li,i)=>{if(+li.querySelector("button").dataset.t<=v.currentTime+0.05)k=i});items.forEach((li,i)=>li.classList.toggle("on",i===k))});
</script></body></html>`;
}

// 手順書の日付を今日から決める（固定の日付は日が経つと最短日などの条件から外れて通らなくなる）。
// {{today}} / {{today+30d}} / {{today-1d}} / {{today+6m}} / {{monthEnd+1m}}（その月の末日）。
// 末尾に :slash を付けると YYYY/MM/DD、無ければ YYYY-MM-DD
function expandDates(text) {
  return text.replace(/\{\{(today|monthEnd)(?:([+-]\d+)([dm]))?(:slash)?\}\}/g, (_, base, n, unit, slash) => {
    const d = new Date();
    d.setHours(0, 0, 0, 0);
    if (unit === "d") d.setDate(d.getDate() + Number(n));
    if (unit === "m") {
      d.setDate(1);
      d.setMonth(d.getMonth() + Number(n));
    }
    if (base === "monthEnd") d.setMonth(d.getMonth() + 1, 0);
    else if (unit === "m") {
      const today = new Date().getDate();
      const last = new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate();
      d.setDate(Math.min(today, last));
    }
    const pad = (v) => String(v).padStart(2, "0");
    const sep = slash ? "/" : "-";
    return [d.getFullYear(), pad(d.getMonth() + 1), pad(d.getDate())].join(sep);
  });
}

async function highlight(locator) {
  const el = page.locator(locator).first();
  if (!(await el.isVisible().catch(() => false))) return null;
  const prev = await el.evaluate((node) => {
    const before = { outline: node.style.outline, offset: node.style.outlineOffset };
    node.style.outline = "3px solid #e5484d";
    node.style.outlineOffset = "2px";
    return before;
  });
  return () =>
    el.evaluate((node, before) => {
      node.style.outline = before.outline;
      node.style.outlineOffset = before.offset;
    }, prev).catch(() => {});
}

function validate(s) {
  const out = [];
  if (typeof s?.title !== "string") out.push("title（文字列）が無い");
  if (typeof s?.baseUrl !== "string") out.push("baseUrl（文字列）が無い");
  if (!Array.isArray(s?.steps) || s.steps.length === 0) out.push("steps（1 つ以上）が無い");
  if (s?.login && typeof s.login.url !== "string" && typeof s.login.urlFile !== "string") out.push("login には url か urlFile（文字列）が要る");
  for (const [i, m] of (s?.mask ?? []).entries()) if (typeof m?.from !== "string" || typeof m?.to !== "string") out.push(`mask[${i}]: from と to（文字列）が要る`);
  for (const [i, step] of (Array.isArray(s?.steps) ? s.steps : []).entries()) {
    if (typeof step.caption !== "string") out.push(`steps[${i}]: caption が無い`);
    const actions = ACTIONS.filter((a) => step[a] !== undefined);
    if (actions.length !== 1) out.push(`steps[${i}]: 操作（${ACTIONS.join(" / ")}）はちょうど 1 つ（いま ${actions.length} つ）`);
  }
  return out;
}
