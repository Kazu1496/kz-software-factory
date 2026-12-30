// job の画面（#job/<job>）。左 = 工程の流れ、中央 = 選んだものの計画と実績・ログ・報告、右 = 人の判断と要点。
// 中身は /api/flow（factory/lib/flow.py）、ログは /api/flow-log。共通の関数（$・esc・markdown など）は dashboard.html のもの。
const J_NEXT = { building: '実装', integrating: '統合', accepting: '受入', reviewing: 'レビュー', approving: '承認' }
const J_TONE = { good: 'good', stop: 'stop', warn: 'warn' }
let flow = null
let flowStage = null // flow を取ったときの stage（終わった job は、変わるまで取り直さない）
let sel = null // {item, round, log, doc}。null は自動（動いているもの、無ければ最初の工程）、{none: true} は何も選んでいない
let listAt = { view: '', y: 0 } // job を開く前の一覧と、そのスクロール位置（同じ一覧に戻ったら、同じ所から見られるようにする）
let planOpen = false
let logRows = null // {key, live, lines, gone}
const jHtml = {} // 欄ごとの、最後に描いた HTML（変わったときだけ描き直し、スクロールと入力を保つ）

// ---- 書き方 ----
const jp = (n) => String(n).padStart(2, '0')
function jDur(sec) {
  if (sec == null) return '—'
  const s = Math.round(sec)
  if (s >= 3600) return `${Math.floor(s / 3600)}h${jp(Math.floor((s % 3600) / 60))}m`
  return s >= 60 ? `${Math.floor(s / 60)}m${jp(s % 60)}s` : `${s}s`
}
function jLong(sec) {
  const m = Math.max(1, Math.floor(sec / 60))
  return m >= 60 ? `${Math.floor(m / 60)} 時間${m % 60 ? ` ${m % 60} 分` : ''}` : `${m} 分`
}
const jMin = (sec) => sec < 60 ? '1 分以内' : `約 ${sec < 300 ? Math.round(sec / 30) / 2 : Math.round(sec / 60)} 分`
const jLeft = (l) => l.low != null && l.high - l.low >= 60 ? `約 ${Math.max(1, Math.round(l.low / 60))}〜${Math.max(2, Math.round(l.high / 60))} 分` : jMin(l.sec)
function jClock(at, base) {
  const d = new Date(at * 1000)
  const day = base && new Date(base * 1000).toDateString() !== d.toDateString() ? `${d.getMonth() + 1}/${d.getDate()} ` : ''
  return `${day}${jp(d.getHours())}:${jp(d.getMinutes())}`
}
const jSec = (at) => { const d = new Date(at * 1000); return `${jClock(at)}:${jp(d.getSeconds())}` }
function jDiff(sec) {
  if (sec == null) return ''
  if (Math.abs(sec) < 30) return '計画どおり'
  return sec > 0 ? `<span class="late">計画より ${jDur(sec)} 遅れ</span>` : `<span class="early">計画より ${jDur(-sec)} 早い</span>`
}
const jSign = (sec) => sec == null ? '<span class="mu">—</span>'
  : `<span class="${sec >= 30 ? 'late' : sec <= -30 ? 'early' : 'mu'}">${sec > 0 ? '+' : sec < 0 ? '−' : ''}${jDur(Math.abs(sec))}</span>`

function jSet(id, html) {
  if (jHtml[id] === html) return false
  jHtml[id] = html
  $(id).innerHTML = html
  return true
}

// ---- 開く・閉じる ----
const jobHref = (id) => `#job/${id.split('/').map(encodeURIComponent).join('/')}`
const jobOfHash = () => location.hash.startsWith('#job/') ? location.hash.slice(5).split('/').map(decodeURIComponent).join('/') : null
let openAtDoc = null // 検索で当たったファイルから開くときの、最初に出す報告
function openJob(id, path) {
  openAtDoc = path || (query && contentHits.get(id)?.[0]?.path) || null
  if (jobOfHash() === id) routeJob()
  else location.hash = jobHref(id)
}
function closeJob() { if (jobOfHash()) location.hash = '' }

function routeJob() {
  const id = jobOfHash()
  if (!id) {
    if (openJobId) { openJobId = null; document.body.classList.remove('view-job'); $('job').hidden = true; if (!location.hash.startsWith('#review/')) { setView(view); window.scrollTo(0, listAt.view === view ? listAt.y : 0) } }
    return
  }
  const opened = id !== openJobId
  if (opened) {
    if (!openJobId) listAt = { view, y: window.scrollY }
    flow = null; flowStage = null; sel = null; logRows = null; planOpen = false; qsKey = ''; qsNotice = ''
    for (const k of Object.keys(jHtml)) delete jHtml[k]
    for (const part of ['j-head', 'j-sum', 'j-flow', 'j-main', 'j-side']) $(part).innerHTML = ''
    $('j-questions').innerHTML = ''; $('j-questions').hidden = true
  }
  openJobId = id
  if (openAtDoc) { sel = { item: null, doc: openAtDoc }; openAtDoc = null }
  document.body.classList.remove('view-board', 'view-sessions')
  document.body.classList.add('view-job')
  $('job').hidden = false
  if (opened) { window.scrollTo(0, 0); $('job').scrollTop = 0; for (const el of document.querySelectorAll('.j-col')) el.scrollTop = 0 }
  refreshJob()
}

async function refreshJob() {
  const id = openJobId
  const job = jobs.find((j) => j.id === id)
  if (!job) { if (jobs.length) jSet('j-head', `<p class="note">job が無い: ${esc(id)}</p>`); return }
  jSet('j-head', headHtml(job))
  renderQuestions(job) // 工程の記録を読めなくても、問いには答えられるようにする
  const over = job.stage === 'done' || job.stage === 'abandoned'
  if (!flow || !over || flowStage !== job.stage) {
    try {
      const res = await fetch(`/api/flow?job=${encodeURIComponent(id)}`, { cache: 'no-store' })
      if (!res.ok) throw new Error(await res.text())
      const data = await res.json()
      if (openJobId !== id) return
      flow = data; flowStage = job.stage
    } catch (err) {
      if (openJobId === id && !flow) jSet('j-main', `<p class="note">工程の記録を読めない: ${esc(err.message)}</p>`)
      return
    }
  }
  renderJob()
  await loadLog()
}

// ---- 選んでいるもの ----
const jRound = (item, n) => item.rounds.find((r) => r.n === n) || item.rounds[item.rounds.length - 1]
/** 最初に出す周回。動いているものと 4 周以上は最新、終わったものは 1 周目（計画と比べられる周） */
const firstRound = (item) => !item.rounds.length ? null : item.state !== 'done' || item.rounds.length > 3 ? item.rounds[item.rounds.length - 1].n : 1
const NO_ITEM = { id: '', stage: '', rounds: [] }
function current() {
  if (sel?.none) return { item: NO_ITEM, round: null, log: null, doc: null }
  const id = sel?.item && flow.items[sel.item] ? sel.item : flow.running[0] || flow.stages.find((s) => flow.items[s].state !== 'done') || flow.stages[0]
  const item = flow.items[id]
  const round = item.rounds.length ? jRound(item, sel?.item ? sel.round ?? firstRound(item) : firstRound(item)) : null
  const log = round?.logs.find((l) => l.key === sel?.log) || (sel?.log === undefined ? round?.logs.slice().reverse().find((l) => l.live) : null) || null
  return { item, round, log, doc: sel?.doc || null }
}
function pick(change) {
  const cur = current()
  sel = { item: cur.item.id, round: cur.round?.n, log: sel?.log, doc: null, ...change }
  logRows = null
  $('j-main').scrollTop = 0
  renderJob()
  loadLog()
}

function unpick() {
  sel = { none: true }
  logRows = null
  renderJob()
}

// ---- 左: 流れ ----
function itemNote(item, brief) {
  const cur = item.rounds[item.rounds.length - 1]
  if (item.state === 'done') return [`100%`, jDur(item.sec), brief ? '' : jDiff(item.diff)].filter(Boolean).join(' · ')
  if (item.state === 'stopped') return `途中で終わった · ${jDur(item.sec)}`
  if (item.state === 'blocked') return '<span class="stop">答え待ち</span>'
  if (item.state === 'run') {
    const total = item.left && cur.n === 1 && item.plan ? cur.sec - cur.waited + item.left.sec - item.plan : null
    return [item.percent != null ? `約 ${item.percent}%` : jDur(cur.sec), item.left ? `あと${jLeft(item.left)}` : '', brief ? '' : jDiff(total)].filter(Boolean).join(' · ')
  }
  return item.rounds.length ? 'やり直し待ち' : item.plan ? `待ち · ${jMin(item.plan)}` : '待ち'
}
/** 計画が無くて進み具合が分からないものは、動いていることだけを薄い帯で出す */
const jBar = (item) => `<span class="j-bar ${item.state} ${item.state === 'run' && item.percent == null ? 'unknown' : ''}"><i style="width:${item.state === 'done' ? 100 : item.percent ?? (item.state === 'run' ? 100 : 0)}%"></i></span>`
function itemButton(id, cur) {
  const item = flow.items[id]
  const word = item.state === 'done' ? `<span class="${J_TONE[item.tone] || 'mu'}">${esc(item.verdict)}</span>` : item.state === 'run' && item.rounds.length > 1 ? `<span class="mu">${item.rounds.length} 周目</span>` : ''
  return `<button type="button" class="j-node ${id === cur.item.id ? 'on' : ''}" data-item="${esc(id)}" aria-pressed="${id === cur.item.id}">
    <span class="t">${item.state === 'run' ? '<span class="pulse"></span>' : ''}<span class="n">${esc(item.label)}</span><span class="w">${word}</span></span>${jBar(item)}<span class="s">${itemNote(item)}</span></button>`
}
const jJoin = (text) => `<div class="j-join"><span aria-hidden="true">↓</span>${esc(text)}</div>`
function treeHtml(nodes, cur) {
  return nodes.map((n) => n.item ? itemButton(n.item, cur) : n.join ? jJoin(n.join)
    : n.par ? `<div class="j-par">${n.par.map((x) => `<div class="j-lane">${treeHtml([x], cur)}</div>`).join('')}</div>`
    : `<div class="j-group"><div class="g">${esc(n.group)}</div>${treeHtml(n.seq, cur)}</div>`).join('')
}
/** 中に項目を持たない工程（タスクが 1 つの実装・統合・受入・承認）は、その周回で動いたものを順に並べる */
function logNodes(cur) {
  const logs = cur.item.rounds.length ? cur.round.logs : []
  return logs.map((l) => `<button type="button" class="j-node ${cur.log?.key === l.key ? 'on' : ''}" data-log="${esc(l.key)}" aria-pressed="${cur.log?.key === l.key}">
    <span class="t">${l.live ? '<span class="pulse"></span>' : ''}<span class="n">${esc(l.label)}</span></span></button>`).join(jJoin(''))
}
function flowHtml(job, cur) {
  const rows = flow.stages.map((id, i) => {
    const item = flow.items[id]
    const open = cur.item.stage === id
    const inner = !open ? '' : item.tree ? treeHtml(item.tree, cur) : logNodes(cur)
    return `<li><div class="j-rail"><span class="num ${item.state}">${i + 1}</span><span class="line"></span></div><div class="j-st">
      <button type="button" class="j-stage ${cur.item.id === id ? 'on' : ''}" data-item="${id}" aria-pressed="${cur.item.id === id}" aria-expanded="${open}">
        <span class="t"><span class="mu" aria-hidden="true">${open ? '▾' : '▸'}</span><b>${esc(item.label)}</b>${item.state === 'run' ? '<span class="pulse"></span>' : ''}<span class="s">${itemNote(item, true)}</span></span>${jBar(item)}</button>
      ${inner ? `<div class="j-in">${inner}</div>` : ''}</div></li>`
  })
  const review = job.stage === 'human-review' ? '<span class="you">あなたの番</span>' : job.stage === 'done' ? '済み'
    : flow.forecast.left != null ? `${jClock(flow.now + flow.forecast.left, flow.now)} ごろ` : '待ち'
  if (job.stage !== 'abandoned') rows.push(`<li><div class="j-rail"><span class="num ${job.stage === 'done' ? 'done' : job.stage === 'human-review' ? 'run' : ''}">${rows.length + 1}</span></div><div class="j-st"><div class="j-stage plain"><span class="t"><b>PR レビュー</b><span class="s">${review}</span></span></div></div></li>`)
  return `<h2>流れ</h2><ol>${rows.join('')}</ol>`
}

// ---- 中央: 計画と実績・ログ・報告 ----
function roundsHtml(cur) {
  const { item, round } = cur
  if (item.rounds.length < 2) return ''
  const many = item.rounds.length > 3
  return `<div class="j-rounds ${many ? 'many' : ''}" role="group" aria-label="周回">${item.rounds.map((r) => `<button type="button" data-round="${r.n}" class="${r.n === round.n ? 'on' : ''}" aria-pressed="${r.n === round.n}"
    title="${esc(r.cause)}"><b>${many ? r.n : `${r.n} 周目`}</b><span>${jDur(r.sec)}</span></button>`).join('')}</div>`
}
function rowsHtml(r) {
  if (!r.rows.length) return ''
  const mark = (x) => ({ done: '●', wait: '○', run: '◐', blocked: '!' })[x.state] || ''
  const row = (x) => `<div class="j-row ${x.total ? 'total' : ''}" ${x.item ? `data-item="${esc(x.item)}" role="button" tabindex="0"` : ''}>
    <span>${r.head === 'チェックポイント' ? `<span class="mk ${x.state}">${mark(x)}</span> ` : ''}${esc(x.n)}</span><span class="v mu">${jDur(x.plan)}</span>
    <span class="v">${x.state === 'carried' ? '<span class="mu">引き継ぎ</span>' : x.state === 'run' ? `${jDur(x.sec)}…` : x.sec == null && x.state === 'none' ? '<span class="mu" title="記録が残っていない">記録なし</span>' : jDur(x.sec)}</span>
    <span class="v">${x.sec != null && x.plan == null && r.n > 1 && x.state === 'done' ? '<span class="mu">計画外</span>' : jSign(x.diff)}</span></div>`
  return `<div class="j-table"><div class="j-row h"><span>${esc(r.head)}</span><span class="v">計画</span><span class="v">実績</span><span class="v">差</span></div>${r.rows.map(row).join('')}</div>`
}
function partsHtml(r) {
  if (!r.parts.length) return ''
  return `<div class="j-table parts"><div class="j-row h"><span>${esc(r.parts_head)}</span><span>結果</span><span class="v">実績</span></div>${r.parts.map((p) => `<div class="j-row" ${p.item ? `data-item="${esc(p.item)}" role="button" tabindex="0"` : ''}>
    <span>${esc(p.n)}</span><span class="${J_TONE[p.tone] || 'mu'}">${esc(p.state === 'run' ? '実行中' : p.result)}</span><span class="v">${jDur(p.sec)}</span></div>`).join('')}</div>`
}
const LOG_MARK = { cmd: '$', out: '', say: '#', file: '+', read: '·' }
function logHtml(cur) {
  if (!cur.log) return ''
  const rows = logRows?.key === logKey(cur) ? logRows : null
  const body = !rows ? '<div class="mu">読み込んでいる…</div>'
    : rows.lines.length ? rows.lines.map((l) => `<div class="ln ${l.kind}"><span class="at">${l.at ? jSec(l.at) : ''}</span><span class="mk">${LOG_MARK[l.kind] ?? ''}</span><span class="tx">${esc(l.text)}</span></div>`).join('')
    : `<div class="mu">${rows.gone ? '記録が消えていて出せない（Claude Code が古い記録を消した）' : 'まだ何も出ていない'}</div>`
  return `<div class="j-logbox"><div class="lh">${cur.log.live ? '<span class="pulse"></span>' : ''}<b>${esc(cur.log.label)}のログ</b><button type="button" class="btn" data-log="">閉じる</button></div><div class="j-log" id="j-log">${body}</div></div>`
}
function mainHtml(cur) {
  if (cur.doc) return `<div class="j-mh"><button type="button" class="btn" data-doc="">← 戻る</button><span class="mono mu">${esc(cur.doc)}</span></div><div class="md" id="j-doc"></div>`
  const { item, round: r } = cur
  const away = flow.running.length && !flow.running.includes(item.id) && !flow.running.some((i) => flow.items[i].stage === item.id)
  const back = away ? `<button type="button" class="j-now" data-now><span class="pulse"></span>いま: ${esc(flow.running.map((i) => flow.items[i].label).join('・'))} が実行中 — 見る →</button>` : ''
  if (item === NO_ITEM) return `${back}<p class="mu">左の流れから工程を選ぶと、計画と実績・ログ・報告が出る</p>`
  if (!r) return `${back}<div class="j-mh"><h2>${esc(item.label)}</h2></div><p class="mu">まだ始まっていない${item.plan ? `。計画は ${jMin(item.plan)}` : ''}</p>`
  const span = `${jClock(r.start)} から${r.end ? ` ${jClock(r.end, r.start)} まで` : ''}`
  const block = (head, body) => `<div class="j-b"><div class="mu">${esc(head)}</div>${body}</div>`
  const points = r.points.length ? block(r.points_head || (r.n > 1 && item.id.startsWith('task:') ? '直したもの' : 'まとめ'), `<ul>${r.points.map((p) => `<li>${esc(p)}</li>`).join('')}</ul>`) : ''
  const links = [...r.logs.filter((l) => l.key !== cur.log?.key).map((l) => `<button type="button" class="btn" data-log="${esc(l.key)}">${esc(l.label)}のログを見る →</button>`),
    ...r.files.map((f) => `<button type="button" class="btn" data-doc="${esc(f.path)}">${esc(f.label)}を読む →</button>`)]
  return `${back}<div class="j-mh"><h2>${esc(item.label)}</h2><span class="mu">${esc(item.sub ? `${item.sub} · ` : '')}${span}</span></div>
    ${roundsHtml(cur)}${item.note ? `<p class="mu">${esc(item.note)}</p>` : ''}
    ${r.cause ? block('やり直したきっかけ', `<div>${esc(r.cause)}</div>`) : ''}
    ${rowsHtml(r)}${r.why.length ? `<p>${item.diff > 0 || r.blocked ? '遅れの理由: ' : ''}${esc(r.why.join('。'))}</p>` : ''}
    ${partsHtml(r)}${logHtml(cur)}${points}
    ${links.length ? `<div class="j-links">${links.join('')}</div>` : ''}`
}
const logKey = (cur) => `${cur.item.id}|${cur.round?.n}|${cur.log?.key}`
async function loadLog() {
  if (!flow || !openJobId) return
  const cur = current()
  if (cur.doc) return loadDoc(cur.doc)
  if (!cur.log) return
  const key = logKey(cur)
  if (logRows?.key === key && !logRows.live && !cur.log.live) return
  const q = new URLSearchParams({ job: openJobId, item: cur.item.id, round: cur.round.n, key: cur.log.key })
  const res = await fetch(`/api/flow-log?${q}`, { cache: 'no-store' }).catch(() => null)
  if (!res?.ok || !flow || logKey(current()) !== key) return
  logRows = { key, ...(await res.json()) }
  renderJob()
}
async function loadDoc(path) {
  const id = openJobId
  const res = await fetch(`/api/file?job=${encodeURIComponent(id)}&path=${encodeURIComponent(path)}`, { cache: 'no-store' }).catch(() => null)
  const text = res ? await res.text() : '読めない'
  if (openJobId !== id || sel?.doc !== path || !$('j-doc')) return
  const html = /(^|\/)acceptance\/round-\d+\/result\.md$/.test(path) ? acceptanceView(text) : /\.md$/.test(path) ? markdown(text) : `<pre><code>${esc(text)}</code></pre>`
  if ($('j-doc').dataset.src !== text) { $('j-doc').dataset.src = text; $('j-doc').innerHTML = html }
}

// ---- 上: いつ終わるか（計画と見込み・実績） ----
function sumHtml(job) {
  const f = flow.forecast
  if (!f.start) return '<div class="big">まだ始まっていない</div>'
  const over = job.stage === 'done' || job.stage === 'human-review' || job.stage === 'abandoned'
  const total = over ? f.sec : f.left != null ? f.sec + f.left : null
  const diff = f.plan && total != null ? jDiff(total - f.plan) : ''
  const again = flow.items.building.rounds.some((r) => /^PR レビュー|^あなたの指摘/.test(r.cause))
  const big = over ? `${again ? '動いた時間は' : 'PR レビューまで'} ${jLong(f.sec)}` : f.paused ? '<span class="stop">答え待ち</span>'
    : f.left != null ? `あなたの番は ${jClock(flow.now + f.left, flow.now)} ごろ` : `${jLong(f.sec)} 経過`
  const tip = over ? 'エージェントとテストが動いた時間。人の答えとレビューを待った時間は入れない' : 'レビューで戻らなかった場合の見込み。約半分の job は 1 回以上戻る'
  const times = [`${jClock(f.start, flow.now)} 開始`, f.plan ? `計画 ${jDur(f.plan)}${f.late ? '（推定）' : ''}` : '計画なし（似た記録が少ない）', over ? `実績 ${jDur(f.sec)}` : `経過 ${jDur(f.sec)}`, f.waited >= 60 ? `答え待ち ${jDur(f.waited)}` : '']
  return `<div class="top"><div class="big" title="${tip}">${big} <span class="diff">${diff}</span></div>
    <div class="r"><span class="mu" ${f.late ? 'title="この job が始まったときの計画は残っていないので、それより前の記録から計算した"' : ''}>${times.filter(Boolean).join(' · ')}</span>
    <button type="button" class="btn" data-plan aria-expanded="${planOpen}"><span class="mu">${planOpen ? '▾' : '▸'}</span> 工程ごとの計画と実績</button></div></div>${planOpen ? planHtml(f) : ''}`
}
function planHtml(f) {
  const cols = flow.stages.map((s) => { const i = flow.items[s], r = i.rounds[0]; return { n: i.label, plan: i.plan, sec: r ? r.sec - r.waited : null, open: r && !r.end } })
  const again = f.sec - cols.reduce((s, c) => s + (c.sec || 0), 0)
  if (again >= 1) cols.push({ n: '戻り（2 周目から）', plan: null, sec: again, again: true })
  const max = Math.max(f.plan || 0, f.sec, 1)
  const bar = (key) => cols.filter((c) => c[key]).map((c) => `<span class="${key} ${c.again ? 'again' : ''}" style="width:${100 * c[key] / max}%" title="${esc(c.n)} ${jDur(c[key])}">${c[key] / max > 0.07 ? esc(c.n) : ''}</span>`).join('')
  const line = (label, get) => `<tr><td>${label}</td>${cols.map((c) => `<td class="v">${get(c)}</td>`).join('')}`
  return `<div class="j-plan"><div class="pb"><span class="mu">計画</span><div>${bar('plan')}</div><span class="v">${jDur(f.plan)}</span></div>
    <div class="pb"><span class="mu">実績</span><div>${bar('sec')}</div><span class="v">${jDur(f.sec)}</span></div>
    <div class="tw"><table><thead><tr><th></th>${cols.map((c) => `<th>${esc(c.n)}</th>`).join('')}<th>合計</th></tr></thead><tbody>
    ${line('計画', (c) => jDur(c.plan))}<td class="v">${jDur(f.plan)}</td></tr>
    ${line('実績', (c) => jDur(c.sec))}<td class="v">${jDur(f.sec)}</td></tr>
    ${line('差', (c) => jSign(c.open || c.sec == null ? null : c.again ? c.sec : c.plan ? c.sec - c.plan : null))}<td class="v">${jSign(f.plan && f.end && f.left == null ? f.sec - f.plan : null)}</td></tr></tbody></table></div></div>`
}

// ---- 右: あなたの判断・遅れの内訳か要点 ----
function sideHtml(job) {
  const over = job.stage === 'done' || job.stage === 'abandoned'
  const open = over ? [] : job.questions.filter((q) => q.status === 'OPEN' && !q.reply)
  const at = (iso) => iso ? jClock(Date.parse(iso) / 1000, flow.now) : ''
  const links = prRows(job) + (job.review_ok ? stepRows(job) : '')
  let turn
  if (job.stage === 'done') turn = `<div class="good">済み${job.ended ? `（${at(job.ended)}）` : ''}</div>`
  else if (job.stage === 'abandoned') turn = '<div class="mu">取りやめ</div>'
  else if (job.stage === 'needs-human') turn = `<div class="stop">判断待ち</div><p>${esc(job.needs_human?.reason || '')}</p><p class="mu">設計セッションで job feedback / job resolve</p>`
  else if (job.review_fix?.phase === 'take') turn = '<div>「直す」の投稿を反映待ち</div>'
  else if (job.review_ok) turn = `<div class="good">レビュー OK</div><p class="mu">次: ${esc(job.review_ok.label)}</p>`
  else if (job.stage === 'human-review') turn = `<div class="you">${job.tasks.some((t) => t.review_turn) || !job.tasks.some(prLink) ? 'PR をレビューする' : '投稿済み'}</div>`
  else if (open.length) turn = `<div class="you">問い ${open.length} 件に答える（上）</div>`
  else turn = '<div class="good">今は無し</div>'
  const stall = job.stall ? `<div class="j-stall"><b class="${job.stall.state === 'stalled' ? 'stop' : 'mu'}">${job.stall.state === 'stalled' ? '止まっている' : '動いているか不明'}</b><p>${esc(job.stall.reason)}</p><p>→ ${esc(job.stall.next)}</p></div>` : ''
  const kv = (k, v) => `<div class="kv"><div class="mu">${esc(k)}</div><div>${v}</div></div>`
  let info
  if (over || job.stage === 'human-review') {
    info = flow.delays.length ? `<h2>遅れの内訳</h2>${flow.delays.map((d) => kv(d.n, jDur(d.sec))).join('')}` : ''
  } else {
    const b = flow.items.building.rounds
    const cause = b.length && b[b.length - 1].cause
    const stops = Object.values(flow.items).filter((i) => i.id.startsWith('task:')).flatMap((i) => i.rounds.flatMap((r) => r.why.length ? [`${i.label}: ${r.why.join('。')}`] : []))
    const left = flow.stages.filter((s) => flow.items[s].state !== 'done' || flow.stages.indexOf(s) > flow.stages.indexOf(job.stage)).map((s) => flow.items[s].label)
    info = `<h2>要点</h2>${kv('きっかけ', esc(cause || '最初の実装'))}${stops.length ? kv('途中で止まったこと', stops.map(esc).join('<br>')) : ''}${left.length ? kv('残っている工程', esc(left.join('・'))) : ''}`
  }
  return `<h2>あなたの判断</h2>${turn}${stall}${links}${info}`
}

function headHtml(job) {
  const tickets = (job.tickets || []).map((t) => t.url ? `<a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.ticket)} ↗</a>` : esc(t.ticket))
  const tags = [job.practice ? '練習' : '', job.light ? '軽い道' : '', job.kind && job.kind !== 'feature' ? job.kind : ''].filter(Boolean)
  return `<div><div class="crumb"><a href="#" data-close-job>← ボード</a> / ${labelTag(job.id)}${copyName(job.id)}${tags.length ? `（${esc(tags.join('・'))}）` : ''}</div><h1>${esc(job.title)}</h1></div><div class="links">${tickets.join('')}</div>`
}

function renderJob() {
  const job = jobs.find((j) => j.id === openJobId)
  if (!job || !flow) return
  const cur = current()
  const box = $('j-log')
  const same = box && box.dataset.key === logKey(cur)
  const top = same ? box.scrollTop : null
  const stick = !same || box.scrollHeight - box.scrollTop - box.clientHeight < 40
  jSet('j-head', headHtml(job))
  jSet('j-sum', sumHtml(job))
  jSet('j-flow', flowHtml(job, cur))
  if (jSet('j-main', mainHtml(cur)) && $('j-log')) {
    $('j-log').dataset.key = logKey(cur)
    $('j-log').scrollTop = stick ? $('j-log').scrollHeight : top
  }
  jSet('j-side', sideHtml(job))
}

$('job').addEventListener('click', (e) => {
  if (!flow) return
  const el = e.target.closest('[data-item], [data-round], [data-log], [data-doc], [data-now], [data-plan], [data-close-job]')
  if (!el) return
  const d = el.dataset
  if ('closeJob' in d) { e.preventDefault(); return closeJob() }
  if ('plan' in d) { planOpen = !planOpen; return renderJob() }
  if ('now' in d) { sel = null; logRows = null; renderJob(); return loadLog() }
  // 選んでいるものをもう一度押したら外す（工程の中の項目は、その工程に戻る）。報告を読んでいるときは、外さずに工程の内容へ戻る
  const again = !sel?.doc && el.matches('.j-stage.on, .j-node.on')
  if ('item' in d && again) return flow.items[d.item].stage === d.item ? unpick() : pick({ item: flow.items[d.item].stage, round: undefined, log: undefined })
  if ('item' in d) return pick({ item: d.item, round: undefined, log: undefined })
  if ('round' in d) return pick({ round: Number(d.round), log: undefined })
  if ('log' in d) return pick({ log: again ? null : d.log || null })
  if ('doc' in d) return pick({ doc: d.doc || null })
})
$('job').addEventListener('keydown', (e) => {
  const el = e.target.closest('.j-row[data-item]')
  if (el && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); el.click() }
})
window.addEventListener('hashchange', routeJob)
routeJob()
