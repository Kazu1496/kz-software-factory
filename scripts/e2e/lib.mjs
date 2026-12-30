// Playwright でローカルの画面（wt.sh で起動した BE / Console / web-app）を確かめるための共通部品。
// acceptance-runner（受け入れ条件の確認）が、観点ごとの確認スクリプトから import して使う。
// 使い方と前提（ログインリンク・送信の遮断・個人名の置き換え）は scripts/e2e/README.md。
import { chromium } from "../manual/node_modules/playwright-core/index.mjs";
import { mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { basename, dirname, join } from "node:path";

// 外部への送信（アクセス解析・問い合わせウィジェット）は止める。Console はログインリンクの URL（トークン付き）を GA に送るため
const BLOCK = /google-analytics|googletagmanager|zdassets|zendesk/;

// ログインした状態を残すファイル。ログイン URL と同じく秘密情報として扱う（factory は画面を止めるときに両方消す）
const statePath = (loginUrlFile) => join(dirname(loginUrlFile), `.${basename(loginUrlFile)}.state.json`);
const mtime = (path) => statSync(path, { throwIfNoEntry: false })?.mtimeMs ?? 0;

// 新しいコンテキストに画面を 1 つ開き、変更系の API とコンソールのエラーを集める
async function openScreen(browser, { viewport, storageState }) {
  const context = await browser.newContext({ viewport, locale: "ja-JP", storageState });
  await context.route((url) => BLOCK.test(url.toString()), (r) => r.abort());
  const page = await context.newPage();
  const requests = [];
  // 変更系の API（POST・PUT・PATCH・DELETE）の送信内容と応答を残す。「送られた値」を観点の証拠にするため
  page.on("request", (r) => {
    if (r.method() !== "GET" && /\/api\//.test(r.url()) && !/login/.test(r.url())) {
      requests.push({ method: r.method(), url: r.url().replace(/\?.*/, ""), body: r.postData() });
    }
  });
  page.on("response", async (r) => {
    const q = r.request();
    if (q.method() !== "GET" && /\/api\//.test(r.url()) && !/login/.test(r.url())) {
      let text = "";
      try {
        text = (await r.text()).slice(0, 500);
      } catch {}
      requests.push({ status: r.status(), url: r.url().replace(/\?.*/, ""), text });
    }
  });
  const consoleErrors = [];
  page.on("console", (m) => m.type() === "error" && consoleErrors.push(m.text().split("\n")[0]));
  return { context, page, requests, consoleErrors };
}

// 開いた先がログイン画面でなければ true
async function isLoggedInAt(page, url) {
  await page.goto(url, { timeout: 60000 }).catch((e) => {
    // Playwright のエラーは開いた URL（トークン付き）を含むので、除いてから投げる
    throw new Error(`画面を開けない: ${e.message.split("\n")[0].replace(/https?:\S+/g, "<URL>")}`);
  });
  await page.waitForLoadState("networkidle", { timeout: 30000 }).catch(() => {});
  await page.waitForTimeout(3000);
  return !/login/.test(page.url());
}

// ログイン済みの画面を返す。loginUrlFile は scripts/e2e/login-link.sh が書いたファイル。
// リンクは 1 回で使い切りなので、ログインした状態をファイルに残し、次に流すときも使う。リンクが発行し直されていたら、ログインし直す
export async function openSession({ loginUrlFile, viewport = { width: 1440, height: 1000 }, headless = true } = {}) {
  const executablePath = process.env.FACTORY_CHROME_PATH;
  const browser = await chromium.launch(executablePath ? { executablePath, headless } : { channel: "chrome", headless });
  try {
    const saved = loginUrlFile && statePath(loginUrlFile);
    const reuse = saved && mtime(saved) > mtime(loginUrlFile) ? JSON.parse(readFileSync(saved, "utf8")) : null;
    const base = await openScreen(browser, { viewport, storageState: reuse?.storageState });
    if (loginUrlFile && !(await isLoggedInAt(base.page, reuse?.url ?? readFileSync(loginUrlFile, "utf8").trim()))) {
      throw new Error("ログインできていない。リンクの期限切れ・使用済みか、同じ MEMBER で別にログインした可能性。login-link.sh で発行し直す");
    }
    if (saved && !reuse) {
      rmSync(saved, { force: true });
      const state = { url: base.page.url(), storageState: await base.context.storageState() };
      writeFileSync(saved, JSON.stringify(state), { mode: 0o600 });
    }
    // ログインだけを引き継いだ新しい画面（base の cookie と localStorage を写す。sessionStorage と入力中の値は引き継がない）
    const newScreen = async () => openScreen(browser, { viewport, storageState: await base.context.storageState() });
    return { browser, ...base, newScreen };
  } catch (e) {
    await browser.close();
    throw e;
  }
}

// Angular Material のダイアログ（Console のモーダル）の一番手前
export const dialog = (page) => page.locator("mat-dialog-container").last();

// 見えている入力エラーの文言（.invalid-feedback）を集める
export async function visibleErrors(scope) {
  return scope
    .locator(".invalid-feedback")
    .evaluateAll((es) => es.filter((e) => e.offsetParent && e.innerText.trim()).map((e) => e.innerText.trim()));
}

// 証拠のスクリーンショット。dir/<id>.png に撮る（観点の ID をファイル名にする）
export async function evidence(page, dir, id) {
  mkdirSync(dir, { recursive: true });
  const path = `${dir}/${id}.png`;
  await page.screenshot({ path });
  return path;
}

// 開発版だけで出る表示を消す。ページを開くたび（goto の後）に呼ぶ
// - Next.js の開発用オーバーレイ（nextjs-portal）
// - Google マップの「このページでは Google マップが正しく読み込まれませんでした」（API キーが開発用のため）。OK を押して閉じる
// 隠したことは結果に書く（本番では出ない表示なので、合否には使わない）
export async function hideDevOverlays(page) {
  await page.addStyleTag({ content: "nextjs-portal{display:none!important}" }).catch(() => {});
  // 地図が PC 用・SP 用で 2 つあり、ダイアログも 2 つ出る。上に固定のヘッダー等が重なり通常のクリックが届かないことがあるので、DOM の click で全部押す
  await page.locator(".dismissButton").evaluateAll((bs) => bs.forEach((b) => b.click())).catch(() => {});
}

// 1 つの画面の複数のケースを 1 本のスクリプトで流すための入れ物。
// session は openSession の戻り値。cases は [{ no, run: async ({ page, requests, consoleErrors }) => ({ ok: boolean, fact: string }) }]。
// ケースごとに新しい画面で始める（前のケースの入力や開いたモーダルが残って、見かけの NG が出るため）。ログインは引き継ぐ。
// ケースごとに結果を返し、スクリーンショットは 1 ケース 1 枚（<dir>/<no>.png）。NG のときだけ全画面（<no>_full.png）も撮る。
// session の代わりに page を渡すと、その画面を使い回して run(page) を呼ぶ（この形で書かれた過去の確認スクリプトのため）
export async function runCases(session, dir, cases) {
  mkdirSync(dir, { recursive: true });
  const results = [];
  // ONLY=A3,A7 で、その観点だけを流す（直したあとの流し直しで、OK だった観点を流し直さない）
  const only = (process.env.ONLY || "").split(",").map((s) => s.trim()).filter(Boolean);
  for (const c of cases) {
    if (only.length && !only.includes(String(c.no))) continue;
    const screen = session.newScreen ? await session.newScreen() : null;
    const page = screen?.page ?? session;
    let r;
    try {
      r = await c.run(screen ?? page);
    } catch (e) {
      r = { ok: false, fact: `例外: ${String(e).split("\n")[0]}` };
    }
    await page.screenshot({ path: `${dir}/${c.no}.png` });
    if (!r.ok) await page.screenshot({ path: `${dir}/${c.no}_full.png`, fullPage: true });
    await screen?.context.close();
    results.push({ no: c.no, ...r });
  }
  return results;
}

export async function center(locator) {
  await locator.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await locator.page().waitForTimeout(300);
}

// PR に載せる前後のスクリーンショットを、同じ手順・幅・テーマで撮り、shots.json の rows の並びを返す（決まりは rules/pr-screenshots.md）。
// before・after は { url, loginUrlFile }（ログインの要らない画面は url だけ）。
// views は [{ name, screen, width, height, dark, only, run }]。
//   name: 画像の名前（英数字。<name>-before.png・<name>-after.png になる）/ screen: 表の 1 列目に書く画面と状態
//   only: "after"（新しい画面）か "before"（消した画面）なら、その側だけ撮る
//   run: async (page, url, side) => 撮る範囲の locator（返さなければ見えている範囲）。画面を開き、確かめる要素が出るまで待つ
export async function shootPairs({ before, after, dir, views }) {
  mkdirSync(dir, { recursive: true });
  const rows = views.map((v) => ({ screen: `${v.screen}（${v.width}px${v.dark ? "・ダーク" : ""}）`, before: null, after: null }));
  for (const [side, target] of Object.entries({ before, after })) {
    const todo = views.map((v, i) => [v, rows[i]]).filter(([v]) => !v.only || v.only === side);
    if (!todo.length) continue;
    const { browser, page } = await openSession({ loginUrlFile: target.loginUrlFile });
    try {
      for (const [v, row] of todo) {
        await page.setViewportSize({ width: v.width, height: v.height ?? 900 });
        await page.emulateMedia({ colorScheme: v.dark ? "dark" : "light", reducedMotion: "reduce" });
        const area = await v.run(page, target.url, side);
        await hideDevOverlays(page);
        const file = `${v.name}-${side}.png`;
        await (area ?? page).screenshot({ path: `${dir}/${file}`, animations: "disabled", caret: "hide" });
        row[side] = file;
      }
    } finally {
      await browser.close();
    }
  }
  return rows;
}
