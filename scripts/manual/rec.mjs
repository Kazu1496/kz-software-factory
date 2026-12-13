// 画面の録画（manual.mjs の --video 用）。ffmpeg を使わずに webm を作る。
// CDP の screencast でフレーム（jpeg）を集め、別のページの MediaRecorder で webm に書き出す。
// 手順の見出しを「章」（marks）として時刻つきで残し、manual.html の章送りに使う。
import { writeFileSync } from "node:fs";

export class Rec {
  constructor(page, { width, height }) {
    this.page = page;
    this.width = width;
    this.height = height;
    this.frames = [];
    this.marks = [];
    this.paused = 0;
    this.on = false;
  }

  async start() {
    this.cdp = await this.page.context().newCDPSession(this.page);
    this.cdp.on("Page.screencastFrame", async (f) => {
      if (this.on) {
        const t = this.now();
        const last = this.frames[this.frames.length - 1];
        // 20fps より細かいフレームは上書きして、動画を軽くする
        if (last && t - last.t < 1 / 20) last.data = f.data;
        else this.frames.push({ t, data: f.data });
      }
      try {
        await this.cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId });
      } catch {}
    });
    this.t0 = Date.now() / 1000;
    this.on = true;
    await this.cdp.send("Page.startScreencast", {
      format: "jpeg",
      quality: 85,
      maxWidth: this.width,
      maxHeight: this.height,
      everyNthFrame: 1,
    });
    await this.nudge();
  }

  now() {
    return Date.now() / 1000 - this.t0 - this.paused;
  }

  // 画面が止まっているとフレームが来ないので、目に見えない要素を一瞬出して最初のフレームを出させる
  async nudge() {
    await this.page.evaluate(() => {
      const d = document.createElement("div");
      d.style.cssText = "position:fixed;left:0;top:0;width:1px;height:1px;opacity:.01;z-index:99999";
      document.body.append(d);
      setTimeout(() => d.remove(), 120);
    });
    await this.page.waitForTimeout(300);
  }

  mark(label) {
    const t = Math.round(this.now() * 10) / 10;
    this.marks.push([t, label]);
    return t;
  }

  async stop() {
    await this.page.waitForTimeout(600);
    this.end = this.now();
    this.on = false;
    try {
      await this.cdp.send("Page.stopScreencast");
    } catch {}
    return squeeze({ frames: this.frames, marks: this.marks, end: this.end });
  }
}

// 通信待ちなどで 5 秒を超えて止まった区間を 3 秒に詰める。章の時刻も合わせてずらす
function squeeze(rec) {
  const cuts = [];
  for (let i = 1; i < rec.frames.length; i++) {
    const gap = rec.frames[i].t - rec.frames[i - 1].t;
    if (gap > 5) cuts.push([rec.frames[i - 1].t + 3, gap - 3]);
  }
  const adj = (t) => {
    let d = 0;
    for (const [at, len] of cuts) {
      if (t >= at + len) d += len;
      else if (t > at) d += t - at;
    }
    return t - d;
  };
  rec.frames.forEach((f) => (f.t = adj(f.t)));
  rec.marks = rec.marks.map(([t, l]) => [Math.round(adj(t) * 10) / 10, l]);
  rec.end = adj(rec.end);
  return rec;
}

// MediaRecorder の webm には Duration が無く、シークや長さの表示が効かないので、Segment Info に足す
function fixDuration(buf, ms) {
  const idx = buf.indexOf(Buffer.from([0x15, 0x49, 0xa9, 0x66]));
  if (idx < 0) throw new Error("webm の Segment Info が見つからない");
  const p = idx + 4;
  const first = buf[p];
  let len = 1;
  while (len <= 8 && !(first & (0x80 >> (len - 1)))) len++;
  let size = first & (0xff >> len);
  for (let i = 1; i < len; i++) size = size * 256 + buf[p + i];
  const body = buf.subarray(p + len, p + len + size);
  if (body.indexOf(Buffer.from([0x44, 0x89])) >= 0) return buf;
  const dur = Buffer.alloc(11);
  dur[0] = 0x44;
  dur[1] = 0x89;
  dur[2] = 0x88;
  dur.writeDoubleBE(ms, 3);
  const sz = Buffer.alloc(8);
  sz[0] = 0x01;
  let v = size + 11;
  for (let i = 7; i >= 1; i--) {
    sz[i] = v & 0xff;
    v = Math.floor(v / 256);
  }
  return Buffer.concat([buf.subarray(0, p), sz, body, dur, buf.subarray(p + len + size)]);
}

// 集めたフレームを、別のページの MediaRecorder で実時間どおりに再生して webm にする
export async function encode(browser, rec, out, { width, height, bitrate = 600_000 }) {
  if (rec.frames.length === 0) throw new Error("録画のフレームが 0 枚");
  const ctx = await browser.newContext({ viewport: { width: 400, height: 300 } });
  const pg = await ctx.newPage();
  await pg.goto("about:blank");
  await pg.evaluate(() => {
    window.F = [];
  });
  for (let i = 0; i < rec.frames.length; i += 40) {
    await pg.evaluate((chunk) => window.F.push(...chunk), rec.frames.slice(i, i + 40));
  }
  const b64 = await pg.evaluate(
    async ({ end, bitrate, width, height }) => {
      const c = document.createElement("canvas");
      c.width = width;
      c.height = height;
      document.body.append(c);
      const g = c.getContext("2d");
      const imgs = [];
      for (const f of window.F) {
        const r = await fetch("data:image/jpeg;base64," + f.data);
        imgs.push(await createImageBitmap(await r.blob()));
      }
      const stream = c.captureStream(25);
      const mime = MediaRecorder.isTypeSupported("video/webm;codecs=vp9") ? "video/webm;codecs=vp9" : "video/webm;codecs=vp8";
      const mr = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: bitrate });
      const chunks = [];
      mr.ondataavailable = (e) => e.data.size && chunks.push(e.data);
      const done = new Promise((r) => (mr.onstop = r));
      g.drawImage(imgs[0], 0, 0, width, height);
      mr.start(1000);
      const t0 = performance.now();
      const wait = (ms) => new Promise((r) => setTimeout(r, Math.max(0, ms)));
      let k = 0;
      // 画面が止まっている間も描き直して、フレームを出し続ける
      while (true) {
        const el = (performance.now() - t0) / 1000;
        if (el >= end) break;
        while (k + 1 < window.F.length && window.F[k + 1].t <= el) k++;
        g.drawImage(imgs[k], 0, 0, width, height);
        const next = k + 1 < window.F.length ? window.F[k + 1].t : end;
        await wait(Math.min((next - el) * 1000, 40));
      }
      mr.stop();
      await done;
      const u = new Uint8Array(await new Blob(chunks, { type: "video/webm" }).arrayBuffer());
      let s = "";
      for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
      return btoa(s);
    },
    { end: rec.end, bitrate, width, height },
  );
  await ctx.close();
  writeFileSync(out, fixDuration(Buffer.from(b64, "base64"), rec.end * 1000));
}

// 指定の時刻のフレームを jpg で保存する（動画の poster に使う）
export function poster(rec, out, at = 0.5) {
  let f = rec.frames[0];
  for (const x of rec.frames) if (x.t <= at) f = x;
  writeFileSync(out, Buffer.from(f.data, "base64"));
}
