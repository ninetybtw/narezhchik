// Кадр 9:16: рисует то же, что соберёт ffmpeg, и даёт двигать баннер и тексты мышью.
const W = 1080, H = 1920;
// Размер шрифта в ASS — высота строки, а в canvas — кегль. k переводит одно в другое, a — доля над базовой линией.
export const FONTS = {
  montserrat: { css: '800 {}px MontserratX', k: 0, a: 0, name: 'Montserrat' },
  rubik: { css: '700 {}px RubikX', k: 0, a: 0, name: 'Rubik' },
  unbounded: { css: '800 {}px UnboundedX', k: 0, a: 0, name: 'Unbounded' },
};
Object.assign(FONTS.montserrat, { k: 0.6402, a: 0.71 });
Object.assign(FONTS.rubik, { k: 0.6527, a: 0.6958 });
Object.assign(FONTS.unbounded, { k: 0.646, a: 0.8152 });
export const fontsReady = Promise.all(Object.values(FONTS).map(f => document.fonts.load(f.css.replace('{}', 40), 'Аa')));

export class Stage {
  constructor(canvas, video, { onChange, onTime, safe }) {
    Object.assign(this, { canvas, video, onChange, onTime, safe, guides: true, chunks: [], windows: [], banner: null, drag: null });
    this.ctx = canvas.getContext('2d');
    canvas.width = 540; canvas.height = 960;
    this.tiny = new OffscreenCanvas(27, 48);
    this.key = new OffscreenCanvas(8, 8);
    canvas.addEventListener('pointerdown', e => this.down(e));
    canvas.addEventListener('pointermove', e => this.move(e));
    for (const n of ['pointerup', 'pointercancel']) canvas.addEventListener(n, () => { this.drag = null; });
    canvas.addEventListener('keydown', e => this.keydown(e));
    const loop = () => {
      if (!canvas.isConnected && this.seen) return this.destroy();
      this.seen ||= canvas.isConnected;
      this.draw();
      this.raf = requestAnimationFrame(loop);
    };
    this.raf = requestAnimationFrame(loop);
  }

  destroy() { cancelAnimationFrame(this.raf); this.video.pause(); this.media?.pause?.(); }

  setClip(clip) { this.clip = clip; this.s = clip.settings; this.seek(0); }

  setBanner(b) {
    if (this.banner?.id === b?.id) return;
    this.media?.pause?.();
    this.banner = b; this.media = null;
    if (!b) return;
    if (b.kind === 'image' || b.gif) { this.media = new Image(); }
    else { this.media = document.createElement('video'); this.media.loop = true; this.media.playsInline = true; this.media.preload = 'auto'; }
    this.media.src = `/media/banner/${b.id}`;
  }

  get speed() { return this.s?.speed || 1; }
  get length() { return this.clip ? (this.clip.end - this.clip.start) / this.speed : 0; }
  get t() { return this.clip ? Math.max(0, (this.video.currentTime - this.clip.start) / this.speed) : 0; }
  seek(t) { this.video.currentTime = this.clip.start + Math.min(Math.max(0, t), this.length - 0.05) * this.speed; }
  toggle() {
    if (!this.video.paused) return this.video.pause();
    if (this.t >= this.length - 0.1) this.seek(0);
    this.video.play().catch(() => {});
  }

  box() {
    const b = this.s.banner, w = b.w * W;
    return { x: b.x * W, y: b.y * H, w, h: w * this.banner.height / this.banner.width };
  }

  draw() {
    const { ctx, video, s } = this;
    if (!s) return;
    if (!video.paused && this.clip && (video.currentTime >= this.clip.end || video.currentTime < this.clip.start - 0.3)) this.seek(0);
    video.playbackRate = this.speed;
    const t = this.t;
    const win = this.banner ? this.windows.find(([a, b]) => t >= a && t <= b) : null;
    this.sync(t, win);
    video.volume = Math.min(1, s.volume) * (win && this.banner.has_audio && s.banner.sound && s.banner.duck ? 0.2 : 1);

    ctx.setTransform(this.canvas.width / W, 0, 0, this.canvas.height / H, 0, 0);
    ctx.fillStyle = '#101613'; ctx.fillRect(0, 0, W, H);
    if (video.readyState >= 2) this.frame(ctx, video, s);
    if (this.banner) this.drawBanner(ctx, s.banner, win, t);
    if (s.captions.on) this.captions(ctx, s.captions, t);
    if (s.hook.text.trim() && (!s.hook.dur || t <= s.hook.dur)) {
      const st = s.hook, lines = this.wrap(ctx, st, st.text.trim());
      this.lines(ctx, st, lines.map(l => [[l, st.color]]));
    }
    if (this.guides) this.drawGuides(ctx);
    if (this.drag) this.snapLines(ctx);
    this.onTime?.(t);
  }

  frame(ctx, v, s) {
    const vw = v.videoWidth, vh = v.videoHeight;
    const cover = (sx, sy, sw, sh, dx, dy, dw, dh, cx) => {
      const k = Math.max(dw / sw, dh / sh), cw = dw / k, ch = dh / k;
      ctx.drawImage(v, sx + (sw - cw) * cx, sy + (sh - ch) / 2, cw, ch, dx, dy, dw, dh);
    };
    if (s.layout === 'crop') return cover(0, 0, vw, vh, 0, 0, W, H, s.crop_x);
    if (s.layout === 'split') {
      const [x, y, w, h] = s.split.face, top = Math.round(H * s.split.ratio / 2) * 2;
      cover(x * vw, y * vh, w * vw, h * vh, 0, 0, W, top, 0.5);
      return cover(0, 0, vw, vh, 0, top, W, H - top, s.crop_x);
    }
    const tc = this.tiny.getContext('2d'), k = Math.max(27 / vw, 48 / vh);
    tc.drawImage(v, (27 - vw * k) / 2, (48 - vh * k) / 2, vw * k, vh * k);
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(this.tiny, 0, 0, W, H);
    ctx.fillStyle = 'rgba(0,0,0,.22)'; ctx.fillRect(0, 0, W, H);
    const fit = Math.min(W / vw, H / vh) * s.zoom, fw = vw * fit, fh = vh * fit;
    ctx.drawImage(v, fw > W ? (W - fw) * s.crop_x : (W - fw) / 2, (H - fh) / 2, fw, fh);
  }

  sync(t, win) {
    const m = this.media;
    if (!(m instanceof HTMLVideoElement) || !m.duration) return;
    if (!win) { if (!m.paused) m.pause(); return; }
    const want = (t - win[0]) % m.duration;
    m.volume = this.s.banner.sound ? Math.min(1, this.s.banner.volume) : 0;
    if (this.video.paused) { m.pause(); if (Math.abs(m.currentTime - want) > 0.08 && !m.seeking) m.currentTime = want; }
    else {
      if (Math.abs(m.currentTime - want) > 0.4 && !m.seeking) m.currentTime = want;
      if (m.paused) m.play().catch(() => {});
    }
  }

  drawBanner(ctx, b, win, t) {
    const m = this.media, r = this.box();
    const ready = m instanceof HTMLVideoElement ? m.readyState >= 2 : m.complete && m.naturalWidth;
    // вне показа баннер полупрозрачный: видно, где он встанет, но ясно, что сейчас его нет
    if (win || this.video.paused) {
      ctx.save();
      ctx.globalAlpha = b.opacity * (win ? 1 : 0.28);
      if (ready) ctx.drawImage(b.chroma ? this.keyed(m, b.chroma_color) : m, r.x, r.y, r.w, r.h);
      ctx.restore();
    }
    if (this.video.paused || this.drag) {
      ctx.strokeStyle = '#00c060'; ctx.lineWidth = 4; ctx.setLineDash(win ? [] : [14, 10]);
      ctx.strokeRect(r.x, r.y, r.w, r.h); ctx.setLineDash([]);
      ctx.fillStyle = '#fff'; ctx.lineWidth = 5;
      ctx.beginPath(); ctx.arc(Math.min(r.x + r.w, W - 16), Math.min(r.y + r.h, H - 16), 17, 0, 7); ctx.fill(); ctx.stroke();
    }
  }

  keyed(m, color) {
    const mw = m.videoWidth || m.naturalWidth, mh = m.videoHeight || m.naturalHeight, k = Math.min(1, 320 / mw);
    const c = this.key; c.width = Math.round(mw * k); c.height = Math.round(mh * k);
    const x = c.getContext('2d', { willReadFrequently: true });
    x.drawImage(m, 0, 0, c.width, c.height);
    const d = x.getImageData(0, 0, c.width, c.height), p = d.data;
    const n = parseInt(color.slice(1), 16), uv = (r, g, b) => [-.169 * r - .331 * g + .5 * b, .5 * r - .419 * g - .081 * b];
    const [u0, v0] = uv(n >> 16, n >> 8 & 255, n & 255);
    for (let i = 0; i < p.length; i += 4) {
      const [u, v] = uv(p[i], p[i + 1], p[i + 2]);
      const dist = Math.hypot(u - u0, v - v0) / 360;
      p[i + 3] = Math.max(0, Math.min(1, (dist - 0.14) / 0.06)) * 255;
    }
    x.putImageData(d, 0, 0);
    return c;
  }

  font(ctx, st) { const f = FONTS[st.font] || FONTS.montserrat; ctx.font = f.css.replace('{}', st.size * f.k); return f; }

  // Тот же перенос, что в libass: сначала жадно, потом выравниваем соседние строки по длине.
  wrap(ctx, st, text) {
    this.font(ctx, st);
    const w = a => ctx.measureText(a.join(' ')).width, out = [];
    for (const par of text.split('\n')) {
      const rows = [[]];
      for (const word of par.split(/\s+/).filter(Boolean)) {
        const cur = rows.at(-1);
        if (cur.length && w([...cur, word]) > 960) rows.push([word]); else cur.push(word);
      }
      for (let moved = true; moved;) {
        moved = false;
        for (let i = 0; i + 1 < rows.length; i++) {
          const a = rows[i], b = rows[i + 1];
          if (a.length < 2) continue;
          const a2 = a.slice(0, -1), b2 = [a.at(-1), ...b];
          if (w(b2) <= 960 && Math.abs(w(a2) - w(b2)) < Math.abs(w(a) - w(b))) { rows[i] = a2; rows[i + 1] = b2; moved = true; }
        }
      }
      out.push(...rows.map(r => r.join(' ')));
    }
    return out;
  }

  lines(ctx, st, rows) {
    const f = this.font(ctx, st), o = Math.max(st.style === 'box' ? 8 : 4, Math.floor(st.size / (st.style === 'box' ? 5 : 11)));
    const top = st.y * H - rows.length * st.size / 2;
    ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic'; ctx.lineJoin = 'round';
    const placed = rows.map((r, i) => {
      const w = ctx.measureText(r.map(p => p[0]).join('')).width;
      return { r, w, x: (W - w) / 2, y: top + i * st.size };
    });
    if (st.style === 'box') { ctx.fillStyle = st.box_color; for (const p of placed) ctx.fillRect(p.x - o, p.y - o, p.w + 2 * o, st.size + 2 * o); }
    for (const p of placed) {
      const base = p.y + st.size * f.a, all = p.r.map(q => q[0]).join('');
      if (st.style !== 'box') { ctx.strokeStyle = '#000'; ctx.lineWidth = o * 2; ctx.strokeText(all, p.x, base); }
      let x = p.x;
      for (const [text, color] of p.r) { ctx.fillStyle = color; ctx.fillText(text, x, base); x += ctx.measureText(text).width; }
    }
    this.textBox ||= {};
    this.textBox[st === this.s.hook ? 'hook' : 'captions'] = [top - o, top + rows.length * st.size + o];
  }

  captions(ctx, st, t) {
    const src = this.clip.start + t * this.speed;
    const list = this.chunks.filter(c => c.text);
    let i = list.findIndex((c, k) => src >= c.s && src < (list[k + 1] && list[k + 1].s - c.e < 0.35 * this.speed ? list[k + 1].s : c.e));
    let c = list[i];
    if (!c && this.video.paused) c = { words: [{ s: 0, w: 'Субтитры' }, { s: 1e9, w: 'здесь' }], text: 'x' }; // образец на паузе
    if (!c) return;
    const now = c.words.findLastIndex((w, k) => k === 0 || src >= w.s);
    const up = x => st.upper ? x.toUpperCase() : x;
    const text = c.words.map(w => up(w.w)).join(' ');
    const rows = this.wrap(ctx, st, text);
    let k = 0;
    this.lines(ctx, st, rows.map(r => r.split(' ').map((w, j, a) => [w + (j < a.length - 1 ? ' ' : ''), st.style === 'karaoke' && k++ === now ? st.accent : st.color])));
  }

  drawGuides(ctx) {
    ctx.save();
    ctx.fillStyle = 'rgba(255,80,60,.16)';
    const [a, b, r] = this.safe;
    ctx.fillRect(0, 0, W, a * H); ctx.fillRect(0, H * (1 - b), W, b * H);
    ctx.fillRect(W * (1 - r), H * 0.42, r * W, H * (0.58 - b));
    ctx.restore();
  }

  snapLines(ctx) {
    if (!this.drag.snapped) return;
    ctx.strokeStyle = '#00c060'; ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(W / 2, 0); ctx.lineTo(W / 2, H); ctx.stroke();
  }

  pos(e) { const r = this.canvas.getBoundingClientRect(); return [(e.clientX - r.left) / r.width * W, (e.clientY - r.top) / r.height * H]; }

  hit(x, y) {
    const s = this.s;
    if (!s) return null;
    if (this.banner) {
      const r = this.box();
      if (Math.hypot(x - Math.min(r.x + r.w, W - 16), y - Math.min(r.y + r.h, H - 16)) < 48) return 'size';
    }
    for (const k of ['hook', 'captions']) {
      const b = this.textBox?.[k], on = k === 'hook' ? s.hook.text.trim() : s.captions.on;
      if (on && b && y > b[0] && y < b[1] && x > 100 && x < 980) return k;
    }
    if (this.banner) { const r = this.box(); if (x > r.x && x < r.x + r.w && y > r.y && y < r.y + r.h) return 'move'; }
    return null;
  }

  down(e) {
    if (this.locked) return;
    const [x, y] = this.pos(e), kind = this.hit(x, y);
    if (!kind) return this.toggle();
    this.video.pause();
    this.canvas.setPointerCapture(e.pointerId);
    const o = kind === 'hook' || kind === 'captions' ? this.s[kind] : this.s.banner;
    this.drag = { kind, x, y, ox: o.x, oy: o.y, ow: o.w };
  }

  move(e) {
    const [x, y] = this.pos(e), d = this.drag;
    if (!d) { const k = this.locked ? null : this.hit(x, y); this.canvas.style.cursor = { size: 'nwse-resize', move: 'move', hook: 'ns-resize', captions: 'ns-resize' }[k] || 'pointer'; return; }
    const b = this.s.banner, r = v => Math.round(v * 1000) / 1000;
    if (d.kind === 'size') b.w = r(Math.min(1.2, Math.max(0.1, d.ow + (x - d.x) / W)));
    else if (d.kind === 'move') {
      let nx = d.ox + (x - d.x) / W;
      d.snapped = Math.abs(nx + b.w / 2 - 0.5) < 0.02;
      if (d.snapped) nx = 0.5 - b.w / 2;
      b.x = r(nx); b.y = r(Math.min(0.98, Math.max(-0.1, d.oy + (y - d.y) / H)));
    } else this.s[d.kind].y = r(Math.min(0.96, Math.max(0.04, d.oy + (y - d.y) / H)));
    this.onChange(d.kind);
  }

  keydown(e) {
    if (e.key === ' ') { e.preventDefault(); return this.toggle(); }
    const step = { ArrowLeft: ['x', -1], ArrowRight: ['x', 1], ArrowUp: ['y', -1], ArrowDown: ['y', 1] }[e.key];
    if (!step || !this.banner || this.locked) return;
    e.preventDefault();
    const b = this.s.banner;
    b[step[0]] = Math.round((b[step[0]] + step[1] * (e.shiftKey ? 0.05 : 0.005)) * 1000) / 1000;
    this.onChange('move');
  }
}
