// Playwright でローカルの画面（wt.sh で起動した BE / Console / web-app）を確かめるための共通部品。
// acceptance-runner（受け入れ条件の確認）が、観点ごとの確認スクリプトから import して使う。
// 使い方と前提（ログインリンク・送信の遮断・個人名の置き換え）は scripts/e2e/README.md。
import { chromium } from "../manual/node_modules/playwright-core/index.mjs";
import { readFileSync, mkdirSync } from "node:fs";

// 外部への送信（アクセス解析・問い合わせウィジェット）は止める。Console はログインリンクの URL（トークン付き）を GA に送るため
const BLOCK = /google-analytics|googletagmanager|zdassets|zendesk/;

// ログイン済みのページを返す。loginUrlFile は scripts/e2e/login-link.sh が書いたファイル。
// 同じ MEMBER でログインし直すと前のセッションが切れるので、1 回の確認スクリプトでは 1 つのブラウザを使い回す
export async function openSession({ loginUrlFile, viewport = { width: 1440, height: 1000 }, headless = true } = {}) {
  const browser = await chromium.launch({ channel: "chrome", headless });
  const context = await browser.newContext({ viewport, locale: "ja-JP" });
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
  if (loginUrlFile) {
    await page.goto(readFileSync(loginUrlFile, "utf8").trim(), { timeout: 60000 });
    await page.waitForLoadState("networkidle", { timeout: 30000 }).catch(() => {});
    await page.waitForTimeout(3000);
    if (/login/.test(page.url())) throw new Error(`ログインできていない（${page.url()}）。トークンの期限切れか、別のブラウザでログインし直した可能性`);
  }
  return { browser, context, page, requests, consoleErrors };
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
// cases は [{ no, run: async (page) => ({ ok: boolean, fact: string }) }]。
// ケースごとに結果を返し、スクリーンショットは 1 ケース 1 枚（<dir>/<no>.png）。NG のときだけ全画面（<no>_full.png）も撮る
export async function runCases(page, dir, cases) {
  mkdirSync(dir, { recursive: true });
  const results = [];
  // ONLY=A3,A7 で、その観点だけを流す（直したあとの流し直しで、OK だった観点を流し直さない）
  const only = (process.env.ONLY || "").split(",").map((s) => s.trim()).filter(Boolean);
  for (const c of cases) {
    if (only.length && !only.includes(String(c.no))) continue;
    let r;
    try {
      r = await c.run(page);
    } catch (e) {
      r = { ok: false, fact: `例外: ${String(e).split("\n")[0]}` };
    }
    await page.screenshot({ path: `${dir}/${c.no}.png` });
    if (!r.ok) await page.screenshot({ path: `${dir}/${c.no}_full.png`, fullPage: true });
    results.push({ no: c.no, ...r });
  }
  return results;
}

export async function center(locator) {
  await locator.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await locator.page().waitForTimeout(300);
}
