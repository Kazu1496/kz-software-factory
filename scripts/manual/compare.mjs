#!/usr/bin/env node
// プロトタイプの 2〜3 案を 1 枚に並べた compare.html を作る（factory-design の「案を並べる」）。
// 案ごとの操作マニュアル（manual.mjs の出力: manual.md・step-NN.png、--video なら manual.webm・poster.jpg）を読み、
// 比べる軸の表と、案ごとの動画・手順の画面を横に並べる。外部の読み込みはしないので、案のフォルダと一緒に Artifact に載せられる。
//
// 使い方: node scripts/manual/compare.mjs <compare.json>
//   compare.html は compare.json と同じフォルダに書く。案の dir は compare.json からの相対パス
// 終了コード: 0 = 作れた / 1 = 案の manual.md が無い / 2 = 引数・compare.json の形式エラー
//
// compare.json の形式は scripts/manual/README.md「案を並べる」を参照。
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

const [definitionPath] = process.argv.slice(2);
if (!definitionPath) {
  console.error("usage: node compare.mjs <compare.json>");
  process.exit(2);
}

let def;
try {
  def = JSON.parse(readFileSync(definitionPath, "utf8"));
} catch (e) {
  console.error(`compare.json を読めない: ${definitionPath}: ${e.message}`);
  process.exit(2);
}
const formatErrors = validate(def);
if (formatErrors.length) {
  formatErrors.forEach((m) => console.error(`compare.json の形式エラー: ${m}`));
  process.exit(2);
}

const baseDir = dirname(definitionPath);
const missing = def.variants.filter((v) => !existsSync(join(baseDir, v.dir, "manual.md")));
if (missing.length) {
  missing.forEach((v) => console.error(`案「${v.name}」の manual.md が無い: ${join(baseDir, v.dir)}（先に manual.mjs を流す）`));
  process.exit(1);
}

const variants = def.variants.map((v) => ({
  ...v,
  steps: parseManual(readFileSync(join(baseDir, v.dir, "manual.md"), "utf8")),
  video: existsSync(join(baseDir, v.dir, "manual.webm")),
  poster: existsSync(join(baseDir, v.dir, "poster.jpg")),
}));
const out = join(baseDir, "compare.html");
writeFileSync(out, renderHtml(def, variants));
console.log(`--- 比較: ${out}（${variants.map((v) => `${v.name} ${v.steps.length} 手順`).join(" / ")}）`);

// manual.md の「## n. 見出し（AC-n）」「![…](step-NN.png)」「> 補足」を手順の並びに戻す
function parseManual(md) {
  const steps = [];
  for (const line of md.split("\n")) {
    const head = line.match(/^## (\d+)\. (.+)$/);
    if (head) steps.push({ n: +head[1], caption: head[2], image: null, note: "" });
    const img = line.match(/^!\[[^\]]*\]\(([^)]+)\)$/);
    if (img && steps.length) steps.at(-1).image = img[1];
    const note = line.match(/^> (.+)$/);
    if (note && steps.length) steps.at(-1).note = note[1];
  }
  return steps;
}

function validate(d) {
  const errors = [];
  if (!d || typeof d !== "object") return ["最上位がオブジェクトでない"];
  for (const key of ["title", "question"]) if (typeof d[key] !== "string" || !d[key].trim()) errors.push(`${key} が無い`);
  if (!Array.isArray(d.axes) || d.axes.length === 0) errors.push("axes（比べる軸）が無い");
  if (!Array.isArray(d.variants) || d.variants.length < 2 || d.variants.length > 3) {
    errors.push("variants は 2〜3 案");
    return errors;
  }
  const ids = new Set();
  for (const [i, v] of d.variants.entries()) {
    for (const key of ["id", "name", "dir", "idea"]) if (typeof v[key] !== "string" || !v[key].trim()) errors.push(`variants[${i}].${key} が無い`);
    if (ids.has(v.id)) errors.push(`variants[${i}].id が重なっている: ${v.id}`);
    ids.add(v.id);
    for (const axis of Object.keys(v.axes ?? {})) if (!d.axes?.includes(axis)) errors.push(`variants[${i}].axes の「${axis}」が axes に無い`);
  }
  if (d.recommend !== undefined && !ids.has(d.recommend)) errors.push(`recommend が案の id に無い: ${d.recommend}`);
  return errors;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}

function renderHtml(d, vs) {
  const head = vs.map((v) => `<th>${escapeHtml(v.name)}${d.recommend === v.id ? ' <span class="rec">推す案</span>' : ""}</th>`).join("");
  const axisRows = d.axes
    .map((a) => `<tr><th>${escapeHtml(a)}</th>${vs.map((v) => `<td>${escapeHtml(v.axes?.[a] ?? "—")}</td>`).join("")}</tr>`)
    .join("\n");
  const columns = vs
    .map((v) => {
      const media = v.video
        ? `<video src="${v.dir}/manual.webm"${v.poster ? ` poster="${v.dir}/poster.jpg"` : ""} controls playsinline preload="metadata"></video>`
        : "";
      const steps = v.steps
        .map(
          (s) =>
            `<section><h4>${s.n}. ${escapeHtml(s.caption)}</h4>${s.image ? `<img src="${v.dir}/${s.image}" alt="${escapeHtml(v.name)} 手順 ${s.n}" loading="lazy">` : ""}${s.note ? `<p class="note">${escapeHtml(s.note)}</p>` : ""}</section>`,
        )
        .join("\n");
      return `<div class="col"><h3>${escapeHtml(v.name)}</h3><p class="idea">${escapeHtml(v.idea)}</p>${media}<p class="count">${v.steps.length} 手順</p>\n${steps}</div>`;
    })
    .join("\n");
  return `<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(d.title)}</title>
<style>
:root{--bg:#fff;--fg:#1f2328;--muted:#59636e;--line:#d1d9e0;--accent:#0969da;--chip:#f6f8fa}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--line:#3d444d;--accent:#4493f8;--chip:#151b23}}
:root[data-theme="dark"]{--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--line:#3d444d;--accent:#4493f8;--chip:#151b23}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.7 system-ui,-apple-system,"Hiragino Sans",sans-serif}
main{max-width:1600px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0 0 8px}.q{margin:0 0 4px}.desc{color:var(--muted);margin:0 0 20px}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;margin:0 0 28px}
th,td{border:1px solid var(--line);padding:6px 10px;text-align:left;vertical-align:top}thead th{background:var(--chip)}
.rec{font-size:12px;color:var(--accent);border:1px solid var(--accent);border-radius:10px;padding:0 6px;margin-left:4px}
.cols{display:grid;grid-template-columns:repeat(${vs.length},minmax(0,1fr));gap:16px;align-items:start}
@media (max-width:820px){.cols{grid-template-columns:1fr}}
.col{border:1px solid var(--line);border-radius:8px;padding:12px}h3{font-size:17px;margin:0 0 4px}.idea{color:var(--muted);margin:0 0 10px}
video{width:100%;border:1px solid var(--line);border-radius:6px;background:#000}.count{color:var(--muted);margin:6px 0 12px}
section{margin:0 0 20px}h4{font-size:14px;margin:0 0 6px}
section img{max-width:100%;border:1px solid var(--line);border-radius:6px}.note{color:var(--muted);margin:4px 0 0;font-size:14px}
</style></head><body><main>
<h1>${escapeHtml(d.title)}</h1><p class="q">決めたいこと: ${escapeHtml(d.question)}</p>${d.description ? `<p class="desc">${escapeHtml(d.description)}</p>` : ""}
<div class="wrap"><table><thead><tr><th>比べる軸</th>${head}</tr></thead><tbody>
${axisRows}
</tbody></table></div>
<div class="cols">
${columns}
</div>
</main></body></html>`;
}
