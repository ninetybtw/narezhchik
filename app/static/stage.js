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

const s2 = st => st.s.music.beat && st.song ? st.beatCfg : st.punchCfg;
const mask = w => w.replace(/^([^\p{L}\p{N}_]*)(.*?)([^\p{L}\p{N}_]*)$/su, (_, a, c, b) => a + ((c = [...c]).length > 2 ? c[0] + '*'.repeat(c.length - 2) + c.at(-1) : '**') + b);

export class Stage {
  constructor(canvas, video, { onChange, onTime, safe, styles, key }) {
    Object.assign(this, { canvas, video, onChange, onTime, safe, styles, key, guides: true, chunks: [], windows: [], pause: null, overlays: [], punches: [], punchCfg: null, beatCfg: null, song: null, audio: null,
      banner: null, fon: null, drag: null, playing: false, now: 0 });
    this.ctx = canvas.getContext('2d');
    canvas.width = 540; canvas.height = 960;
    this.tiny = new OffscreenCanvas(27, 48);
    this.small = new OffscreenCanvas(54, 96);
    this.keybox = new OffscreenCanvas(8, 8);
    this.flat = new OffscreenCanvas(8, 8);
    canvas.addEventListener('pointerdown', e => this.down(e));
    canvas.addEventListener('pointermove', e => this.move(e));
    for (const n of ['pointerup', 'pointercancel']) canvas.addEventListener(n, () => { this.drag = null; });
    canvas.addEventListener('keydown', e => this.keydown(e));
    let last = performance.now();
    const loop = at => {
      if (!canvas.isConnected && this.seen) return this.destroy();
      this.seen ||= canvas.isConnected;
      this.tick(Math.min(0.1, (at - last) / 1000)); last = at;
      this.draw();
      this.raf = requestAnimationFrame(loop);
    };
    this.raf = requestAnimationFrame(loop);
  }

  destroy() { cancelAnimationFrame(this.raf); this.playing = false; this.video.pause(); this.media?.pause?.(); this.fonVideo?.pause(); this.audio?.pause(); }

  setClip(clip) { this.clip = clip; this.s = clip.settings; this.stop(); this.seek(0); }

  setBanner(b) {
    if (this.banner?.id === b?.id) return;
    this.media?.pause?.();
    this.banner = b; this.media = null;
    if (!b) return;
    if (b.kind === 'image' || b.gif) { this.media = new Image(); }
    else { this.media = document.createElement('video'); this.media.loop = true; this.media.playsInline = true; this.media.preload = 'auto'; }
    this.media.src = `/media/banner/${b.id}`;
  }

  setFon(f) {
    if (this.fon?.id === f?.id) return;
    this.fonVideo?.pause();
    this.fon = f; this.fonVideo = null;
    if (!f) return;
    this.fonVideo = Object.assign(document.createElement('video'), { muted: true, loop: true, playsInline: true, preload: 'auto', src: `/media/fon/${f.id}` });
  }

  setSong(m) {
    if (this.song?.id === m?.id) return;
    this.audio?.pause();
    this.song = m; this.audio = m ? Object.assign(new Audio(`/media/music/${m.id}`), { preload: 'auto' }) : null;
  }

  // ---------- время ролика: из-за баннера-паузы оно не совпадает со временем видео ----------
  get speed() { return this.s?.speed || 1; }
  get base() { return this.clip ? (this.clip.end - this.clip.start) / this.speed : 0; }
  get length() { return this.base + (this.pause ? this.pause[1] : 0); }
  get t() { return this.now; }
  get held() { return !!this.pause && this.now >= this.pause[0] && this.now < this.pause[0] + this.pause[1]; }
  toBase(t) { const p = this.pause; return !p || t <= p[0] ? t : Math.max(p[0], t - p[1]); }
  setTiming(windows, pause) {
    const b = this.toBase(this.now), was = this.held;
    this.windows = windows; this.pause = pause;
    if (!was) this.now = pause && b > pause[0] ? b + pause[1] : b;
  }
  seek(t) {
    this.now = Math.min(Math.max(0, t), Math.max(0, this.length - 0.05));
    this.video.currentTime = this.clip.start + this.toBase(this.now) * this.speed;
    if (this.held) this.video.pause(); else if (this.playing) this.video.play().catch(() => {});
  }
  seekSource(src) { const b = (src - this.clip.start) / this.speed; this.seek(this.pause && b > this.pause[0] ? b + this.pause[1] : b); }
  stop() { this.playing = false; this.video.pause(); }
  toggle() {
    if (!this.clip) return;
    if (this.playing) return this.stop();
    this.playing = true;
    if (this.now >= this.length - 0.1) this.seek(0);
    if (!this.held) this.video.play().catch(() => { this.playing = false; });
  }

  tick(dt) {
    const { video, clip, pause } = this;
    if (!clip || !this.playing || video.seeking) return;
    if (this.held) {
      this.now += dt;
      if (this.now < pause[0] + pause[1]) return;
      this.now = pause[0] + pause[1];
      video.play().catch(() => {});
      return;
    }
    if (video.currentTime >= clip.end - 0.02 || video.ended) return this.seek(0);
    const b = Math.max(0, (video.currentTime - clip.start) / this.speed), after = pause && this.now >= pause[0] + pause[1];
    if (pause && !after && b >= pause[0]) { video.pause(); this.now = pause[0]; return; }
    this.now = after ? Math.max(pause[0] + pause[1], b + pause[1]) : b;
  }

  box() {
    const b = this.s.banner, w = b.w * W;
    return { x: b.x * W, y: b.y * H, w, h: w * this.banner.height / this.banner.width };
  }

  draw() {
    const { ctx, video, s } = this;
    if (!s) return;
    video.playbackRate = this.speed;
    const t = this.now, held = this.held;
    const win = this.banner ? this.windows.find(([a, b]) => t >= a && t < b) : null;
    this.sync(t, win);
    const m = s.music, loudBan = win && this.banner.has_audio && s.banner.sound;
    if (this.audio && this.audio.duration) {
      this.audio.volume = Math.min(1, m.volume) * (loudBan ? 0.15 : 1) * Math.min(1, Math.max(0, this.length - t) / 1.2);
      this.follow(this.audio, (m.start + t) % this.audio.duration, this.playing);
    }
    video.volume = this.audio && m.only ? 0 : Math.min(1, s.volume) * (win && this.banner.has_audio && s.banner.sound && s.banner.duck ? 0.2 : 1);

    ctx.setTransform(this.canvas.width / W, 0, 0, this.canvas.height / H, 0, 0);
    ctx.fillStyle = '#0b0b10'; ctx.fillRect(0, 0, W, H);
    if (video.readyState >= 2) {
      const z = ['split', 'fon'].includes(s.layout) ? 1 : this.zoom();
      ctx.save(); ctx.translate(W / 2, H / 2); ctx.scale(z, z); ctx.translate(-W / 2, -H / 2); this.frame(ctx, this.source(s.ads), s); ctx.restore();
    }
    if (held) this.freeze(ctx, s.banner.stop);
    if (this.banner) this.drawBanner(ctx, s.banner, win);
    if (s.bar.on) {
      const cut = ['split', 'fon'].includes(s.layout) ? Math.round(H * (s.split.pos === 'bottom' ? 1 - s.split.ratio : s.split.ratio)) : 5;
      ctx.fillStyle = s.bar.color; ctx.fillRect(0, cut - 5, W * t / Math.max(.1, this.length), 10);
    }
    this.textBox = {};
    if (!held) {
      const src = this.clip.start + this.toBase(t) * this.speed;
      const over = this.overlays.filter(o => src >= o.s && src < o.e);
      if (this.banner && s.banner.mode === 'full') over.splice(0, over.length, ...over.filter(o => o.kind !== 'chat'));
      if (s.captions.on) this.captions(ctx, s.captions, src, !over.some(o => o.kind === 'card' || o.kind === 'question'));
      if (s.hook.text.trim() && (!s.hook.dur || this.toBase(t) <= s.hook.dur)) this.hook(ctx, s.hook);
      for (const o of over) this.overlay(ctx, o);
    }
    if (this.guides) this.drawGuides(ctx);
    if (this.drag) this.snapLines(ctx);
    this.onTime?.(t);
  }

  // Кадр записи, на котором уже закрыта чужая реклама.
  source(ads) {
    const v = this.video;
    if (!ads?.length) return v;
    const k = Math.min(1, 960 / v.videoWidth), c = this.flat, w = Math.round(v.videoWidth * k), h = Math.round(v.videoHeight * k);
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    const x = c.getContext('2d'), tc = this.small.getContext('2d');
    x.drawImage(v, 0, 0, w, h);
    for (const [ax, ay, aw, ah] of ads) {
      const tw = Math.max(2, Math.min(54, Math.round(aw * 40))), th = Math.max(2, Math.min(96, Math.round(ah * 24)));
      tc.drawImage(c, ax * w, ay * h, aw * w, ah * h, 0, 0, tw, th);
      x.drawImage(this.small, 0, 0, tw, th, ax * w, ay * h, aw * w, ah * h);
    }
    return c;
  }

  zoom() { // приближение на сильной фразе: та же кривая, что в render.punch
    if (!this.s.punch.on || !this.punchCfg) return 1;
    const { zoom, up, hold, down } = s2(this), b = this.toBase(this.now), c = x => Math.min(1, Math.max(0, x));
    return this.punches.reduce((z, t) => z + zoom * c((b - t) / up) * (1 - c((b - t - up - hold) / down)), 1);
  }

  freeze(ctx, how) {
    if (how === 'none') return;
    if (how === 'blur') {
      const tc = this.small.getContext('2d');
      tc.imageSmoothingQuality = 'high'; tc.drawImage(this.canvas, 0, 0, 54, 96);
      ctx.imageSmoothingQuality = 'high'; ctx.filter = 'blur(8px)'; ctx.drawImage(this.small, 0, 0, W, H); ctx.filter = 'none';
    }
    if (how === 'gray') { ctx.globalCompositeOperation = 'saturation'; ctx.fillStyle = '#808080'; ctx.fillRect(0, 0, W, H); ctx.globalCompositeOperation = 'source-over'; }
    ctx.fillStyle = `rgba(0,0,0,${how === 'dim' ? .4 : .2})`; ctx.fillRect(0, 0, W, H);
  }

  frame(ctx, v, s) {
    const vw = v.videoWidth || v.width, vh = v.videoHeight || v.height;
    const cover = (sx, sy, sw, sh, dx, dy, dw, dh, cx) => {
      const k = Math.max(dw / sw, dh / sh), cw = dw / k, ch = dh / k;
      ctx.drawImage(v, sx + (sw - cw) * cx, sy + (sh - ch) / 2, cw, ch, dx, dy, dw, dh);
    };
    if (s.layout === 'crop') {
      const k = Math.max(W / vw, H / vh) * s.zoom, w = vw * k, h = vh * k;
      let x = (w - W) * s.crop_x;
      if (s.follow.length) { // кадр держит героя: свой центр у каждого плана
        const now = this.clip.start + this.toBase(this.now) * this.speed, p = s.follow.findLast(f => f.t <= now + 0.02) || s.follow[0];
        x = Math.min(w - W, Math.max(0, w * p.x - W / 2));
      }
      return ctx.drawImage(v, -x, (H - h) / 2, w, h);
    }
    const [x, y, w, h] = s.split.face, face = (dy, dh) => cover(x * vw, y * vh, w * vw, h * vh, 0, dy, W, dh, 0.5);
    if (s.layout === 'cam') return face(0, H);
    if (s.layout === 'split' || s.layout === 'fon') {
      const top = Math.round(H * s.split.ratio / 2) * 2, low = s.split.pos === 'bottom', at = low ? 0 : top, fy = low ? H - top : 0, z = this.zoom();
      ctx.save(); ctx.beginPath(); ctx.rect(0, fy, W, top); ctx.clip(); ctx.translate(W / 2, fy + top / 2); ctx.scale(z, z); ctx.translate(-W / 2, -fy - top / 2); face(fy, top); ctx.restore();
      if (s.layout === 'split') return cover(0, 0, vw, vh, 0, at, W, H - top, s.crop_x);
      const f = this.fonVideo, room = Math.floor(s.fon.room / 2) * 2, free = H - top - room, y0 = at + (low ? 0 : room);
      if (!f || f.readyState < 2) return;
      const fw = f.videoWidth, fh = f.videoHeight, k = (this.fon.kind === 'gen' ? Math.min : Math.max)(W / fw, free / fh);
      ctx.save(); ctx.beginPath(); ctx.rect(0, y0, W, free); ctx.clip();
      ctx.drawImage(f, (W - fw * k) / 2, y0 + (free - fh * k) / 2, fw * k, fh * k);
      return ctx.restore();
    }
    const tc = this.tiny.getContext('2d'), k = Math.max(27 / vw, 48 / vh);
    tc.drawImage(v, (27 - vw * k) / 2, (48 - vh * k) / 2, vw * k, vh * k);
    ctx.imageSmoothingQuality = 'high';
    ctx.filter = 'blur(14px)'; ctx.drawImage(this.tiny, -30, -30, W + 60, H + 60); ctx.filter = 'none';
    ctx.fillStyle = 'rgba(0,0,0,.22)'; ctx.fillRect(0, 0, W, H);
    const fit = Math.min(W / vw, H / vh) * s.zoom, fw = vw * fit, fh = vh * fit;
    ctx.drawImage(v, fw > W ? (W - fw) * s.crop_x : (W - fw) / 2, (H - fh) / 2, fw, fh);
  }

  follow(m, want, run) { // второй ролик идёт в ногу с основным
    if (!run) { if (!m.paused) m.pause(); if (Math.abs(m.currentTime - want) > 0.08 && !m.seeking) m.currentTime = want; return; }
    if (Math.abs(m.currentTime - want) > 0.4 && !m.seeking) m.currentTime = want;
    if (m.paused) m.play().catch(() => {});
  }

  sync(t, win) {
    const f = this.fonVideo, m = this.media;
    if (f?.duration && this.s.layout === 'fon') this.follow(f, (this.s.fon.start + this.toBase(t)) % f.duration, this.playing && !this.held);
    else if (f && !f.paused) f.pause();
    if (!(m instanceof HTMLVideoElement) || !m.duration) return;
    if (!win) { if (!m.paused) m.pause(); return; }
    m.volume = this.s.banner.sound ? Math.min(1, this.s.banner.volume) : 0;
    this.follow(m, (t - win[0]) % m.duration, this.playing);
  }

  drawBanner(ctx, b, win) {
    const m = this.media, r = this.box();
    const ready = m instanceof HTMLVideoElement ? m.readyState >= 2 : m.complete && m.naturalWidth;
    // вне показа баннер полупрозрачный: видно, где он встанет, но ясно, что сейчас его нет
    if (win || !this.playing) {
      ctx.save();
      ctx.globalAlpha = b.opacity * (win ? 1 : 0.28);
      if (ready) ctx.drawImage(b.chroma ? this.keyed(m, b.chroma_color) : m, r.x, r.y, r.w, r.h);
      ctx.restore();
    }
    if (!this.playing) {
      ctx.strokeStyle = '#00c060'; ctx.lineWidth = 4; ctx.setLineDash(win ? [] : [14, 10]);
      ctx.strokeRect(r.x, r.y, r.w, r.h); ctx.setLineDash([]);
      ctx.fillStyle = '#fff'; ctx.lineWidth = 5;
      ctx.beginPath(); ctx.arc(Math.min(r.x + r.w, W - 16), Math.min(r.y + r.h, H - 16), 17, 0, 7); ctx.fill(); ctx.stroke();
    }
  }

  keyed(m, color) {
    const mw = m.videoWidth || m.naturalWidth, mh = m.videoHeight || m.naturalHeight, k = Math.min(1, 320 / mw);
    const c = this.keybox; c.width = Math.round(mw * k); c.height = Math.round(mh * k);
    const x = c.getContext('2d', { willReadFrequently: true });
    x.drawImage(m, 0, 0, c.width, c.height);
    const d = x.getImageData(0, 0, c.width, c.height), p = d.data;
    const n = parseInt(color.slice(1), 16), uv = (r, g, b) => [-.169 * r - .331 * g + .5 * b, .5 * r - .419 * g - .081 * b];
    const [u0, v0] = uv(n >> 16, n >> 8 & 255, n & 255);
    for (let i = 0; i < p.length; i += 4) {
      const [u, v] = uv(p[i], p[i + 1], p[i + 2]);
      const dist = Math.hypot(u - u0, v - v0) / 360;
      p[i + 3] = Math.max(0, Math.min(1, (dist - this.key[0]) / this.key[1])) * 255;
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
    return [top - o, top + rows.length * st.size + o];
  }

  hook(ctx, st) {
    const parts = st.text.trim().split(/\*([^*\n]+)\*/), flags = []; // нечётные части — *главные слова*, как в captions.accents
    parts.forEach((p, i) => { for (const c of p) if (!/\s/.test(c)) flags.push(i % 2 === 1); });
    const plain = parts.join('');
    let k = 0;
    const rows = this.wrap(ctx, st, plain).map(row => {
      const runs = [];
      for (const c of row) {
        const f = /\s/.test(c) ? runs.at(-1)?.[2] ?? false : flags[k++], last = runs.at(-1);
        if (last && last[2] === f) last[0] += c; else runs.push([c, f ? st.accent : st.color, f]);
      }
      return runs;
    });
    this.textBox.hook = this.lines(ctx, st, rows);
  }

  captions(ctx, st, src, sample) {
    const list = this.chunks.filter(c => c.text);
    const i = list.findIndex((c, k) => src >= c.s && src < (list[k + 1] && list[k + 1].s - c.e < 0.35 * this.speed ? list[k + 1].s : c.e));
    let c = list[i];
    if (!c && sample && !this.playing) c = { words: [{ s: 0, w: 'Субтитры' }, { s: 1e9, w: 'здесь' }], text: 'x' }; // образец на паузе
    if (!c) return;
    const now = c.words.findLastIndex((w, k) => k === 0 || src >= w.s);
    const show = w => { const t = w.bad && this.s.mat.mask ? mask(w.w) : w.w; return st.upper ? t.toUpperCase() : t; };
    const rows = this.wrap(ctx, st, c.words.map(show).join(' '));
    let k = 0;
    this.textBox.captions = this.lines(ctx, st, rows.map(r => r.split(' ').map((w, j, a) => [w + (j < a.length - 1 ? ' ' : ''), st.style === 'karaoke' && k++ === now ? st.accent : st.color])));
  }

  overlay(ctx, o) { // плашки историй: числа те же, что у ffmpeg
    const st = this.styles[o.kind], F = FONTS.montserrat;
    const rows = o.text.split('\n').map(t => ({ t, size: st.size, color: o.color || st.color }));
    if (o.label) rows.unshift({ t: o.label, size: st.small, color: st.color });
    const h = rows.reduce((a, r) => a + r.size, 0), mid = st.anchor === 5;
    let y = mid ? o.y - h / 2 : o.y;
    ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic'; ctx.lineJoin = 'round';
    for (const r of rows) {
      ctx.font = F.css.replace('{}', r.size * F.k);
      const parts = r.t.split('*'), w = ctx.measureText(parts.join('')).width;
      let x = mid ? o.x - w / 2 : st.anchor === 9 ? o.x - w : o.x;
      if (st.plate) { ctx.globalAlpha = st.alpha; ctx.fillStyle = st.plate; ctx.fillRect(x - st.pad, y - st.pad, w + 2 * st.pad, r.size + 2 * st.pad); ctx.globalAlpha = 1; }
      else { ctx.strokeStyle = '#000'; ctx.lineWidth = st.outline * 2; ctx.strokeText(parts.join(''), x, y + r.size * F.a); }
      parts.forEach((t, i) => { ctx.fillStyle = i % 2 ? st.accent : r.color; ctx.fillText(t, x, y + r.size * F.a); x += ctx.measureText(t).width; });
      y += r.size;
    }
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
    this.stop();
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
