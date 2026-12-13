// factory のダッシュボードのレビュー画面（#review/<job>/<task>）。
// job の PR のレビューを、差分・要件・全体像・AI の指摘を見て採否とコメントを決め、PR に投稿するまでこの画面で済ませる。
// データはビルド（build-review-page.py --data-only）が書いた review.data.json を /api/review で受け取り、
// 書き込みは /api/review/save、投稿は /api/review/post（どちらも pr-review の review_store.py と同じ処理）。
// 単体の /pr-review のページ（template.html）と同じ操作を、ダッシュボードの見た目で出す。
// 画面は Shadow DOM の中に描く（ダッシュボードの CSS と名前がぶつからないように）。
(function () {
  'use strict'

  const LIBS = {
    marked: 'https://cdn.jsdelivr.net/npm/marked@12.0.2/lib/marked.esm.js',
    purify: 'https://cdn.jsdelivr.net/npm/dompurify@3.1.6/dist/purify.es.mjs',
    mermaid: 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs',
    shiki: 'https://esm.sh/shiki@1.22.0',
  }

  const CSS = `
:host{
  --ground:#050505; --surface:#0b0b0b; --surface-2:#111; --surface-3:#1a1a1a;
  --ink:#ececec; --ink-2:#c2c2c2; --ink-3:#8f8f8f;
  --line:#242424; --line-strong:#333;
  --accent:#ff6a1f; --mark:#ff6a1f; --mark-soft:#1c120b;
  --ai:#b18cff; --ai-soft:#15111f;
  --warn:#ffb020; --warn-soft:#1d160a; --warn-line:#7a5410;
  --pass:#7fcf85;
  --add:#7fcf85; --add-bg:#0f1c11; --add-gutter:#16301a;
  --del:#ff6b6b; --del-bg:#1f1012; --del-gutter:#3a1a1d;
  --hunk-bg:#10141a; --hunk-ink:#8f8f8f;
  --hover:rgba(255,255,255,.04);
  --sans:"Inter","SF Pro Display",-apple-system,BlinkMacSystemFont,"Hiragino Sans","Segoe UI",sans-serif;
  --mono:"JetBrains Mono","SF Mono",ui-monospace,Menlo,Consolas,monospace;
  display:block; color:var(--ink); font:14px/1.6 var(--sans); color-scheme:dark;
}
*{box-sizing:border-box}
[hidden]{display:none!important}
img{max-width:100%}
code,pre,.mono{font-family:var(--mono)}
a{color:var(--ink); text-decoration-color:var(--line-strong); text-underline-offset:3px}
a:hover{text-decoration-color:currentColor}
:focus-visible{outline:2px solid var(--accent); outline-offset:2px}
kbd{font-family:var(--mono); font-size:11px; padding:0 5px; border:1px solid var(--line-strong); border-bottom-width:2px; border-radius:3px; color:var(--ink-2)}
p{margin:.6em 0}
.note{font-size:13px; color:var(--ink-3)}

/* --- 見出し（ダッシュボードの header と工程の帯にそろえる）--- */
header.top{display:flex; align-items:center; gap:12px 18px; flex-wrap:wrap; padding:26px 32px 18px}
header.top h1{margin:0; font:500 18px var(--mono); letter-spacing:.1em; text-transform:uppercase; color:var(--ink)}
.crumb{flex:1 1 260px; font:12px var(--mono); letter-spacing:.06em; color:var(--ink-3); text-transform:uppercase; min-width:0; overflow-wrap:anywhere}
.crumb b{color:var(--accent); font-weight:500}
.head-right{display:flex; align-items:center; gap:10px; margin-left:auto}
.back,header.top .btn{font:13px var(--mono); letter-spacing:.06em; text-transform:uppercase; color:var(--ink-2); background:#0d0d0d; border:1px solid var(--line-strong); border-radius:6px; padding:7px 12px; cursor:pointer; text-decoration:none; line-height:1.4}
.back:hover,header.top .btn:hover{color:var(--ink); background:#0d0d0d}
.strip{margin:0 32px 22px; display:grid; grid-template-columns:minmax(260px,3fr) repeat(4,minmax(110px,1fr)); border:1px solid var(--line); background:var(--surface); overflow-x:auto}
.strip > div{padding:16px 14px 14px; border-right:1px solid var(--line); min-width:0}
.strip > div:last-child{border-right:0}
.strip .k{font:11px var(--mono); letter-spacing:.08em; text-transform:uppercase; color:var(--ink-3)}
.strip .v{font:17px var(--mono); letter-spacing:.04em; color:var(--ink); margin-top:4px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis}
.strip .eyebrow{color:var(--accent)}
.strip h2{margin:4px 0 0; font:500 15px/1.45 var(--sans); color:var(--ink); text-wrap:pretty}
.plus{color:var(--add)} .minus{color:var(--del)}
.tabs{position:sticky; top:0; z-index:40; display:flex; gap:2px; padding:0 32px; overflow-x:auto; background:#050505; border-bottom:1px solid var(--line)}
.tabs button{position:relative; font:12px var(--mono); letter-spacing:.08em; text-transform:uppercase; padding:12px 12px; border:0; background:none; color:var(--ink-3); cursor:pointer; display:inline-flex; gap:8px; align-items:center; white-space:nowrap}
.tabs button:hover{color:var(--ink)}
.tabs button[aria-selected="true"]{color:var(--ink)}
.tabs button[aria-selected="true"]::after{content:""; position:absolute; left:10px; right:10px; bottom:-1px; height:2px; background:var(--accent)}
.tabs .n{color:var(--accent); font-size:10.5px}
.tabs .cnt{min-width:18px; padding:0 6px; border:1px solid var(--line-strong); border-radius:3px; color:var(--ink-2); font-size:11px; line-height:17px; text-align:center}
.tabs .cnt:empty{display:none}

.view{padding:26px 32px 96px}
/* 要件・全体像などはダッシュボードのパネル（四隅の括弧）に入れる。ファイルは左右の列があるので入れない */
.view:not(.files){position:relative; margin:22px 32px 96px; padding:22px 24px 24px; border:1px solid var(--line); background:var(--surface); --cb:var(--ink-3);
  background-image:linear-gradient(var(--cb),var(--cb)),linear-gradient(var(--cb),var(--cb)),linear-gradient(var(--cb),var(--cb)),linear-gradient(var(--cb),var(--cb)),linear-gradient(var(--cb),var(--cb)),linear-gradient(var(--cb),var(--cb)),linear-gradient(var(--cb),var(--cb)),linear-gradient(var(--cb),var(--cb));
  background-repeat:no-repeat; background-size:12px 1px,1px 12px,12px 1px,1px 12px,12px 1px,1px 12px,12px 1px,1px 12px;
  background-position:8px 8px,8px 8px,calc(100% - 8px) 8px,calc(100% - 8px) 8px,8px calc(100% - 8px),8px calc(100% - 20px),calc(100% - 8px) calc(100% - 8px),calc(100% - 8px) calc(100% - 20px)}
@media (max-width:900px){ .strip{grid-template-columns:repeat(4,minmax(0,1fr))} .strip > div:first-child{grid-column:1/-1; border-right:0; border-bottom:1px solid var(--line)} }
@media (max-width:700px){ .view{padding:18px 16px 72px} .view:not(.files){margin:16px 16px 72px; padding:18px 16px 20px} header.top{padding:16px 16px 12px} .strip{margin:0 16px 16px; grid-template-columns:repeat(2,minmax(0,1fr))} .strip > div:nth-child(3){border-right:0} .tabs{padding:0 8px} }
.view-head{display:flex; align-items:baseline; gap:8px 20px; flex-wrap:wrap; margin:0 0 20px}
.view-head h2{font:500 15px var(--mono); letter-spacing:.06em; text-transform:uppercase; margin:0}
.view-head .note{margin:0; flex:1 1 360px}
.view h3{font:500 12px var(--mono); letter-spacing:.06em; text-transform:uppercase; color:var(--ink-2)}

/* 要件 */
.goal{font:300 21px/1.6 var(--sans); margin:0 0 22px; text-wrap:pretty}
.req-layout{display:grid; grid-template-columns:minmax(0,1fr) minmax(300px,28%); gap:20px; align-items:start}
@media (max-width:1100px){ .req-layout{grid-template-columns:1fr} }
.req-main{display:grid; grid-template-columns:1fr 1fr; gap:12px}
.req-main > .tbl-wrap{grid-column:1 / -1; margin:0}
@media (max-width:800px){ .req-main{grid-template-columns:1fr} }
.req-side{display:flex; flex-direction:column; gap:12px}
.req-box,.tr-extra{background:var(--surface); border:1px solid var(--line); padding:14px 18px}
.req-box h3,.tr-extra h3{margin:0 0 8px}
.req-box ul,.tr-extra ul{margin:0; padding-left:1.2em; font-size:14px; line-height:1.65}
.req-box li,.tr-extra li{margin:0 0 6px}
li.none{list-style:none; margin-left:-1.2em; color:var(--ink-3)}
.src{display:inline-block; margin-left:6px; padding:0 6px; border:1px solid var(--line-strong); border-radius:3px; color:var(--ink-3); font:11px/1.7 var(--mono); vertical-align:1px; white-space:nowrap}
details.quote{background:var(--surface); border:1px solid var(--line)}
details.quote summary{cursor:pointer; padding:10px 16px; font-size:13px; color:var(--ink-2)}
details.quote blockquote{margin:0; padding:2px 18px 16px; font-size:14px; line-height:1.85}
.tbl-wrap{overflow-x:auto; border:1px solid var(--line); background:var(--surface); margin:14px 0}
table{border-collapse:collapse; width:100%; font-size:14px}
.req-table{min-width:720px}
th,td{text-align:left; padding:11px 14px; border-bottom:1px solid var(--line); vertical-align:top; line-height:1.65}
thead th{font:11px var(--mono); letter-spacing:.06em; text-transform:uppercase; color:var(--ink-3); background:var(--surface-2)}
tbody tr:last-child td{border-bottom:none}
code{overflow-wrap:anywhere}
/* 図は document の側で（ダッシュボードの body の字で）大きさを測って描くので、表示も同じ字にする（等幅だとラベルが切れる） */
pre.mermaid{font:14px/1.5 var(--sans); white-space:normal}
td code{font-size:12px; background:var(--surface-3); padding:1px 6px; border-radius:3px; overflow-wrap:anywhere}
.req-table td.ai{background:var(--surface-2)}
.req-table tr.grp th{background:var(--surface); padding:8px 14px 0; border-bottom:none}
.req-table tr.grp th.ai{color:var(--ai); border-top:2px solid var(--ai)}
.req-table th.ai{background:var(--surface-2)}
.req-table .n{width:1%; white-space:nowrap; font-family:var(--mono); font-size:12.5px; color:var(--accent)}
.req-table td.cond{font-weight:500; width:30%; min-width:220px}
.req-table td.where{min-width:240px; width:24%}
.req-table td.where code{display:block; width:fit-content; max-width:100%; margin:0 0 4px}
.req-table td.st{width:180px}
.req-table td.none{color:var(--ink-3)}
.req-table .part{display:block; font-size:12.5px; color:var(--ink-2); margin:0 0 4px}
.chip{display:inline-block; font:11px var(--mono); padding:1px 8px; border-radius:2px; white-space:nowrap; border:1px solid var(--line-strong); color:var(--ink-2)}
.tr-note{margin:6px 0 0; font-size:12.5px; color:var(--ink-2)}

/* 全体像 */
.ov-sec{display:grid; grid-template-columns:200px minmax(0,1fr); gap:24px; padding:22px 0; border-top:1px solid var(--line)}
.ov-sec:first-child{border-top:none; padding-top:4px}
@media (max-width:900px){ .ov-sec{grid-template-columns:1fr; gap:8px} }
.ov-h{display:flex; align-items:baseline; gap:10px; margin:0; font:500 13px var(--mono); letter-spacing:.06em; text-transform:uppercase}
.ov-n{color:var(--accent); font-size:11px}
.ov-body > :first-child{margin-top:0}
.ov-body p{margin:0 0 8px; font-size:14.5px; line-height:1.75}
.ov-lead{font-size:16px!important}
.ov-refs{font-size:13px!important; color:var(--ink-3)}
.ov-refs a{color:var(--accent)}
.ov-approach{margin:0; padding-left:1.4em; display:flex; flex-direction:column; gap:12px}
.ov-approach li::marker{color:var(--accent); font-family:var(--mono)}
.ov-approach li p{margin:0 0 4px}
.ov-steps{display:flex; flex-wrap:wrap; gap:6px}
.steplink{display:inline-flex; gap:6px; align-items:baseline; padding:1px 10px; border:1px solid var(--line-strong); border-radius:3px; font-size:12.5px; color:var(--ink-2); text-decoration:none}
.steplink:hover{border-color:var(--accent); color:var(--accent)}
.steplink .n{font-family:var(--mono); font-size:11px; color:var(--accent)}
.ov-alt{margin-top:16px; padding:12px 16px; background:var(--surface-2)}
.ov-alt h4{margin:0 0 6px; font:500 11px var(--mono); letter-spacing:.06em; text-transform:uppercase; color:var(--ink-2)}
.ov-alt ul{margin:0; padding-left:1.2em; font-size:14px}
.ov-fig{margin:0 0 20px}
.ov-fig figcaption{display:flex; gap:10px; align-items:baseline; margin:0 0 8px; font-size:14px; font-weight:500}
.ov-fig .kind{font:11px var(--mono); color:var(--ai); border:1px solid var(--line-strong); border-radius:3px; padding:0 8px}
.legend{display:flex; flex-wrap:wrap; gap:6px 16px; list-style:none; margin:8px 0 0; padding:0; font-size:12.5px; color:var(--ink-2)}
.legend li{display:inline-flex; align-items:center; gap:6px}
.legend .hint{color:var(--ink-3)}
.sw{width:14px; height:14px; border-radius:3px; border:1.5px solid var(--line-strong)}
.sw.added{background:var(--add-bg); border-color:var(--add)}
.sw.changed{background:var(--warn-soft); border-color:var(--warn)}
.sw.removed{background:var(--del-bg); border-color:var(--del); border-style:dashed}
.chg{display:inline-block; font:11px var(--mono); padding:0 8px; border-radius:3px; border:1px solid var(--line-strong)}
.chg.add{border-color:var(--add); color:var(--add)} .chg.modify{border-color:var(--warn); color:var(--warn)} .chg.remove{border-color:var(--del); color:var(--del)}
p.none{color:var(--ink-3)}
.diagram{background:var(--surface); border:1px solid var(--line); padding:16px; overflow-x:auto}
.callout{border-left:3px solid var(--accent); background:var(--mark-soft); padding:12px 16px; margin:0 0 20px}
.callout .t{font:11px var(--mono); letter-spacing:.06em; text-transform:uppercase; color:var(--accent); margin-bottom:2px}
.callout p{margin:0; font-size:14px}

/* バッジ（PR に投稿する TextBlaze のバッジの色） */
.bd{display:inline-block; font:700 11px/1.8 var(--mono); padding:0 7px; border-radius:3px; color:#fff; vertical-align:1px}
select.bdsel{font:700 12px var(--mono); padding:2px 6px; border-radius:3px; border:1px solid transparent; color:#fff}
.bd-must,select.bdsel.bd-must{background:#e05d44} .bd-ask,select.bdsel.bd-ask{background:#a4a61d} .bd-nits,select.bdsel.bd-nits{background:#6e9a00}
.bd-imo,select.bdsel.bd-imo{background:#fe7d37} .bd-next,select.bdsel.bd-next{background:#8a2be2}
select.bdsel option{background:var(--surface); color:var(--ink)}

/* ファイル: 読む順番 / 差分 / いま読んでいるファイルのメモ */
.files{display:grid; grid-template-columns:var(--rail-w) minmax(0,1fr) var(--pane-w); --rail-w:230px; --pane-w:320px; padding:0}
.rv.no-rail .files{--rail-w:0px} .rv.no-rail .rail{display:none}
.rv.no-pane .files{--pane-w:0px} .rv.no-pane .pane{display:none}
@media (max-width:1180px){ .files{--pane-w:0px} .files > .pane{display:none} }
/* 列を畳む（display:none）と後ろの要素が前の列に詰まるので、差分とメモ欄の列を決めておく */
.files > .fmain{grid-column:2} .files > .pane{grid-column:3}
@media (max-width:860px){ .files{grid-template-columns:1fr} .files > .fmain,.files > .pane{grid-column:auto} }
.rail{position:sticky; top:var(--top-h); align-self:start; height:calc(100vh - var(--top-h)); overflow-y:auto; display:flex; flex-direction:column; padding:18px 12px 16px; border-right:1px solid var(--line); background:#080808}
@media (max-width:860px){ .rail{position:static; height:auto; border-right:none; border-bottom:1px solid var(--line)} }
.rail ol{list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:1px}
.rail a{display:grid; grid-template-columns:22px 1fr auto; gap:8px; align-items:baseline; padding:5px 8px; border-radius:4px; text-decoration:none; color:var(--ink-2); font-size:13px}
.rail a:hover{background:#111; color:var(--ink)}
.rail a[aria-current="true"]{background:#161616; color:var(--ink)}
.rail a .n{font-family:var(--mono); font-size:11px; color:var(--accent)}
.rail a .cnt{font-family:var(--mono); font-size:11px; color:var(--accent)}
.rail a.done .lbl{color:var(--ink-3); text-decoration:line-through; text-decoration-color:var(--line-strong)}
.rail a.done .n{color:var(--pass)}
.prog{margin:0 8px 10px; font:11px var(--mono); letter-spacing:.04em; color:var(--ink-3)}
.prog .track{height:2px; background:var(--surface-3); margin-top:6px; overflow:hidden}
.prog .fill{height:100%; width:0; background:var(--accent); transition:width .25s ease}
.storenote{margin-top:auto; padding:14px 8px 0; font-size:11.5px; line-height:1.6; color:var(--ink-3); overflow-wrap:anywhere}
.keys{font-size:11.5px; color:var(--ink-3); margin:12px 8px 0; line-height:2}
.fmain{padding:18px 28px 96px; min-width:0}
@media (max-width:700px){ .fmain{padding:14px 10px 72px} }
.ftools{display:flex; gap:8px 16px; align-items:center; flex-wrap:wrap; margin:0 0 14px; font-size:12.5px; color:var(--ink-3)}
.ftools .note{margin:0; flex:1 1 420px}

.file{background:var(--surface); border:1px solid var(--line); margin:0 0 28px; scroll-margin-top:var(--top-h)}
.file > header{position:sticky; top:var(--top-h); z-index:5; display:grid; grid-template-columns:auto minmax(0,1fr) auto auto; gap:12px; align-items:center; padding:8px 16px; background:#101010; border-bottom:1px solid var(--line)}
.file .num{font-family:var(--mono); font-size:12px; color:var(--accent)}
.file .paths{min-width:0}
.file .paths .lb{font:500 13px var(--mono); letter-spacing:.04em; line-height:1.4}
.file .paths .p{font-family:var(--mono); font-size:12px; color:var(--ink-2); word-break:break-all; line-height:1.5}
.file .paths .p .dim{color:var(--ink-3)}
.file .stat{font-family:var(--mono); font-size:12px; white-space:nowrap}
.cmtcount{font:11px var(--mono); white-space:nowrap; color:var(--accent)}
.file .summary{padding:14px 20px; border-bottom:1px solid var(--line); font-size:14px; line-height:1.8}
.file .summary::before{content:"この step で変わること"; display:block; font:11px var(--mono); letter-spacing:.06em; color:var(--ai); margin-bottom:2px}
.file .summary p{margin:0 0 .5em}
.file .summary .mermaid{background:var(--surface-2); padding:8px; text-align:center; margin-top:8px}

pre.diff{margin:0; padding:0 0 8px; overflow-x:auto; font-size:12.5px; line-height:1.7; background:var(--surface); tab-size:4}
pre.diff .ln{display:grid; grid-template-columns:14.5ch 2ch minmax(0,1fr); padding-right:20px; color:var(--ink)}
pre.diff .code{white-space:pre-wrap; overflow-wrap:anywhere}
.rv.nowrap pre.diff .ln{min-width:max-content; grid-template-columns:14.5ch 2ch max-content}
.rv.nowrap pre.diff .code{white-space:pre; overflow-wrap:normal}
pre.diff .ln::before{content:attr(data-g); position:sticky; left:0; z-index:1; padding-right:1ch; margin-right:1ch; text-align:right; white-space:pre; color:var(--ink-3); background:#0e0e0e; border-right:1px solid var(--line); user-select:none; -webkit-user-select:none}
pre.diff .sg{color:var(--ink-3); user-select:none; -webkit-user-select:none}
pre.diff .ln.a{background:var(--add-bg)} pre.diff .ln.a::before{background:var(--add-gutter); color:var(--ink-2)} pre.diff .ln.a .sg{color:var(--add); font-weight:600}
pre.diff .ln.d{background:var(--del-bg)} pre.diff .ln.d::before{background:var(--del-gutter); color:var(--ink-2)} pre.diff .ln.d .sg{color:var(--del); font-weight:600}
pre.diff .ln.h{color:var(--hunk-ink); background:var(--hunk-bg); font-size:11.5px; padding-top:3px; padding-bottom:3px; border-top:1px solid var(--line); border-bottom:1px solid var(--line)}
pre.diff .ln.f{display:block; font-weight:600; font-size:12.5px; padding:8px 16px; background:var(--surface-3); border-bottom:1px solid var(--line); position:sticky; left:0}
pre.diff .ln.f::before{display:none}
pre.diff .ln.x{display:none}
pre.diff .ln.m{color:var(--ink-3); font-size:11.5px}
pre.diff .mir{display:none}
.rv.split pre.diff{display:grid; grid-template-columns:7ch 2ch minmax(0,1fr) 7ch 2ch minmax(0,1fr)}
.rv.split.nowrap pre.diff{grid-template-columns:7ch 2ch minmax(max-content,1fr) 7ch 2ch minmax(max-content,1fr)}
.rv.split pre.diff .ln{padding-right:0; min-width:0}
.rv.split pre.diff .ln.d,.rv.split pre.diff .ln.a,.rv.split pre.diff .ln.c{display:grid; grid-template-columns:subgrid}
.rv.split pre.diff .ln.d{grid-column:1/4}
.rv.split pre.diff .ln.a{grid-column:4/7}
.rv.split pre.diff .ln.c,.rv.split pre.diff .ln.h,.rv.split pre.diff .ln.f,.rv.split pre.diff .ln.m{grid-column:1/-1}
.rv.split pre.diff .ln::before{position:static; content:attr(data-o)}
.rv.split pre.diff .ln.a::before{content:attr(data-n); border-left:1px solid var(--line-strong)}
.rv.split pre.diff .ln.c .mir{display:block}
.rv.split pre.diff .ln.c .gn2{text-align:right; white-space:pre; padding-right:1ch; margin-right:1ch; color:var(--ink-3); background:#0e0e0e; border-left:1px solid var(--line-strong); border-right:1px solid var(--line); user-select:none; -webkit-user-select:none}
.rv.split pre.diff .gn2::before{content:attr(data-n)}
.rv.split pre.diff .code{padding-right:12px}
pre.diff .tgroup{white-space:normal}
.rv.split pre.diff .tgroup{grid-column:1/-1; padding-left:16px}
pre.diff .ln.sel{cursor:pointer}
pre.diff .ln.sel:hover{box-shadow:inset 0 0 0 9999px var(--hover)}
pre.diff .ln.sel:hover::before{color:var(--ink)}
pre.diff .ln.has::before{color:var(--mark); font-weight:600; box-shadow:inset 3px 0 0 var(--mark)}
pre.diff .ln.aimk::before{box-shadow:inset 3px 0 0 var(--ai); color:var(--ai); font-weight:600}

.seg{display:flex; gap:4px; margin-bottom:8px}
.seg button,.viewtoggle button{font:11.5px var(--mono); letter-spacing:.06em; text-transform:uppercase; padding:3px 10px; border:1px solid transparent; border-radius:3px; background:none; color:var(--ink-3); cursor:pointer}
.seg button[aria-pressed="true"],.viewtoggle button[aria-pressed="true"]{border-color:var(--line-strong); color:var(--ink)}
.viewtoggle{display:flex; gap:4px; padding:8px 16px; border-bottom:1px solid var(--line); background:#0e0e0e}
.md-view{padding:6px 28px 20px; font-size:15px; max-width:80ch}
.md-view [data-line]{cursor:pointer}
.md-view [data-line]:hover{box-shadow:-8px 0 0 var(--line-strong)}
.md-view [data-line].has{box-shadow:-8px 0 0 var(--mark)}
.md-view h1,.md-view h2,.md-view h3,.md-view h4{margin:1.4em 0 .5em; line-height:1.45; font-weight:500}
.md-view h1{font-size:1.45em} .md-view h2{font-size:1.25em; border-bottom:1px solid var(--line); padding-bottom:.2em} .md-view h3{font-size:1.1em}
.md-view table{border-collapse:collapse; margin:.8em 0; font-size:13.5px; display:block; overflow-x:auto}
.md-view th,.md-view td{border:1px solid var(--line); padding:5px 9px}
.md-view th{background:var(--surface-2)}
.md-view code{background:var(--surface-3); padding:1px 4px; border-radius:3px; font-size:.88em}
.md-view pre.code{background:var(--surface-2); padding:10px 14px; overflow-x:auto; font-size:12.5px; border:1px solid var(--line)}
.md-view pre.code code{background:none; padding:0}
.md-view .adm{border-left:3px solid var(--ai); background:var(--ai-soft); padding:6px 14px; margin:.9em 0}
.md-view .adm.warning{border-color:var(--warn-line); background:var(--warn-soft)}
.md-view .adm.danger{border-color:var(--del); background:var(--del-bg)}
.md-view .adm > .adm-t{font-weight:600; margin:.2em 0}
.md-view .mermaid{background:var(--surface-2); padding:8px; text-align:center}
.md-view .added{background:var(--add-bg)}
.md-view .md-file{font-family:var(--mono); font-size:12px; color:var(--ink-3); border-bottom:1px solid var(--line); margin:18px 0 4px}

/* 行コメント（人が書くのでオレンジ）・AI の指摘（紫） */
.thread{white-space:normal; font-family:var(--sans); font-size:14px; line-height:1.7; margin:6px 20px 10px 16.5ch; padding:10px 12px; max-width:80ch; border:1px solid var(--line-strong); border-left:3px solid var(--mark); background:#0d0d0d}
.md-view .thread{margin-left:0}
.thread .hd{display:flex; justify-content:space-between; align-items:baseline; gap:10px; flex-wrap:wrap; margin-bottom:6px; font-size:12px; color:var(--ink-3)}
.thread .hd .loc{font-family:var(--mono); color:var(--ink-2); word-break:break-all}
.thread textarea{min-height:64px}
.thread .acts{display:flex; gap:6px; align-items:center; margin-top:6px; flex-wrap:wrap}
.thread .acts .del{margin-left:auto; border-color:transparent; background:none; color:var(--ink-3)}
.thread .acts .del:hover{color:var(--del)}
.thread.ai{border-left-color:var(--ai); background:var(--ai-soft)}
.finding{border:1px solid var(--line); border-left:3px solid var(--ai); padding:18px 22px; margin:0; background:var(--surface); min-width:0}
.aibox .top{display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:4px; padding:0}
.aibox .who{font:500 11px var(--mono); letter-spacing:.08em; color:var(--ai)}
.aibox .ttl{font-weight:500; font-size:14.5px; line-height:1.55; flex:1 1 260px}
.aibox .loc{font-family:var(--mono); font-size:12px; color:var(--ink-3); overflow-wrap:anywhere}
.aibox a.loc{color:var(--accent); text-decoration:none} .aibox a.loc:hover{text-decoration:underline}
.aibox details.why{margin:6px 0; font-size:13.5px}
.aibox details.why summary{cursor:pointer; color:var(--ink-2); font-size:12.5px}
.aibox details.why > div{padding:6px 0 0}
.aibox textarea{min-height:90px; font-size:13.5px}
.aibox .dec{display:flex; gap:6px; align-items:center; flex-wrap:wrap; margin-top:8px}
.aibox .dec .state{font:11px var(--mono); letter-spacing:.04em; color:var(--ink-3)}
.aibox .dec .acc[aria-pressed="true"]{background:var(--pass); border-color:transparent; color:#06130a}
.aibox .dec .rej[aria-pressed="true"]{background:var(--surface-3); border-color:var(--ink-3)}
.aibox .dec .reset{margin-left:auto; border-color:transparent; background:none; color:var(--ink-3)}
.aibox[data-decision="reject"] .ttl,.aibox[data-decision="reject"] textarea{opacity:.55}
.aibox[data-decision="reject"] .ttl{text-decoration:line-through}
.aibox[data-decision="accept"]{box-shadow:inset 3px 0 0 var(--pass)}
.conf{display:inline-flex; align-items:center; gap:2px; font:11px var(--mono); color:var(--ink-3); white-space:nowrap}
.conf i{display:inline-block; width:6px; height:10px; background:var(--line-strong)}
.conf i.on{background:var(--ai)}
.conf .t{margin-left:4px}
.aibox[data-conf="1"] .conf i.on,.aibox[data-conf="2"] .conf i.on{background:var(--warn)}
.aibox[data-conf="1"] .conf,.aibox[data-conf="2"] .conf{color:var(--warn)}
.aibox[data-conf="1"],.aibox[data-conf="2"]{border:1px solid var(--warn-line); border-left:4px solid var(--warn); background:var(--warn-soft)}
.aibox .lowconf{display:flex; gap:8px; align-items:baseline; margin:2px 0 8px; padding:6px 10px; border:1px dashed var(--warn-line); font-size:13px}
.aibox .lowconf b{color:var(--warn); white-space:nowrap; font-weight:500}
.aibox .cat{font:11px var(--mono); color:var(--ink-3); border:1px solid var(--line-strong); border-radius:3px; padding:0 8px; white-space:nowrap}
.ai-grid{display:grid; grid-template-columns:repeat(auto-fill,minmax(520px,1fr)); gap:16px; align-items:start}
.ai-filter{display:flex; gap:6px; flex-wrap:wrap; margin:0 0 16px}

/* 前回から */
.rr-sum{display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin:0 0 16px}
.rr-list{display:flex; flex-direction:column; gap:12px; margin:0 0 28px; padding:0; list-style:none}
.rr-item{border:1px solid var(--line); border-left:3px solid var(--mark); padding:10px 14px; background:var(--surface)}
.rr-item .hd{display:flex; gap:8px; align-items:center; flex-wrap:wrap; font-size:12.5px; color:var(--ink-3); margin-bottom:6px}
.rr-item .hd a{font-family:var(--mono); color:var(--accent); text-decoration:none; overflow-wrap:anywhere}
.rr-item pre{white-space:pre-wrap; overflow-wrap:anywhere; font-family:var(--sans); font-size:13.5px; margin:0; padding:8px 10px; background:var(--surface-2)}
.rr-item .reply{margin:8px 0 0 16px; padding-left:10px; border-left:2px solid var(--line-strong)}
.rr-item .reply .who{font-size:12px; color:var(--ink-2)}
.rr-st{white-space:nowrap; font:11px var(--mono); padding:1px 10px; border-radius:3px; border:1px solid var(--line-strong)}
.rr-st.changed{color:var(--add); border-color:var(--add)}
.rr-st.file{color:var(--warn); border-color:var(--warn-line)}
.rr-st.same{color:var(--del); border-color:var(--del)}
.rr-st.outdated{color:var(--ink-3)}
.rr-diff{margin:0 0 20px; border:1px solid var(--line); overflow:hidden}
.rr-diff h4{margin:0; padding:6px 12px; font:12.5px var(--mono); background:var(--surface-2); border-bottom:1px solid var(--line); overflow-wrap:anywhere}
.rr-diff pre{margin:0; padding:6px 0; font-size:12.5px; line-height:1.6; overflow-x:auto}
.rr-diff pre span{display:block; padding:0 12px; white-space:pre}
.rr-diff .a{background:var(--add-bg)} .rr-diff .d{background:var(--del-bg)} .rr-diff .h{background:var(--hunk-bg); color:var(--hunk-ink)}

/* 投稿 */
.submit-layout{display:grid; grid-template-columns:minmax(0,360px) minmax(0,1fr); gap:28px; align-items:start}
.submit-form fieldset{border:1px solid var(--line); padding:10px 14px; margin:0 0 14px}
.submit-form legend{font:11px var(--mono); letter-spacing:.08em; text-transform:uppercase; color:var(--ink-3); padding:0 4px}
.submit-form label.rad{display:flex; gap:8px; align-items:baseline; font-size:13.5px; padding:3px 0; cursor:pointer}
.submit-form label.rad input{accent-color:var(--accent)}
.submit-form label.rad small{color:var(--ink-3)}
.submit-form textarea{min-height:140px}
.preview{border:1px solid var(--line); background:var(--surface); padding:18px 22px}
.preview h3{margin:18px 0 8px} .preview h3:first-child{margin-top:0}
.preview ol{margin:0; padding-left:1.6em; display:flex; flex-direction:column; gap:10px}
.preview li .loc{font-family:var(--mono); font-size:12px; color:var(--ink-3); margin-left:4px}
.preview li .src{font-size:11.5px; color:var(--ink-3); margin-left:6px; border:0}
.preview pre{white-space:pre-wrap; overflow-wrap:anywhere; font-family:var(--sans); font-size:13.5px; margin:4px 0 0; padding:8px 10px; background:var(--surface-2)}
.preview .warn{border-left:3px solid var(--warn); background:var(--warn-soft); padding:8px 12px; font-size:13.5px}
.preview .warn a{color:var(--warn)}
.post-box{border-top:1px solid var(--line); padding-top:14px}
.post-box .btn{width:100%; padding:10px 14px}
.post-msg{font-size:13px; margin:8px 0 0; color:var(--ink-2)}
.post-msg.err{color:var(--del)}
.post-msg a{word-break:break-all; color:var(--pass)}
.stale-list{list-style:none; margin:8px 0 0; padding:0; font-size:13px}
.stale-list li{border:1px solid var(--line); padding:8px 10px; margin-top:6px}
.stale-list .loc{font-family:var(--mono); font-size:12px; color:var(--ink-3); margin-left:4px}
.stale-list .why{color:var(--del); font-size:12px; margin:2px 0 0}
.stale-list pre{white-space:pre-wrap; overflow-wrap:anywhere; font-family:var(--sans); font-size:13px; margin:4px 0; padding:6px 8px; background:var(--surface-2)}
.stale-list .btn{width:auto; padding:4px 10px}
@media (max-width:900px){ .submit-layout{grid-template-columns:1fr} .ai-grid{grid-template-columns:1fr} }

.btn{font:12px var(--mono); letter-spacing:.04em; line-height:20px; padding:4px 12px; border-radius:4px; cursor:pointer; border:1px solid var(--line-strong); background:#0d0d0d; color:var(--ink); text-decoration:none}
.btn:hover{background:#161616}
.btn.primary{background:var(--accent); border-color:var(--accent); color:#120700; font-weight:600}
.btn.primary:hover{filter:brightness(1.08); background:var(--accent)}
.btn:disabled{opacity:.5; cursor:not-allowed}
textarea{width:100%; min-height:96px; resize:vertical; padding:10px 12px; border-radius:4px; border:1px solid var(--line-strong); background:#0d0d0d; color:var(--ink); font-family:var(--sans); font-size:14px; line-height:1.75}
textarea:focus{outline:1px solid var(--accent); outline-offset:-1px; border-color:var(--accent)}
textarea::placeholder{color:var(--ink-3)}
textarea:disabled{background:var(--surface-2)}
label.chk{display:inline-flex; align-items:center; gap:7px; font-size:13px; color:var(--ink-2); cursor:pointer; user-select:none}
label.chk input{width:15px; height:15px; accent-color:var(--accent); cursor:pointer}
.saved{font:11px var(--mono); color:var(--ink-3); min-height:1em}
.saved.err{color:var(--del)}

.pane{position:sticky; top:var(--top-h); align-self:start; height:calc(100vh - var(--top-h)); overflow-y:auto; display:flex; flex-direction:column; gap:16px; padding:20px 18px; border-left:1px solid var(--line); background:#080808}
.pane .cap{font:11px var(--mono); letter-spacing:.08em; text-transform:uppercase; color:var(--ink-3); margin:0 0 4px}
.qs{margin:0; padding-left:1.4em; font-size:13.5px; line-height:1.65; display:flex; flex-direction:column; gap:6px}
.qs li::marker{font-family:var(--mono); font-size:12px; color:var(--accent)}
.qblock{padding:14px 16px; background:var(--surface-2)}
.fmain > .qblock{margin:0 0 20px}
.idle{font-size:13px; color:var(--ink-3)}
.panel{display:flex; flex-direction:column; gap:8px}
.panel .ttl{font-size:14px; font-weight:500; line-height:1.45}
.panel .ttl .n{font-family:var(--mono); font-size:12px; color:var(--accent); margin-right:6px}
.panel textarea{min-height:200px}
.panel .rowfoot{display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap}
.panel .saved{order:3; flex-basis:100%}
.file > .panel{padding:14px 16px; border-top:1px solid var(--line); background:#0e0e0e}
.file > .panel .ttl{display:none}
.file > .panel textarea{min-height:90px}
footer.end{margin-top:40px; padding-top:20px; border-top:1px solid var(--line-strong); font-size:14px; color:var(--ink-2)}
footer.end h2{font:500 13px var(--mono); letter-spacing:.06em; text-transform:uppercase; margin:0 0 6px; color:var(--ink)}
.bar{position:sticky; top:0; z-index:50; margin:0; padding:10px 32px; background:var(--del-bg); color:var(--del); border-bottom:1px solid var(--del); font-size:13.5px}
.msg{padding:60px 32px; color:var(--ink-3); font:13px var(--mono)}
.msg.err{color:var(--del)}
@media (prefers-reduced-motion:reduce){ *{transition:none!important; animation:none!important} }
`

  const SHELL = `
<p class="bar" id="bar" hidden></p>
<header class="top">
  <h1>Review</h1>
  <span class="crumb" id="crumb"></span>
  <div class="head-right">
    <a class="btn" id="prLink" target="_blank" rel="noopener">GitHub ↗</a>
    <a class="back" href="#" id="back" title="ボードに戻る（ブラウザの戻るでも戻れる）">← Board</a>
  </div>
</header>
<section class="strip" aria-label="PR の概要">
  <div><div class="k eyebrow" id="eyebrow"></div><h2 id="h1"></h2></div>
  <div><div class="k">author</div><div class="v" id="author"></div></div>
  <div><div class="k">base</div><div class="v" id="base"></div></div>
  <div><div class="k">diff</div><div class="v"><span class="plus" id="adds"></span> <span class="minus" id="dels"></span></div></div>
  <div><div class="k">files</div><div class="v" id="fileCount"></div></div>
</section>
<nav class="tabs" role="tablist" aria-label="レビューの段階">
  <button type="button" role="tab" data-tab="req" aria-selected="false"><span class="n"></span>要件</button>
  <button type="button" role="tab" data-tab="overview" aria-selected="false"><span class="n"></span>全体像</button>
  <button type="button" role="tab" data-tab="rereview" aria-selected="false" hidden><span class="n"></span>前回から<span class="cnt" id="cntRr"></span></button>
  <button type="button" role="tab" data-tab="ai" aria-selected="false"><span class="n"></span>AI の指摘<span class="cnt" id="cntAi"></span></button>
  <button type="button" role="tab" data-tab="files" aria-selected="false"><span class="n"></span>ファイル<span class="cnt" id="cntFiles"></span></button>
  <button type="button" role="tab" data-tab="submit" aria-selected="false"><span class="n"></span>投稿<span class="cnt" id="cntSubmit"></span></button>
</nav>

<section class="view" data-tab="req" role="tabpanel" hidden>
  <div class="view-head"><h2>合意している要件</h2></div>
  <div class="callout" id="asks" hidden><div class="t">作者がレビューを求めている点</div><p id="asksBody"></p></div>
  <div id="reqBody"></div>
</section>

<section class="view" data-tab="overview" role="tabpanel" hidden>
  <div class="view-head">
    <h2>変更の全体像</h2>
    <p class="note">なぜこの変更が要るのかを先に、何をどう変えたかを後に並べています。step のリンクを押すと、ファイルのタブのその step に移ります。</p>
  </div>
  <div class="ov" id="ovBody"></div>
</section>

<section class="view" data-tab="rereview" role="tabpanel" hidden>
  <div class="view-head">
    <h2>前回のレビューからの変更</h2>
    <p class="note">前回レビューした時点（<code id="rrPrev"></code>）から今（<code id="rrHead"></code>）までに変わった分と、前回付けた行コメントがどうなったかです。新しく指摘する行はファイルのタブでクリックしてください。</p>
  </div>
  <p class="callout" id="rrError" hidden></p>
  <h3>前回のコメントの行方</h3>
  <div class="rr-sum" id="rrSum"></div>
  <ol class="rr-list" id="rrList"></ol>
  <h3>前回からの差分</h3>
  <div id="rrDiff"></div>
</section>

<section class="view" data-tab="ai" role="tabpanel" hidden>
  <div class="view-head">
    <h2>AI の指摘</h2>
    <p class="note">確信度の低い（人の目で確かめてほしい）ものから順に並べています。ファイルのタブでは同じ指摘が差分の行の下に出ます（どちらで決めても同じ内容になります）。<b>採用</b>したものだけを投稿します。本文は直してから採用して構いません。</p>
  </div>
  <div class="ai-filter seg" role="group" aria-label="表示する指摘">
    <button type="button" data-filter="all" aria-pressed="true">すべて</button>
    <button type="button" data-filter="low" aria-pressed="false">要確認（確信度 1〜2）</button>
    <button type="button" data-filter="todo" aria-pressed="false">未判断</button>
    <button type="button" data-filter="accept" aria-pressed="false">採用</button>
    <button type="button" data-filter="reject" aria-pressed="false">不採用</button>
  </div>
  <div class="ai-grid" id="aiList"></div>
  <p class="note" id="aiEmpty" hidden>AI の指摘はありません。</p>
</section>

<section class="view" data-tab="submit" role="tabpanel" hidden>
  <div class="view-head">
    <h2>投稿</h2>
    <p class="note">右が PR に投稿される内容です。決めたら「PR に投稿する」を押すと、この内容をそのまま PR に投稿します。</p>
  </div>
  <div class="submit-layout">
    <div class="submit-form">
      <fieldset id="eventSet">
        <legend>レビューの種類</legend>
        <label class="rad"><input type="radio" name="event" value="COMMENT" checked><span>Comment<br><small>判断を保留してコメントだけ</small></span></label>
        <label class="rad"><input type="radio" name="event" value="APPROVE"><span>Approve<br><small>承認する</small></span></label>
        <label class="rad"><input type="radio" name="event" value="REQUEST_CHANGES"><span>Request changes<br><small>修正を求める</small></span></label>
        <p class="note" id="selfPrNote" hidden>自分の PR なので Comment だけ選べます（GitHub が自分の PR の Approve / Request changes を受け付けません）。</p>
      </fieldset>
      <fieldset id="intentSet" hidden>
        <legend>このあと（factory）</legend>
        <label class="rad"><input type="radio" name="intent" value="fix"><span>直してもらう<br><small>投稿したコメントを、この PR のタスクの作り直しに回す</small></span></label>
        <label class="rad"><input type="radio" name="intent" value="fix_next"><span>next も直してもらう<br><small>next（次回以降）のコメントも、この PR で直す</small></span></label>
        <label class="rad"><input type="radio" name="intent" value="ok"><span>OK<br><small>この PR は OK。コメントは参考で、次の工程へ進めてよい</small></span></label>
        <p class="note">Comment は「直してほしい」か「OK」かが factory に伝わらないので、どちらかを選んでから投稿します。Approve は OK、Request changes は直してもらう、として扱います。</p>
      </fieldset>
      <fieldset>
        <legend>全体コメント</legend>
        <textarea id="summaryBody" placeholder="PR 全体へのコメント（任意・短く）。行に付かない AI の指摘を採用した場合は、この下に続けて投稿します"></textarea>
        <p class="saved" id="submitSaved"></p>
      </fieldset>
      <div class="post-box">
        <button type="button" class="btn primary" id="postBtn">PR に投稿する</button>
        <p class="post-msg" id="postMsg"></p>
        <ul class="stale-list" id="staleList" hidden></ul>
      </div>
    </div>
    <div class="preview" id="preview"></div>
  </div>
</section>

<section class="view files" data-tab="files" role="tabpanel" hidden>
<nav class="rail" aria-label="読む順番">
  <div class="prog"><span id="progText"></span><div class="track"><div class="fill" id="progFill"></div></div></div>
  <ol id="railList"></ol>
  <p class="keys"><kbd>j</kbd> <kbd>k</kbd> 次 / 前のファイル<br><kbd>[</kbd> <kbd>]</kbd> 左右の列を畳む</p>
  <div class="seg" role="group" aria-label="差分のレイアウト">
    <button type="button" id="layoutSplit" aria-pressed="true">Split</button>
    <button type="button" id="layoutUnified" aria-pressed="false">Unified</button>
  </div>
  <label class="chk"><input type="checkbox" id="wrapToggle" checked>差分を折り返す</label>
  <p class="storenote" id="storenote"></p>
</nav>
<main class="fmain">
  <div class="ftools">
    <button type="button" class="btn" id="toggleRail">読む順番を畳む</button>
    <p class="note">紫の欄が AI の指摘です（採用 / 不採用を選ぶ）。差分の行をクリックすると、その行に自分のコメントを書けます。Markdown は整形して表示しています（差分に含まれない箇所は GitHub がコメントを受け付けないので押せません）。</p>
    <button type="button" class="btn" id="togglePane">メモ欄を畳む</button>
  </div>
  <div id="files"></div>
  <footer class="end">
    <h2>読み終えたら</h2>
    <p>「投稿」のタブで投稿される内容を確かめ、「PR に投稿する」を押してください。右の列のメモは自分用で、投稿しません。</p>
    <button type="button" class="btn primary" data-goto="submit">投稿の内容を確かめる</button>
  </footer>
</main>
<aside class="pane" aria-label="いま読んでいるファイルのメモ">
  <div class="qblock" id="qblock">
    <p class="cap">AI の指摘のほかに、自分で当てる問い</p>
    <ol class="qs" id="qs"></ol>
  </div>
  <p class="idle" id="idle">ファイルを読み始めると、ここにそのファイルの自分用メモ欄が出ます（投稿しません）。PR に書く指摘は差分の行をクリックしてください。</p>
  <div id="panels"></div>
</aside>
</section>
`

  const QUESTIONS = [
    'この変更で壊れる可能性がある既存の呼び出し元はどこか',
    'この処理が失敗したとき何が起きるか',
    '半年後にこれを変更する人が誤解しそうな箇所はどこか',
    '合意した要件に対して、過不足はないか',
  ]
  const EVENT_LABEL = { COMMENT: 'Comment', APPROVE: 'Approve', REQUEST_CHANGES: 'Request changes' }
  const INTENT_LABEL = { fix: '直してもらう', fix_next: 'next も直してもらう', ok: 'OK' }
  const CONF_LABEL = { 1: '（確信なし）', 2: '（要確認）', 3: '', 4: '', 5: '（裏付けあり）' }

  const host = document.getElementById('review')
  const root = host.attachShadow({ mode: 'open' })
  let current = null // {job, task, keydown(ev), destroy()}
  let libsPromise = null
  let mermaidPromise = null
  let mermaidSeq = 0
  // 図を測って描く document の側の箱（ダッシュボードの CSS の当たりは dashboard.html の #rv-mermaid-host で戻す）
  function mermaidHost() {
    let h = document.getElementById('rv-mermaid-host')
    if (!h) { h = document.createElement('div'); h.id = 'rv-mermaid-host'; h.setAttribute('aria-hidden', 'true'); document.body.appendChild(h) }
    return h
  }

  function remember(key, value) { try { localStorage.setItem(key, value) } catch (e) { /* 覚えられなくても既定の表示 */ } }
  function recall(key) { try { return localStorage.getItem(key) } catch (e) { return null } }
  function el(tag, cls, text) {
    const e = document.createElement(tag)
    if (cls) e.className = cls
    if (text !== undefined) e.textContent = text
    return e
  }

  // marked・DOMPurify は .md の整形表示だけに使う。届かなければ差分のまま読める。
  // ESM で読む（UMD の marked は window.marked を上書きし、dashboard.html の検索の強調 marked() を壊す）
  function loadMarkdownLibs() {
    if (!libsPromise) {
      libsPromise = Promise.all([import(LIBS.marked), import(LIBS.purify)])
        .then(([m, p]) => ({ marked: m.marked, DOMPurify: p.default }))
        .catch((e) => { console.warn('Markdown の整形表示を読み込めませんでした', e); return {} })
    }
    return libsPromise
  }
  function loadMermaid() {
    if (!mermaidPromise) {
      mermaidPromise = import(LIBS.mermaid).then((m) => {
        m.default.initialize({ startOnLoad: false, theme: 'dark' })
        return m.default
      }).catch((e) => { console.warn('mermaid を読み込めませんでした', e); return null })
    }
    return mermaidPromise
  }
  const CLASS_DEFS = 'classDef added fill:#0f1c11,stroke:#7fcf85,color:#ececec\nclassDef changed fill:#1d160a,stroke:#ffb020,color:#ececec\nclassDef removed fill:#1f1012,stroke:#ff6b6b,color:#8f8f8f,stroke-dasharray:4 3'

  // ---- 画面の出し入れ（#review/<job>/<task>）----------------------------
  function parseHash() {
    const m = /^#review\/(.+)$/.exec(location.hash)
    if (!m) return null
    const parts = m[1].split('/')
    if (parts.length < 2) return null
    const task = decodeURIComponent(parts.pop())
    return { job: decodeURIComponent(parts.join('/')), task }
  }

  function show(on) {
    document.body.classList.toggle('view-review', on)
    host.hidden = !on
    const nav = document.getElementById('v-reviews') // サイドバーの「レビュー」（一覧）を点けたままにする
    if (on) {
      document.querySelectorAll('.views button').forEach((b) => b.classList.toggle('on', b === nav))
      document.body.classList.remove('view-board')
      if (typeof closeDrawer === 'function') closeDrawer()
    }
    if (!on && typeof setView === 'function' && typeof view !== 'undefined') {
      setView(view) // ボード・介入・コストのどれを見ていたかに戻す
    }
  }

  function unmount() {
    if (current) current.destroy()
    current = null
    root.textContent = ''
    show(false)
  }

  function localView(p) {
    root.innerHTML = `<style>
      :host{display:block;color:#172b3e;background:#f5f7fa;font:14px/1.6 system-ui;min-height:100vh}
      main{max-width:1320px;margin:auto;padding:22px}h1{font-size:21px;margin:12px 0 0}
      a{color:#14665e}aside,details{background:white;border:1px solid #d7e0e6;border-radius:9px;margin:10px 0}
      aside{padding:16px;position:sticky;top:14px}section{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:18px;align-items:start}
      summary{cursor:pointer;font-weight:600;padding:12px}pre{overflow:auto;margin:0;padding-bottom:12px;font:13px/1.65 monospace}
      pre span{display:block;min-width:max-content;padding:0 10px}.plus{background:#e0f6e9;color:#154b33}.minus{background:#ffe5e4;color:#802d2a}.hunk{background:#ecf2ff}
      textarea{box-sizing:border-box;width:100%;min-height:100px;padding:10px;font:inherit;border:1px solid #aab8c2;border-radius:5px}
      button{width:100%;margin-top:9px;padding:10px;background:white;color:#16453f;border:1px solid #23655d;border-radius:6px;cursor:pointer;font:inherit}
      #ok{background:#166253;color:white}button:disabled{opacity:.5;cursor:default}small{color:#526478}p{margin:8px 0}
      @media(max-width:820px){section{display:flex;flex-direction:column-reverse;gap:0}aside{position:static;align-self:stretch}article{width:100%}}
    </style><main><a href="#">← ダッシュボード</a><h1></h1><p id="stats"></p>
      <section><article></article><aside><strong>レビューを記録</strong><p>練習ジョブです。結果はこのPCにだけ保存されます。</p>
      <label>コメント<textarea placeholder="修正依頼の場合は内容を入力"></textarea></label>
      <button id="ok">承認する</button><button id="fix">修正を依頼する</button>
      <p role="status"></p><small>承認後も完了操作は別です。修正を依頼すると確認用アプリが停止し、ジョブは作り直し待ちになります。</small></aside></section></main>`
    const el = s => root.querySelector(s)
    el('h1').textContent = p.job + ' · ' + p.task
    const files = p.diff.split(/(?=^diff --git )/m).filter(Boolean)
    let added = 0, removed = 0
    for (const file of files) {
      const details = document.createElement('details')
      const title = document.createElement('summary')
      const pre = document.createElement('pre')
      details.open = true
      title.textContent = file.split('\n')[0].replace(/^diff --git a\/.*? b\//,'')
      let hunk = false
      for (const line of file.split('\n').slice(1)) {
        const row = document.createElement('span')
        if (line.startsWith('@@')) {hunk = true; row.className = 'hunk'}
        else if (hunk && line.startsWith('+')) {row.className = 'plus'; added++}
        else if (hunk && line.startsWith('-')) {row.className = 'minus'; removed++}
        row.textContent = line
        pre.append(row)
      }
      details.append(title, pre)
      el('article').append(details)
    }
    el('#stats').textContent = p.branch+' · '+p.base.slice(0,7)+' → '+p.head.slice(0,7)+' · '+files.length+' ファイル · +'+added+' / −'+removed
    const message = el('[role=status]')
    function lock(value) {root.querySelectorAll('button,textarea').forEach(n=>n.disabled=value)}
    if (p.approved) {lock(true);message.textContent='承認済みです。'}
    async function submit(event) {
      const body = el('textarea').value.trim()
      const fix = event === 'REQUEST_CHANGES'
      if (fix && !body) {message.textContent='修正内容を入力してください。';el('textarea').focus();return}
      lock(true)
      try {
        const res = await fetch('/api/review/post',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({job:p.job,task:p.task,head:p.head,base:p.base,round:p.round,event,body})})
        const data = await res.json()
        if (!res.ok || !data.ok) throw new Error(data.error || '記録できませんでした')
        message.textContent = fix ? '修正依頼を記録しました。作り直し待ちです。' : '承認を記録しました。'
      } catch (err) {lock(false);message.textContent=err.message}
    }
    el('#ok').onclick=()=>submit('APPROVE')
    el('#fix').onclick=()=>submit('REQUEST_CHANGES')
  }

  async function route() {
    const r = parseHash()
    if (!r) { if (current) unmount(); return }
    if (current && current.job === r.job && current.task === r.task) return
    if (current) current.destroy()
    current = { job: r.job, task: r.task, keydown: null, destroy() {} }
    show(true)
    window.scrollTo(0, 0)
    root.innerHTML = `<style>${CSS}</style><div class="msg">${'読み込んでいます…'}</div>`
    const mine = current
    let payload
    try {
      const res = await fetch(`/api/review?job=${encodeURIComponent(r.job)}&task=${encodeURIComponent(r.task)}`, { cache: 'no-store' })
      payload = await res.json().catch(() => ({ error: res.statusText }))
      if (!res.ok) throw new Error(payload.error || `HTTP ${res.status}`)
    } catch (e) {
      if (current !== mine) return
      root.innerHTML = `<style>${CSS}</style><header class="top"><h1>Review</h1><div class="head-right"><a class="back" href="#">← Board</a></div></header><div class="msg err"></div>`
      root.querySelector('.msg').textContent = `レビュー画面を開けません: ${e.message}`
      return
    }
    if (current !== mine) return
    if (payload.practice) return localView(payload)
    const libs = await loadMarkdownLibs()
    if (current !== mine) return
    mount(mine, payload, libs)
  }

  window.addEventListener('hashchange', route)
  // キーボードの操作（j / k / [ / ] / 数字でタブ）。Shadow DOM の中の入力欄では打鍵を奪わない
  document.addEventListener('keydown', (ev) => {
    if (!current || !current.keydown) return
    const t = ev.composedPath()[0]
    if (ev.metaKey || ev.ctrlKey || ev.altKey) return
    if (t && (t.tagName === 'TEXTAREA' || t.tagName === 'INPUT' || t.tagName === 'SELECT' || t.isContentEditable)) return
    current.keydown(ev)
  })
  window.addEventListener('beforeunload', (ev) => {
    if (current && current.pending && current.pending()) { ev.preventDefault(); ev.returnValue = '' }
  })

  // ---- 画面を組み立てる（template.html と同じ操作）----------------------
  function mount(ctx, payload, libs) {
    const D = payload.data
    const JOB = payload.job
    const TASK = payload.task
    const STEPS = JSON.parse(JSON.stringify(D.steps))
    const FINDINGS = JSON.parse(JSON.stringify(D.findings))
    const PAGE = D.page
    const BADGES = PAGE.badges
    const marked = libs.marked
    const DOMPurify = libs.DOMPurify

    root.innerHTML = `<style>${CSS}</style><div class="rv" id="rv">${SHELL}</div>`
    const $ = (id) => root.getElementById(id)
    const wrap = $('rv')
    const timers = []
    const later = (fn, ms) => { const t = setTimeout(fn, ms); timers.push(t); return t }
    ctx.destroy = () => { /* 保存の再送は画面を閉じても続ける（書いたものを落とさない） */ observers.forEach((o) => o.disconnect()) }
    const observers = []

    $('crumb').innerHTML = ''
    $('crumb').append(el('b', null, JOB), ' / ', TASK)
    $('h1').textContent = D.h1
    $('eyebrow').textContent = D.eyebrow
    $('author').textContent = D.author
    $('base').textContent = D.base
    $('adds').textContent = `+${D.additions}`
    $('dels').textContent = `−${D.deletions}`
    $('fileCount').textContent = String(D.file_count)
    $('prLink').href = D.pr_url
    if (D.author_asks_html) { $('asksBody').innerHTML = D.author_asks_html; $('asks').hidden = false }
    $('reqBody').innerHTML = D.requirements_html // ビルドが組み立てた HTML（content.json 由来。単体のページと同じ）
    $('ovBody').innerHTML = D.overview_html
    $('back').addEventListener('click', (ev) => { ev.preventDefault(); history.length > 1 && cameFromBoard ? history.back() : (location.hash = '') })
    QUESTIONS.forEach((text) => $('qs').appendChild(el('li', null, text)))

    const filesEl = $('files'), railEl = $('railList'), barEl = $('bar'), panelsEl = $('panels'), idleEl = $('idle'), qblockEl = $('qblock')
    const paneEl = qblockEl.parentNode
    const topEl = root.querySelector('.tabs')
    const syncTopHeight = () => wrap.style.setProperty('--top-h', `${topEl.offsetHeight}px`)
    const ro = new ResizeObserver(syncTopHeight)
    ro.observe(topEl)
    observers.push(ro)
    syncTopHeight()

    // 行の位置（ファイル・行番号・どちら側）を diff から復元する。GitHub のレビューコメントにそのまま渡せる形
    function renderDiff(pre, text, step) {
      const lines = text.replace(/^\n+/, '').replace(/\s+$/, '').split('\n')
      const frag = document.createDocumentFragment()
      let file = null, newLine = 0, oldLine = 0, inHunk = false
      let nextRow = 1, delRows = 0, addRows = 0
      for (let i = 0; i < lines.length; i++) {
        const line = lines[i]
        const span = document.createElement('span')
        let cls = 'ln', pos = null, m, oldNo = '', newNo = '', shown = line, sign = null
        const c = line.charAt(0)
        if ((m = /^diff --git a\/.+? b\/(.+)$/.exec(line)) !== null) {
          file = m[1]; inHunk = false; shown = file
          cls += step.names.indexOf(' + ') >= 0 ? ' f' : ' x'
        } else if ((m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line)) !== null) {
          oldLine = parseInt(m[1], 10); newLine = parseInt(m[2], 10); inHunk = true; cls += ' h'
        } else if (!inHunk && /^(index |--- |\+\+\+ |old mode|new mode|similarity )/.test(line)) {
          cls += ' x'
        } else if (!inHunk && /^(new file|deleted file|rename |copy |Binary |GIT binary)/.test(line)) {
          cls += ' m'
        } else if (!inHunk || line === '') {
          inHunk = false; cls += ' x'
        } else if (c === '+') {
          cls += ' a'; newNo = newLine; pos = { file, line: newLine, side: 'R' }; newLine++; sign = '+'
        } else if (c === '-') {
          cls += ' d'; oldNo = oldLine; pos = { file, line: oldLine, side: 'L' }; oldLine++; sign = '−'
        } else if (c === '\\') {
          cls += ' m'
        } else {
          cls += ' c'; oldNo = oldLine; newNo = newLine; pos = { file, line: newLine, side: 'R' }; newLine++; oldLine++; sign = ' '
        }
        if (pos && pos.file) {
          cls += ' sel'
          span.dataset.idx = String(i)
          span.title = `${pos.file}:${pos.line} — クリックしてコメント`
          step._pos[i] = { file: pos.file, line: pos.line, side: pos.side, code: line }
          step._spans[i] = span
        }
        span.className = cls
        span.dataset.g = `${String(oldNo).padStart(5)} ${String(newNo).padStart(5)}`
        if (file) span.dataset.file = file
        span.dataset.o = String(oldNo).padStart(5); span.dataset.n = String(newNo).padStart(5)
        const sg = el('span', 'sg', sign === null ? '' : sign)
        const code = el('span', 'code', sign === null ? (shown === '' ? ' ' : shown) : (line.slice(1) || ' '))
        span.appendChild(sg); span.appendChild(code)
        if (sign === ' ') {
          const gn2 = el('span', 'mir gn2'); gn2.dataset.n = span.dataset.n
          const sg2 = sg.cloneNode(true); sg2.classList.add('mir')
          const code2 = code.cloneNode(true); code2.classList.add('mir')
          span.appendChild(gn2); span.appendChild(sg2); span.appendChild(code2)
        }
        if (cls.split(' ').indexOf('x') < 0) {
          let row
          if (sign === '−') { row = nextRow + 2 * delRows; delRows++ } else if (sign === '+') { row = nextRow + 2 * addRows; addRows++ } else { nextRow += 2 * Math.max(delRows, addRows); delRows = addRows = 0; row = nextRow; nextRow += 2 }
          span.style.gridRow = String(row)
        }
        frag.appendChild(span)
      }
      pre.appendChild(frag)
    }

    function markHas(step, idx, on) {
      if (step._spans[idx]) step._spans[idx].classList.toggle('has', on);
      (step._blocks[idx] || []).forEach((b) => b.classList.toggle('has', on))
    }

    // step に含まれる .md は、ビルドが取った head の全文を整形して表示する（.md 以外は差分のまま）
    function renderMarkdownView(card, pre, step) {
      step._blocks = {}
      if (!step.md || !step.md.length || !marked || !DOMPurify) return
      const viewEl = el('div', 'md-view')
      const lineToIdxByFile = {}
      const nl = (s) => (s.match(/\n/g) || []).length
      const html = (s) => DOMPurify.sanitize(s)
      step.md.forEach((doc) => {
        const text = D.texts[doc.id]
        if (typeof text !== 'string') return
        const srcLines = text.replace(/^\n/, '').replace(/\n$/, '').split('\n')
        const lineToIdx = {}, added = {}
        Object.keys(step._pos).forEach((i) => {
          const p = step._pos[i]
          if (p.side !== 'R' || p.file !== doc.file) return
          lineToIdx[p.line] = parseInt(i, 10)
          if (p.code.charAt(0) === '+') added[p.line] = true
        })
        lineToIdxByFile[doc.file] = lineToIdx
        function tag(e, from, to) {
          let target, hasAdd = false
          for (let ln = from; ln < Math.max(to, from + 1); ln++) {
            if (target === undefined && lineToIdx[ln] !== undefined) target = ln
            if (added[ln]) hasAdd = true
          }
          if (hasAdd && !doc.isNew) e.classList.add('added')
          if (target === undefined) return
          e.dataset.line = String(target)
          e.dataset.file = doc.file
          const idx = lineToIdx[target];
          (step._blocks[idx] = step._blocks[idx] || []).push(e)
        }
        function renderChunk(container, lines, firstLine) {
          const tokens = marked.lexer(lines.join('\n'))
          let line = firstLine
          tokens.forEach((tk) => {
            const at = line
            line += nl(tk.raw)
            if (tk.type === 'space') return
            const end = at + Math.max(1, nl(tk.raw.replace(/\n+$/, '')) + 1)
            const w = document.createElement('div')
            if (tk.type === 'code' && tk.lang === 'mermaid') {
              const mp = el('pre', 'mermaid', tk.text); w.appendChild(mp); tag(w, at, end)
            } else if (tk.type === 'code') {
              const cp = el('pre', 'code'); cp.appendChild(el('code', null, tk.text)); w.appendChild(cp); tag(w, at, end)
            } else if (tk.type === 'table') {
              w.innerHTML = html(marked.parser([tk]))
              Array.prototype.forEach.call(w.querySelectorAll('tr'), (tr, r) => { const ln = r === 0 ? at : at + 1 + r; tag(tr, ln, ln + 1) })
            } else if (tk.type === 'list') {
              w.innerHTML = html(marked.parser([tk]))
              const lis = w.querySelectorAll(':scope > ul > li, :scope > ol > li')
              let off = at
              tk.items.forEach((it, k) => { const len = nl(it.raw.replace(/\n+$/, '')) + 1; if (lis[k]) tag(lis[k], off, off + len); off += nl(it.raw) })
            } else {
              w.innerHTML = html(marked.parser([tk]))
              tag(w.firstElementChild || w, at, end)
            }
            while (w.firstChild) container.appendChild(w.firstChild)
          })
        }
        const section = el('div', 'md-doc')
        if (step.md.length > 1 || step.names.indexOf(' + ') >= 0) section.appendChild(el('p', 'md-file', doc.file))
        // MkDocs の admonition（!!! type "title" + 4 スペース字下げ）は marked が知らないので先に切り出す
        let chunk = [], chunkStart = 1, i = 0
        const flush = () => { if (chunk.length) renderChunk(section, chunk, chunkStart); chunk = [] }
        while (i < srcLines.length) {
          const am = /^(?:!!!|\?\?\?\+?) (\w+)(?: "(.*)")?\s*$/.exec(srcLines[i])
          if (!am) { if (!chunk.length) chunkStart = i + 1; chunk.push(srcLines[i]); i++; continue }
          flush()
          const box = el('div', `adm ${am[1]}`)
          const t = el('p', 'adm-t', am[2] || am[1])
          box.appendChild(t); tag(t, i + 1, i + 2)
          const head = i + 1, inner = []
          i++
          while (i < srcLines.length && (srcLines[i] === '' || /^ {4}/.test(srcLines[i]))) { inner.push(srcLines[i].slice(4)); i++ }
          while (inner.length && inner[inner.length - 1] === '') inner.pop()
          renderChunk(box, inner, head + 1)
          section.appendChild(box)
        }
        flush()
        viewEl.appendChild(section)
      })
      viewEl.addEventListener('click', (ev) => {
        const t = ev.target.closest ? ev.target.closest('[data-line]') : null
        if (!t || !viewEl.contains(t) || ev.target.closest('a')) return
        const sel = window.getSelection()
        if (sel && String(sel).length > 0) return
        const idx = (lineToIdxByFile[t.dataset.file] || {})[parseInt(t.dataset.line, 10)]
        if (idx !== undefined) openThread(step, idx, true, t)
      })
      const bar = el('div', 'viewtoggle')
      const bR = el('button', null, '整形表示'); bR.type = 'button'
      const bD = el('button', null, '差分'); bD.type = 'button'
      bar.appendChild(bR); bar.appendChild(bD)
      const mdFiles = {}
      step.md.forEach((doc) => { mdFiles[doc.file] = true })
      const others = Array.prototype.some.call(pre.querySelectorAll('.ln[data-file]'), (s) => !mdFiles[s.dataset.file])
      function showRendered(rendered) {
        viewEl.hidden = !rendered
        Array.prototype.forEach.call(pre.querySelectorAll('.ln[data-file], .tgroup[data-file]'), (e) => { if (mdFiles[e.dataset.file]) e.hidden = rendered })
        pre.hidden = rendered && !others
        bR.setAttribute('aria-pressed', String(rendered)); bD.setAttribute('aria-pressed', String(!rendered))
        drawMermaid()
      }
      bR.addEventListener('click', () => showRendered(true))
      bD.addEventListener('click', () => showRendered(false))
      card.insertBefore(bar, pre)
      card.insertBefore(viewEl, pre)
      showRendered(!step.mdDiffFirst)
    }

    let locked = false
    STEPS.forEach((step, idx) => {
      const n = String(idx + 1).padStart(2, '0')
      const card = el('section', 'file')
      card.id = step.id
      const head = document.createElement('header')
      const paths = el('div', 'paths')
      paths.appendChild(el('div', 'lb', step.label))
      const p = el('div', 'p')
      p.appendChild(el('span', 'dim', step.dir)); p.appendChild(document.createTextNode(step.names))
      paths.appendChild(p)
      const cmt = el('span', 'cmtcount'); cmt.hidden = true
      const stat = el('div', 'stat')
      stat.appendChild(el('span', 'plus', `+${step.add}`)); stat.appendChild(document.createTextNode(' ')); stat.appendChild(el('span', 'minus', `−${step.del}`))
      head.appendChild(el('span', 'num', n)); head.appendChild(paths); head.appendChild(cmt); head.appendChild(stat)
      card.appendChild(head)
      if (step.summary) { const sum = el('div', 'summary'); sum.innerHTML = step.summary; card.appendChild(sum) }
      const pre = el('pre', 'diff'); pre.setAttribute('tabindex', '0')
      step._pos = {}; step._spans = {}
      renderDiff(pre, typeof D.texts[step.diff] === 'string' ? D.texts[step.diff] : '(差分を読み込めませんでした)', step)
      pre.addEventListener('click', (ev) => {
        const span = ev.target.closest ? ev.target.closest('.ln.sel') : null
        if (!span || !pre.contains(span)) return
        const sel = window.getSelection()
        if (sel && String(sel).length > 0) return
        openThread(step, parseInt(span.dataset.idx, 10), true)
      })
      card.appendChild(pre)
      step._cmt = cmt
      renderMarkdownView(card, pre, step)
      filesEl.appendChild(card)

      const panel = el('div', 'panel')
      const ttl = el('p', 'cap ttl')
      ttl.appendChild(el('span', 'n', n)); ttl.appendChild(document.createTextNode(step.label))
      panel.appendChild(ttl)
      const ta = el('textarea')
      ta.placeholder = '自分用のメモ（投稿しません。PR に書く指摘は差分の行をクリック）'
      ta.setAttribute('aria-label', `${n} ${step.label} のメモ`)
      panel.appendChild(ta)
      const foot = el('div', 'rowfoot')
      const lbl = el('label', 'chk')
      const cb = document.createElement('input'); cb.type = 'checkbox'
      lbl.appendChild(cb); lbl.appendChild(document.createTextNode('読み終えた'))
      const saved = el('span', 'saved')
      foot.appendChild(lbl)
      if (idx < STEPS.length - 1) {
        const next = el('button', 'btn primary', '読み終えて次へ'); next.type = 'button'
        next.addEventListener('click', () => { if (!locked && !cb.checked) { cb.checked = true; updateProgress(); saveNote(step) } goTo(idx + 1) })
        foot.appendChild(next)
      }
      foot.appendChild(saved)
      panel.appendChild(foot)

      const li2 = document.createElement('li')
      const a = el('a'); a.href = `#review/${encodeURIComponent(JOB)}/${encodeURIComponent(TASK)}`
      a.addEventListener('click', (ev) => { ev.preventDefault(); goTo(idx) })
      const ac = el('span', 'cnt'); ac.hidden = true
      a.appendChild(el('span', 'n', n)); a.appendChild(el('span', 'lbl', step.label)); a.appendChild(ac)
      li2.appendChild(a); railEl.appendChild(li2)
      Object.assign(step, { _card: card, _panel: panel, _ta: ta, _cb: cb, _saved: saved, _link: a, _cnt: ac })
    })

    // --- いま読んでいるファイル ---
    const wideMq = window.matchMedia('(min-width:1181px)')
    const isWide = () => wideMq.matches && !wrap.classList.contains('no-pane')
    let active = -1
    function setActive(i) {
      active = i
      STEPS.forEach((s, k) => { s._link.setAttribute('aria-current', String(k === i)); if (isWide()) s._panel.hidden = k !== i })
      idleEl.hidden = i >= 0
      if (i >= 0) STEPS[i]._link.scrollIntoView({ block: 'nearest' })
    }
    function writingInPane() {
      const a = root.activeElement
      return isWide() && active >= 0 && a && a.tagName === 'TEXTAREA' && STEPS[active]._panel.contains(a)
    }
    function placePanels() {
      STEPS.forEach((s) => { if (isWide()) panelsEl.appendChild(s._panel); else { s._card.appendChild(s._panel); s._panel.hidden = false } })
      if (isWide()) paneEl.insertBefore(qblockEl, paneEl.firstChild)
      else filesEl.parentNode.insertBefore(qblockEl, filesEl)
      setActive(active)
    }
    const railBtn = $('toggleRail'), paneBtn = $('togglePane')
    function setCollapsed(cls, on) {
      wrap.classList.toggle(cls, on)
      railBtn.textContent = wrap.classList.contains('no-rail') ? '読む順番を出す' : '読む順番を畳む'
      paneBtn.textContent = wrap.classList.contains('no-pane') ? 'メモ欄を右に出す' : 'メモ欄を畳む'
      remember(`rv-${cls}`, on ? '1' : '')
    }
    setCollapsed('no-rail', recall('rv-no-rail') === '1')
    setCollapsed('no-pane', recall('rv-no-pane') === '1')
    railBtn.addEventListener('click', () => setCollapsed('no-rail', !wrap.classList.contains('no-rail')))
    paneBtn.addEventListener('click', () => { setCollapsed('no-pane', !wrap.classList.contains('no-pane')); placePanels() })
    placePanels()
    wideMq.addEventListener('change', placePanels)
    observers.push({ disconnect: () => wideMq.removeEventListener('change', placePanels) })

    const visible = {}
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => { visible[e.target.id] = e.isIntersecting })
      if (writingInPane()) return
      let found = -1
      STEPS.forEach((s, k) => { if (found < 0 && visible[s.id]) found = k })
      if (found >= 0) setActive(found)
      else if (STEPS.length && STEPS[0]._card.getBoundingClientRect().top > window.innerHeight * 0.34) setActive(-1)
    }, { rootMargin: '-33% 0px -66% 0px' })
    STEPS.forEach((s) => io.observe(s._card))
    observers.push(io)

    function goTo(i) {
      if (i < 0 || i >= STEPS.length) return
      const far = Math.abs(STEPS[i]._card.getBoundingClientRect().top) > window.innerHeight * 2
      const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      STEPS[i]._card.scrollIntoView({ behavior: far || reduce ? 'auto' : 'smooth' })
      setActive(i)
    }

    ctx.keydown = (ev) => {
      const n = parseInt(ev.key, 10)
      const shown = tabButtons.filter((b) => !b.hidden)
      if (n >= 1 && n <= shown.length) { ev.preventDefault(); showTab(shown[n - 1].dataset.tab); return }
      if (currentTab !== 'files') return
      if (ev.key === 'j') { ev.preventDefault(); goTo(active < 0 ? 0 : active + 1) } else if (ev.key === 'k') { ev.preventDefault(); goTo(active < 0 ? 0 : active - 1) } else if (ev.key === '[') { ev.preventDefault(); railBtn.click() } else if (ev.key === ']') { ev.preventDefault(); paneBtn.click() }
    }

    const layoutBtns = { split: $('layoutSplit'), unified: $('layoutUnified') }
    function setLayout(mode) {
      wrap.classList.toggle('split', mode === 'split')
      Object.keys(layoutBtns).forEach((k) => layoutBtns[k].setAttribute('aria-pressed', String(k === mode)))
    }
    Object.keys(layoutBtns).forEach((k) => layoutBtns[k].addEventListener('click', () => { setLayout(k); remember('rv-layout', k) }))
    setLayout(recall('rv-layout') === 'unified' ? 'unified' : 'split')
    const wrapToggle = $('wrapToggle')
    wrapToggle.addEventListener('change', () => wrap.classList.toggle('nowrap', !wrapToggle.checked))

    function updateProgress() {
      let done = 0, total = 0
      STEPS.forEach((s) => {
        if (s._cb.checked) done++
        const n = countFor(s.id)
        total += n
        s._cmt.hidden = n === 0
        s._cmt.textContent = `コメント ${n}`
        s._link.classList.toggle('done', s._cb.checked)
        s._cnt.hidden = n === 0
        s._cnt.textContent = String(n)
      })
      $('progText').textContent = `${done} / ${STEPS.length} 読了${total ? ` · 行コメント ${total}` : ''}`
      $('progFill').style.width = `${STEPS.length ? (done / STEPS.length) * 100 : 0}%`
      $('cntFiles').textContent = `${done}/${STEPS.length}`
      renderPreview()
    }

    // --- 段階のタブ ---
    const tabButtons = Array.prototype.slice.call(root.querySelectorAll('.tabs [data-tab]'))
    const views = Array.prototype.slice.call(root.querySelectorAll('.view[data-tab]'))
    let currentTab = null
    const tabScroll = {}
    const TAB_KEY = `rv-tab:${JOB}/${TASK}`
    const tabShown = (name) => tabButtons.some((b) => b.dataset.tab === name && !b.hidden)
    function numberTabs() { tabButtons.filter((b) => !b.hidden).forEach((b, i) => { b.querySelector('.n').textContent = String(i + 1) }) }
    function showTab(name) {
      if (!tabShown(name) || name === currentTab) return
      if (currentTab) tabScroll[currentTab] = window.scrollY
      currentTab = name
      views.forEach((v) => { v.hidden = v.dataset.tab !== name })
      tabButtons.forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === name)))
      window.scrollTo(0, tabScroll[name] || 0)
      remember(TAB_KEY, name)
      drawMermaid()
    }
    tabButtons.forEach((b) => b.addEventListener('click', () => showTab(b.dataset.tab)))
    root.addEventListener('click', (ev) => {
      const go = ev.target.closest && ev.target.closest('[data-goto]')
      if (go && root.contains(go)) { ev.preventDefault(); showTab(go.dataset.goto); return }
      const st = ev.target.closest && ev.target.closest('a[data-step]')
      if (st) {
        ev.preventDefault()
        showTab('files')
        const i = STEPS.findIndex((s) => s.id === st.dataset.step)
        if (i >= 0) goTo(i)
      }
    })

    // --- 図（mermaid）: 見えているタブの図だけを描く（隠れた図は大きさを測れない）---
    const allMermaid = Array.prototype.slice.call(root.querySelectorAll('pre.mermaid'))
    allMermaid.forEach((m) => { m.dataset.src = m.textContent; if ('c4' in m.dataset) m.textContent = `${m.dataset.src}\n${CLASS_DEFS}` })
    function drawMermaid() {
      const nodes = Array.prototype.slice.call(root.querySelectorAll('.view:not([hidden]) pre.mermaid:not([data-processed])'))
        .filter((m) => m.offsetParent !== null)
      if (!nodes.length) return
      nodes.forEach((m) => { m.dataset.processed = 'pending' })
      // mermaid.run は描く先を document から探すので、Shadow DOM の中には描けない。document の側で描いて SVG を差し込む
      loadMermaid().then(async (mm) => {
        if (!mm) return
        for (const m of nodes) {
          try {
            const { svg } = await mm.render(`rv-mermaid-${++mermaidSeq}`, m.textContent, mermaidHost())
            m.innerHTML = svg
            m.dataset.processed = 'true'
          } catch (e) {
            delete m.dataset.processed
            console.warn('図を描けませんでした', e)
          }
        }
      })
    }

    // --- 保存（ダッシュボードの /api/review/save）---
    // 保存先は job フォルダの state ファイルだけ。ブラウザに控えを置かない（投稿は state から組み立てるので）
    const pending = {}
    let retryTimer = null
    const pendingCount = () => Object.keys(pending).length
    ctx.pending = pendingCount
    const showBar = (text) => { barEl.textContent = text; barEl.hidden = false }
    function updateBar() {
      const n = pendingCount()
      if (n === 0) { barEl.hidden = true; return }
      showBar(`保存できていない書き込みが ${n} 件あります。ダッシュボード（factory/bin/dashboard）が動いているか確認してください。再送を続けます。`)
    }
    function scheduleRetry() {
      if (retryTimer || pendingCount() === 0) return
      retryTimer = setTimeout(() => {
        retryTimer = null
        Object.keys(pending).forEach((k) => { const p = pending[k]; save(p.kind, p.id, p.value, p.el).catch(() => {}) })
      }, 5000)
    }
    function save(kind, id, value, savedEl) {
      if (locked) return Promise.reject(new Error('locked'))
      const key = `${kind}/${id}`
      if (savedEl) { savedEl.textContent = '保存中…'; savedEl.classList.remove('err') }
      return fetch('/api/review/save', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job: JOB, task: TASK, kind, id, value }),
      }).then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        delete pending[key]
        updateBar()
        if (savedEl) savedEl.textContent = `保存しました ${new Date().toLocaleTimeString('ja-JP')}`
      }).catch((e) => {
        pending[key] = { kind, id, value, el: savedEl }
        updateBar()
        scheduleRetry()
        if (savedEl) { savedEl.textContent = '保存できていません（再送します）'; savedEl.classList.add('err') }
        throw e
      })
    }

    // --- 行コメント ---
    const lineComments = {}
    const lineKey = (stepId, idx) => `${stepId}_${idx}`
    const countFor = (stepId) => Object.keys(lineComments).filter((k) => lineComments[k] && lineComments[k].step === stepId && lineComments[k].text.trim() !== '').length
    const lineTimers = {}
    function saveLine(key, record, savedEl) {
      if (record.text.trim() === '') { delete lineComments[key]; return save('lines', key, null, savedEl) }
      lineComments[key] = record
      return save('lines', key, record, savedEl)
    }
    function badgeSelect(value) {
      const sel = el('select', `bdsel bd-${value}`)
      sel.setAttribute('aria-label', 'バッジ')
      Object.keys(BADGES).forEach((k) => { const o = el('option', null, `${k} — ${BADGES[k]}`); o.value = k; sel.appendChild(o) })
      sel.value = value
      return sel
    }
    function groupFor(span) {
      let g = span.nextSibling
      if (g && g.classList && g.classList.contains('tgroup')) return g
      g = el('div', 'tgroup')
      g.dataset.file = span.dataset.file
      if (span.style.gridRow) g.style.gridRow = String(parseInt(span.style.gridRow, 10) + 1)
      span.parentNode.insertBefore(g, span.nextSibling)
      return g
    }
    function openThread(step, idx, focus, anchorEl) {
      const span = step._spans[idx], pos = step._pos[idx]
      if (!span || !pos) return
      const key = lineKey(step.id, idx)
      let anchor = anchorEl || span
      const boxes = anchor.closest('section.file').querySelectorAll('.thread')
      const open = Array.prototype.find.call(boxes, (b) => b.dataset.key === key && b.offsetParent !== null)
      Array.prototype.forEach.call(boxes, (b) => { if (b.dataset.key === key && b !== open) b.remove() })
      if (open) { if (focus) open.querySelector('textarea').focus(); return }
      const box = el('div', 'thread')
      box.dataset.key = key
      box.dataset.file = pos.file
      const hd = el('div', 'hd')
      const loc = el('span', 'loc', `${pos.file}:${pos.line}${pos.side === 'L' ? ' (変更前)' : ''}`)
      const saved = el('span', 'saved')
      const sel = badgeSelect((lineComments[key] || {}).badge || 'imo')
      sel.disabled = locked
      hd.appendChild(sel); hd.appendChild(loc); hd.appendChild(saved)
      box.appendChild(hd)
      const ta = el('textarea')
      ta.disabled = locked
      ta.setAttribute('aria-label', `${pos.file} ${pos.line} 行目へのコメント`)
      ta.placeholder = 'この行について PR に書くこと（バッジは投稿時に先頭へ付きます）'
      ta.value = (lineComments[key] || {}).text || ''
      box.appendChild(ta)
      const acts = el('div', 'acts')
      const close = el('button', 'btn', '閉じる'); close.type = 'button'
      const del = el('button', 'btn del', 'コメントを削除'); del.type = 'button'; del.disabled = locked
      acts.appendChild(close); acts.appendChild(del)
      box.appendChild(acts)
      const record = () => ({ step: step.id, idx, label: step.label, file: pos.file, line: pos.line, side: pos.side, code: pos.code,
        badge: sel.value, text: ta.value, updatedAt: new Date().toISOString() })
      function persist() {
        const rec = record()
        saved.textContent = '保存中…'
        clearTimeout(lineTimers[key])
        lineTimers[key] = setTimeout(() => {
          saveLine(key, rec, saved).catch(() => {})
          markHas(step, idx, ta.value.trim() !== '')
          updateProgress()
        }, 500)
      }
      function closeBox() {
        if (locked) { box.remove(); return }
        clearTimeout(lineTimers[key])
        Promise.resolve(saveLine(key, record())).catch(() => {})
        markHas(step, idx, ta.value.trim() !== '')
        box.remove()
        updateProgress()
      }
      ta.addEventListener('input', persist)
      sel.addEventListener('change', () => { sel.className = `bdsel bd-${sel.value}`; persist() })
      ta.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && !ev.isComposing && ev.keyCode !== 229) { ev.preventDefault(); ev.stopPropagation(); closeBox() } })
      close.addEventListener('click', closeBox)
      del.addEventListener('click', () => {
        clearTimeout(lineTimers[key])
        ta.value = ''
        Promise.resolve(saveLine(key, { text: '' })).catch(() => {})
        markHas(step, idx, false)
        box.remove()
        updateProgress()
      })
      if (anchor.tagName === 'TR' || anchor.tagName === 'LI') anchor = anchor.closest('table, ul, ol')
      if (anchor.classList.contains('ln')) groupFor(anchor).appendChild(box)
      else anchor.parentNode.insertBefore(box, anchor.nextSibling)
      if (focus) { ta.focus(); box.scrollIntoView({ block: 'nearest' }) }
    }
    function paintLineComments() {
      STEPS.forEach((step) => Object.keys(step._spans).forEach((idx) => {
        const rec = lineComments[lineKey(step.id, idx)]
        markHas(step, idx, !!(rec && rec.text.trim() !== ''))
      }))
      updateProgress()
    }
    const noteTimers = {}
    function saveNote(step) {
      const value = { step: step.id, file: step.dir + step.names, text: step._ta.value, done: step._cb.checked, updatedAt: new Date().toISOString() }
      step._saved.textContent = '保存中…'
      clearTimeout(noteTimers[step.id])
      noteTimers[step.id] = setTimeout(() => save('notes', step.id, value, step._saved).catch(() => {}), 600)
    }
    STEPS.forEach((s) => {
      s._ta.addEventListener('input', () => saveNote(s))
      s._cb.addEventListener('change', () => { updateProgress(); saveNote(s) })
    })

    // --- AI の指摘: 差分の行の下と、AI の指摘のタブの 2 か所に出す。state は 1 つ ---
    const aiState = {}, aiViews = {}, aiTimers = {}
    const aiRec = (f) => aiState[f.id] || { fid: f.id, decision: null, badge: f.badge, text: f.body }
    const locText = (f) => f.path ? `${f.path}:${f.start_line ? `${f.start_line}-` : ''}${f.line}${f.side === 'L' ? '（変更前）' : ''}` : 'PR 全体（全体コメントに続けて投稿）'
    function paintAi(f, v) {
      const r = aiRec(f)
      if (root.activeElement !== v.ta) v.ta.value = r.text
      v.sel.value = r.badge; v.sel.className = `bdsel bd-${r.badge}`
      v.box.dataset.decision = r.decision || ''
      v.acc.setAttribute('aria-pressed', String(r.decision === 'accept'))
      v.rej.setAttribute('aria-pressed', String(r.decision === 'reject'))
      v.state.textContent = r.decision === 'accept' ? '採用（投稿する）' : r.decision === 'reject' ? '不採用（投稿しない）' : '未判断'
      v.reset.hidden = r.text === f.body && r.badge === f.badge
    }
    const paintAiAll = (f) => (aiViews[f.id] || []).forEach((v) => paintAi(f, v))
    function updateAi(f, patch, delay) {
      const r = Object.assign({}, aiRec(f), patch, { fid: f.id, updatedAt: new Date().toISOString() })
      aiState[f.id] = r
      paintAiAll(f)
      updateAiCounts()
      renderPreview()
      const vs = aiViews[f.id] || []
      vs.forEach((v) => { v.saved.textContent = '保存中…'; v.saved.classList.remove('err') })
      clearTimeout(aiTimers[f.id])
      aiTimers[f.id] = setTimeout(() => {
        save('ai', f.id, r, null)
          .then(() => vs.forEach((v) => { v.saved.textContent = `保存しました ${new Date().toLocaleTimeString('ja-JP')}` }))
          .catch(() => vs.forEach((v) => { v.saved.textContent = '保存できていません（再送します）'; v.saved.classList.add('err') }))
      }, delay)
    }
    function buildAiBox(f, inDiff) {
      const box = el(inDiff ? 'div' : 'article', inDiff ? 'thread ai aibox' : 'finding aibox')
      box.dataset.fid = f.id
      if (inDiff) box.dataset.file = f.path
      const top = el('div', 'top')
      const sel = badgeSelect(f.badge)
      top.appendChild(el('span', 'who', 'AI'))
      top.appendChild(sel)
      top.appendChild(el('span', 'ttl', f.title))
      const conf = el('span', 'conf')
      conf.title = `AI の確信度 ${f.confidence} / 5`
      for (let ci = 1; ci <= 5; ci++) conf.appendChild(el('i', ci <= f.confidence ? 'on' : null))
      conf.appendChild(el('span', 't', `確信度 ${f.confidence}${CONF_LABEL[f.confidence]}`))
      top.appendChild(conf)
      top.appendChild(el('span', 'cat', (PAGE.categories[f.category] || f.category) + (f.domain ? `・${f.domain}` : '')))
      box.appendChild(top)
      box.dataset.conf = String(f.confidence)
      if (f.confidence <= 2) {
        const lc = el('p', 'lowconf')
        lc.appendChild(el('b', null, '人の目で確かめて'))
        lc.appendChild(el('span', null, `AI はこの指摘に確信がありません（${PAGE.uncertainty[f.uncertainty] || '理由の記載なし'}）。根拠を開いて、事実かどうかを判断してください。`))
        box.appendChild(lc)
      }
      if (inDiff || !f.path) {
        box.appendChild(el('p', 'loc', locText(f)))
      } else {
        const a = el('a', 'loc', `${locText(f)} — 差分で見る`)
        a.href = '#'
        a.addEventListener('click', (ev) => { ev.preventDefault(); showTab('files'); if (f._diffBox) f._diffBox.scrollIntoView({ block: 'center' }) })
        box.appendChild(a)
      }
      if (f.why) {
        const det = el('details', 'why')
        det.appendChild(el('summary', null, '根拠（投稿しない）'))
        const wd = el('div')
        wd.innerHTML = f.why // AI が書いた HTML（content.json 由来）
        det.appendChild(wd)
        det.addEventListener('toggle', () => { if (det.open) drawMermaid() })
        box.appendChild(det)
      }
      const ta = el('textarea')
      ta.setAttribute('aria-label', `${f.title} の投稿本文`)
      box.appendChild(ta)
      const dec = el('div', 'dec')
      const acc = el('button', 'btn acc', '採用'); acc.type = 'button'
      const rej = el('button', 'btn rej', '不採用'); rej.type = 'button'
      const state = el('span', 'state')
      const reset = el('button', 'btn reset', 'AI の文面に戻す'); reset.type = 'button'
      const saved = el('span', 'saved')
      dec.appendChild(acc); dec.appendChild(rej); dec.appendChild(state); dec.appendChild(reset)
      box.appendChild(dec)
      box.appendChild(saved)
      const v = { box, sel, ta, acc, rej, state, reset, saved };
      (aiViews[f.id] = aiViews[f.id] || []).push(v)
      sel.addEventListener('change', () => updateAi(f, { badge: sel.value }, 0))
      ta.addEventListener('input', () => updateAi(f, { text: ta.value }, 500))
      acc.addEventListener('click', () => updateAi(f, { decision: aiRec(f).decision === 'accept' ? null : 'accept' }, 0))
      rej.addEventListener('click', () => updateAi(f, { decision: aiRec(f).decision === 'reject' ? null : 'reject' }, 0))
      reset.addEventListener('click', () => updateAi(f, { text: f.body, badge: f.badge }, 0))
      paintAi(f, v)
      return box
    }
    FINDINGS.forEach((f) => {
      if (!f.path) return
      STEPS.some((step) => Object.keys(step._pos).some((i) => {
        const p = step._pos[i]
        if (p.file !== f.path || p.line !== f.line || p.side !== f.side) return false
        step._spans[i].classList.add('aimk')
        f._diffBox = buildAiBox(f, true)
        groupFor(step._spans[i]).appendChild(f._diffBox)
        return true
      }))
    })
    const aiListEl = $('aiList')
    FINDINGS.slice().sort((a, b) => a.confidence - b.confidence).forEach((f) => aiListEl.appendChild(buildAiBox(f, false)))
    $('aiEmpty').hidden = FINDINGS.length > 0
    let aiFilter = 'all'
    const filterBtns = Array.prototype.slice.call(root.querySelectorAll('.ai-filter [data-filter]'))
    function applyAiFilter() {
      filterBtns.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.filter === aiFilter)))
      Array.prototype.forEach.call(aiListEl.children, (art) => {
        const d = art.dataset.decision || 'todo'
        art.hidden = aiFilter === 'low' ? Number(art.dataset.conf) > 2 : aiFilter !== 'all' && d !== aiFilter
      })
    }
    filterBtns.forEach((b) => b.addEventListener('click', () => { aiFilter = b.dataset.filter; applyAiFilter() }))
    function updateAiCounts() {
      const decided = FINDINGS.filter((f) => aiRec(f).decision).length
      $('cntAi').textContent = FINDINGS.length ? `${decided}/${FINDINGS.length}` : ''
      applyAiFilter()
    }

    // --- 投稿 ---
    const summaryEl = $('summaryBody'), submitSavedEl = $('submitSaved')
    const eventInputs = Array.prototype.slice.call(root.querySelectorAll('input[name="event"]'))
    if (PAGE.selfPr) {
      eventInputs.forEach((i) => { if (i.value !== 'COMMENT') i.disabled = true })
      $('selfPrNote').hidden = false
    }
    const currentEvent = () => { const c = eventInputs.filter((i) => i.checked)[0]; return c ? c.value : 'COMMENT' }
    function setEvent(v) {
      eventInputs.forEach((i) => { i.checked = i.value === v && !i.disabled })
      if (!eventInputs.some((i) => i.checked)) eventInputs[0].checked = true
    }
    const intentSet = $('intentSet')
    const intentInputs = Array.prototype.slice.call(root.querySelectorAll('input[name="intent"]'))
    const currentIntent = () => { const c = intentInputs.filter((i) => i.checked)[0]; return c ? c.value : null }
    const setIntent = (v) => intentInputs.forEach((i) => { i.checked = i.value === v })
    const needsIntent = (ev) => !!PAGE.factoryJob && ev === 'COMMENT'
    const paintIntent = () => { intentSet.hidden = !needsIntent(PAGE.selfPr ? 'COMMENT' : currentEvent()) }
    let submitTimer = null
    function saveSubmit(delay) {
      paintIntent()
      const value = { event: currentEvent(), intent: currentIntent(), body: summaryEl.value, updatedAt: new Date().toISOString() }
      submitSavedEl.textContent = '保存中…'
      clearTimeout(submitTimer)
      submitTimer = setTimeout(() => save('submit', 'main', value, submitSavedEl).catch(() => {}), delay)
      renderPreview()
    }
    eventInputs.forEach((i) => i.addEventListener('change', () => saveSubmit(0)))
    intentInputs.forEach((i) => i.addEventListener('change', () => saveSubmit(0)))
    summaryEl.addEventListener('input', () => saveSubmit(600))

    const previewEl = $('preview')
    let lastPreview = { comments: 0, body: false, undecided: 0 }
    // PR に投稿される内容。採用した AI の指摘と、人の行コメントだけを載せる（自分用メモは載せない）
    function renderPreview() {
      const items = [], general = []
      FINDINGS.forEach((f) => {
        const r = aiRec(f)
        if (r.decision !== 'accept' || !r.text.trim()) return
        const it = { badge: r.badge, loc: locText(f), text: r.text, src: 'AI', order: f.path ? `${f.path}:${String(f.line).padStart(6, '0')}` : '' };
        (f.path ? items : general).push(it)
      })
      Object.keys(lineComments).forEach((k) => {
        const c = lineComments[k]
        if (!c || !c.text.trim()) return
        items.push({ badge: c.badge || 'imo', loc: `${c.file}:${c.line}${c.side === 'L' ? '（変更前）' : ''}`, text: c.text, src: '自分', order: `${c.file}:${String(c.line).padStart(6, '0')}` })
      })
      items.sort((a, b) => (a.order < b.order ? -1 : a.order > b.order ? 1 : 0))
      const undecided = FINDINGS.filter((f) => !aiRec(f).decision).length
      previewEl.textContent = ''
      if (undecided) {
        const w = el('p', 'warn', `未判断の AI の指摘が ${undecided} 件あります。未判断のものは投稿しません。`)
        const go = el('a', null, ' AI の指摘を見る'); go.href = '#'
        go.addEventListener('click', (ev) => { ev.preventDefault(); aiFilter = 'todo'; applyAiFilter(); showTab('ai') })
        w.appendChild(go)
        previewEl.appendChild(w)
      }
      previewEl.appendChild(el('h3', null, `全体コメント（${EVENT_LABEL[PAGE.selfPr ? 'COMMENT' : currentEvent()]}）`))
      const body = [summaryEl.value.trim()].concat(general.map((g) => `[${g.badge}] ${g.text.trim()}`)).filter((x) => x).join('\n\n')
      previewEl.appendChild(el('pre', null, body || '（なし）'))
      previewEl.appendChild(el('h3', null, `行コメント ${items.length} 件`))
      if (!items.length) previewEl.appendChild(el('p', 'note', '（なし）'))
      const ol = el('ol')
      items.forEach((it) => {
        const li = el('li')
        li.appendChild(el('span', `bd bd-${it.badge}`, it.badge))
        li.appendChild(el('span', 'loc', it.loc))
        li.appendChild(el('span', 'src', it.src === 'AI' ? 'AI の指摘から' : '自分のコメント'))
        li.appendChild(el('pre', null, it.text.trim()))
        ol.appendChild(li)
      })
      if (items.length) previewEl.appendChild(ol)
      lastPreview = { comments: items.length, body: !!body, undecided }
      const total = items.length + (body ? 1 : 0)
      $('cntSubmit').textContent = total ? String(total) : ''
    }

    const postBtn = $('postBtn'), postMsg = $('postMsg'), staleList = $('staleList')
    function showPosted(rec) {
      postMsg.className = 'post-msg'
      postMsg.textContent = `投稿しました（${EVENT_LABEL[rec.event]}${rec.intent && PAGE.factoryJob ? `・このあと: ${INTENT_LABEL[rec.intent]}` : ''}・行コメント ${rec.comments} 件・${new Date(rec.at).toLocaleString('ja-JP')}）: `
      const a = el('a', null, rec.url); a.href = rec.url; a.target = '_blank'; a.rel = 'noopener'
      postMsg.appendChild(a)
      postBtn.textContent = 'もう一度投稿する'
    }
    const postFail = (text) => { postMsg.className = 'post-msg err'; postMsg.textContent = text }
    // 選び直したら、前に押したときのエラーは当てはまらなくなる
    const clearFail = () => { if (postMsg.classList.contains('err')) { postMsg.className = 'post-msg'; postMsg.textContent = '' } }
    eventInputs.concat(intentInputs).forEach((i) => i.addEventListener('change', clearFail))
    const clearStale = () => { staleList.textContent = ''; staleList.hidden = true }
    // 差分に無い行への行コメント（前のラウンドのもの・作り直しで消えた行）。差分には出ないので、ここで見せて消させる
    function showStale(items) {
      clearStale()
      items.forEach((it) => {
        const li = el('li')
        li.appendChild(el('span', `bd bd-${it.badge}`, it.badge))
        li.appendChild(el('span', 'loc', `${it.file}:${it.line}${it.side === 'L' ? '（変更前）' : ''}`))
        li.appendChild(el('p', 'why', it.reason))
        li.appendChild(el('pre', null, String(it.text || '').trim()))
        const del = el('button', 'btn', 'このコメントを消す'); del.type = 'button'
        del.addEventListener('click', () => {
          del.disabled = true
          save('lines', it.id, null).then(() => {
            delete lineComments[it.id]
            li.remove()
            if (!staleList.children.length) { clearStale(); postMsg.className = 'post-msg'; postMsg.textContent = '差分に無い行コメントを消しました。投稿し直してください。' }
            paintLineComments()
            renderPreview()
          }).catch(() => { del.disabled = false })
        })
        li.appendChild(del)
        staleList.appendChild(li)
      })
      staleList.hidden = !items.length
    }
    function sendPost(force) {
      const ev = PAGE.selfPr ? 'COMMENT' : currentEvent()
      postBtn.disabled = true
      postMsg.className = 'post-msg'; postMsg.textContent = '投稿しています…'; clearStale()
      return fetch('/api/review/post', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job: JOB, task: TASK, event: ev, intent: needsIntent(ev) ? currentIntent() : null,
          comments: lastPreview.comments, body: lastPreview.body, force: !!force }),
      }).then((res) => res.json().catch(() => ({})).then((d) => ({ ok: res.ok, status: res.status, d })))
        .then((r) => {
          postBtn.disabled = false
          // 投稿したものはサーバが state から外したので、読み直して画面の書き込みも空にする（残すと次の保存で戻る）
          if (r.ok) { showPosted(r.d); later(() => { current = null; route() }, 1200); return }
          const err = r.d.error || `HTTP ${r.status}`
          if (r.status === 409 && r.d.stale) { postFail(`投稿できませんでした: ${err}`); showStale(r.d.stale); return }
          if (r.status === 409 && /もう投稿しています/.test(err) && window.confirm('この head にはもう投稿しています。同じ内容をもう一度投稿しますか？')) return sendPost(true)
          postFail(`投稿できませんでした: ${err}`)
        })
        .catch((e) => { postBtn.disabled = false; postFail(`投稿できませんでした: ${e.message}`) })
    }
    postBtn.addEventListener('click', () => {
      if (locked) { postFail('保存先につながっていないので投稿できません。'); return }
      if (pendingCount() > 0) { postFail('保存が終わっていない書き込みがあります。保存されてから押してください。'); return }
      renderPreview()
      const ev = PAGE.selfPr ? 'COMMENT' : currentEvent()
      if (!lastPreview.comments && !lastPreview.body && ev !== 'APPROVE') { postFail('投稿する内容がありません。'); return }
      if (needsIntent(ev) && !currentIntent()) { postFail('「このあと」（直してもらう / next も直してもらう / OK）を選んでください。'); return }
      const msg = `${EVENT_LABEL[ev]}${needsIntent(ev) ? `（このあと: ${INTENT_LABEL[currentIntent()]}）` : ''} で PR に投稿します。\n行コメント ${lastPreview.comments} 件・全体コメント ${lastPreview.body ? 'あり' : 'なし'}${lastPreview.undecided ? `\n未判断の AI の指摘 ${lastPreview.undecided} 件は投稿しません。` : ''}`
      if (window.confirm(msg)) sendPost(false)
    })

    // --- 保存済みの内容を読み戻す ---
    function restore(state) {
      STEPS.forEach((s) => {
        const v = (state.notes || {})[s.id]
        if (!v) return
        if (typeof v.text === 'string') s._ta.value = v.text
        if (typeof v.done === 'boolean') s._cb.checked = v.done
      })
      const lines = state.lines || {}
      Object.keys(lines).forEach((k) => { const rec = lines[k]; if (rec && rec.step && typeof rec.text === 'string') lineComments[lineKey(rec.step, rec.idx)] = rec })
      const ai = state.ai || {}
      Object.keys(ai).forEach((fid) => { if (ai[fid] && typeof ai[fid].text === 'string') aiState[fid] = ai[fid] })
      FINDINGS.forEach(paintAiAll)
      const sub = (state.submit || {}).main
      if (sub) {
        if (typeof sub.body === 'string') summaryEl.value = sub.body
        setEvent(sub.event)
        setIntent(sub.intent)
      }
      paintIntent()
      updateAiCounts()
      paintLineComments()
    }

    // --- 再レビュー: 前回からの変更 ---
    const RR = D.rereview
    if (RR) {
      root.querySelector('.tabs [data-tab="rereview"]').hidden = false
      $('rrPrev').textContent = String(RR.previous).slice(0, 7)
      $('rrHead').textContent = String(RR.head).slice(0, 7)
      if (RR.error) { $('rrError').textContent = RR.error; $('rrError').hidden = false }
      const RR_ST = { changed: '該当箇所が変わった', file: '同じファイルの別の箇所だけ変わった', same: '変わっていない', outdated: 'GitHub 上で古いコメント扱い' }
      const sumEl = $('rrSum');
      ['changed', 'file', 'same', 'outdated'].forEach((k) => { if (RR.stats[k]) sumEl.appendChild(el('span', `rr-st ${k}`, `${RR_ST[k]} ${RR.stats[k]} 件`)) })
      if (!RR.comments.length) sumEl.appendChild(el('span', 'note', '前回の行コメントはありません'))
      const order = { same: 0, file: 1, changed: 2, outdated: 3 }
      RR.comments.slice().sort((a, b) => order[a.status] - order[b.status]).forEach((c) => {
        const li = el('li', 'rr-item')
        const hd = el('div', 'hd')
        hd.appendChild(el('span', `rr-st ${c.status}`, RR_ST[c.status]))
        const bm = /^!\[[^\]]*\]\(https:\/\/img\.shields\.io\/badge\/review-([a-z]+)[^)]*\)\s*/.exec(c.body)
        if (bm) hd.appendChild(el('span', `bd bd-${bm[1]}`, bm[1]))
        const a = el('a', null, `${c.path}:${c.line}`); a.href = c.url; a.target = '_blank'; a.rel = 'noopener'
        hd.appendChild(a)
        li.appendChild(hd)
        li.appendChild(el('pre', null, bm ? c.body.slice(bm[0].length) : c.body))
        c.replies.forEach((r) => { const rp = el('div', 'reply'); rp.appendChild(el('div', 'who', `${r.who} の返信`)); rp.appendChild(el('pre', null, r.body)); li.appendChild(rp) })
        $('rrList').appendChild(li)
      })
      const diffEl = $('rrDiff')
      const parts = RR.diff ? RR.diff.split(/(?=^diff --git )/m) : []
      if (!parts.length && !RR.error) diffEl.appendChild(el('p', 'note', '前回からコードの変更はありません。'))
      parts.forEach((part) => {
        const m = part.match(/^diff --git a\/(.+?) b\/(.+)$/m)
        const box = el('div', 'rr-diff')
        box.appendChild(el('h4', null, m ? m[2] : '(不明なファイル)'))
        const pre = el('pre')
        part.split('\n').forEach((line) => {
          if (/^(diff --git|index |--- |\+\+\+ |new file|deleted file|similarity|rename )/.test(line)) return
          const cls = line[0] === '+' ? 'a' : line[0] === '-' ? 'd' : line.indexOf('@@') === 0 ? 'h' : null
          pre.appendChild(el('span', cls, line || ' '))
        })
        box.appendChild(pre)
        diffEl.appendChild(box)
      })
      $('cntRr').textContent = String(RR.comments.length || '')
    }

    numberTabs()
    $('storenote').textContent = `書いた内容は job フォルダの review-page/${TASK}/review.state.json に保存し、投稿は state から組み立てます。`
    restore(payload.state && typeof payload.state === 'object' ? payload.state : {})
    paintIntent()
    renderPreview()
    const mine = (payload.posts || []).filter((x) => x.head === PAGE.head)
    if (mine.length) showPosted(mine[mine.length - 1])
    const stored = recall(TAB_KEY)
    showTab(stored && tabShown(stored) ? stored : RR ? 'rereview' : 'req')
    highlight(STEPS)
  }

  // 差分のシンタックスハイライト。全行に同じ規則で色を付けるだけ。CDN に届かなければ色なしのまま読める
  const LANGS = {
    ts: 'typescript', mts: 'typescript', cts: 'typescript', tsx: 'tsx', js: 'javascript', mjs: 'javascript', cjs: 'javascript',
    gs: 'javascript', jsx: 'jsx', py: 'python', json: 'json', yml: 'yaml', yaml: 'yaml', sh: 'bash', bash: 'bash',
    sql: 'sql', css: 'css', scss: 'scss', html: 'html', vue: 'vue', go: 'go', rb: 'ruby', java: 'java', kt: 'kotlin',
    rs: 'rust', php: 'php', tf: 'hcl', toml: 'toml', md: 'markdown', prisma: 'prisma',
  }
  function langOf(file) {
    const base = file.split('/').pop()
    if (/^Dockerfile/.test(base)) return 'docker'
    return LANGS[base.split('.').pop().toLowerCase()]
  }
  let hlPromise = null
  async function highlight(steps) {
    const files = new Map()
    steps.forEach((s) => Object.values(s._spans).forEach((ln) => {
      const lang = langOf(ln.dataset.file)
      if (!lang) return
      let f = files.get(ln.dataset.file)
      if (!f) files.set(ln.dataset.file, (f = { lang, before: [], after: [] }))
      if (!ln.classList.contains('a')) f.before.push(ln)
      if (!ln.classList.contains('d')) f.after.push(ln)
    }))
    if (!files.size) return
    try {
      if (!hlPromise) hlPromise = import(LIBS.shiki).then(({ createHighlighter }) => createHighlighter({ themes: ['github-dark'], langs: [] }))
      const hl = await hlPromise
      const loaded = new Set()
      for (const lang of new Set([...files.values()].map((f) => f.lang))) {
        try { await hl.loadLanguage(lang); loaded.add(lang) } catch (e) { console.warn('ハイライトできない言語', lang, e) }
      }
      const paint = (lines, lang, skip) => {
        const text = lines.map((ln) => ln.children[1].textContent).join('\n')
        const { tokens } = hl.codeToTokens(text, { lang, theme: 'github-dark' })
        lines.forEach((ln, i) => {
          if (skip(ln) || !tokens[i]) return
          const frag = document.createDocumentFragment()
          tokens[i].forEach((tk) => { const s = el('span', 'tk', tk.content); if (tk.color) s.style.color = tk.color; frag.appendChild(s) })
          if (ln.children[4]) ln.children[4].replaceChildren(frag.cloneNode(true))
          ln.children[1].replaceChildren(frag)
        })
      }
      for (const f of files.values()) {
        if (!loaded.has(f.lang) || f.after.length + f.before.length > 6000) continue
        if (!f.after[0] && !f.before[0]) continue
        if (!(f.after[0] || f.before[0]).isConnected) return // 画面を閉じた
        paint(f.before, f.lang, (ln) => !ln.classList.contains('d'))
        paint(f.after, f.lang, () => false)
        await new Promise((r) => setTimeout(r))
      }
    } catch (e) {
      console.warn('シンタックスハイライトを適用できませんでした', e)
    }
  }

  // ボードから来たか（戻るで戻れるか）。直接 #review/... を開いたときは戻る先が無いので hash を消す
  let cameFromBoard = false
  window.addEventListener('hashchange', (ev) => { cameFromBoard = !/#review\//.test(ev.oldURL) && /#review\//.test(ev.newURL) ? true : cameFromBoard })
  route()
})()
