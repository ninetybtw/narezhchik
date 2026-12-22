// Рабочее место: дорожка, список роликов, кадр и настройки.
import { act, api, debounce, fill, h, parseTime, plural, time, toast } from './lib.js';
import { FONTS, Stage, fontsReady } from './stage.js';

const NAMES = { draft: 'не собран', queued: 'в очереди', rendering: 'собирается', done: 'готов', error: 'ошибка' };
const MODES = { full: 'Весь ролик', once: 'Один раз', middle: 'Посередине, раз в минуту', early: 'В начале, раз в минуту' };

export async function editor(root, id, meta, clipId) {
  let src = await api('GET', `/api/sources/${id}`);
  let banners = await api('GET', '/api/banners'), templates = await api('GET', '/api/templates');
  await fontsReady;
  let clip = null, tab = 'frame', checks = { checks: [], windows: [] }, picked = new Set(src.moments.map((_, i) => i));
  let len = { min_len: 20, max_len: 45, count: 10 }, zoomWave = [];

  const video = h('video', { src: `/media/source/${id}`, preload: 'auto', playsInline: true, class: 'hidden-video' });
  const canvas = h('canvas', { class: 'frame', tabIndex: 0, 'aria-label': 'Кадр ролика. Пробел — воспроизведение, стрелки двигают баннер' });
  const clock = h('span', { class: 'clock' }), playBtn = h('button', { class: 'play', onclick: () => stage.toggle() }, 'Смотреть');
  const seek = h('input', { type: 'range', min: 0, step: 0.05, value: 0, 'aria-label': 'Позиция в ролике', oninput: () => { video.pause(); stage.seek(+seek.value); } });
  const el = { tape: h('canvas', { class: 'tape' }), left: h('section', { class: 'left' }), panel: h('div', { class: 'panel' }),
    tabs: h('div', { class: 'tabs', role: 'tablist' }), trim: h('div', { class: 'trim' }), bar: h('div', { class: 'clip-bar' }), checks: h('div', { class: 'checks' }) };
  const stageBox = h('section', { class: 'stage' }, canvas, h('div', { class: 'transport' }, playBtn, seek, clock), el.trim);
  const right = h('section', { class: 'right' }, el.bar, el.tabs, el.panel);

  fill(root, video,
    h('div', { class: 'src-head' }, h('a', { href: '#/', class: 'back' }, 'Все видео'), h('h1', {}, src.title), h('span', { class: 'mute' }, time(src.duration))),
    h('div', { class: 'tape-wrap' }, el.tape),
    h('div', { class: 'work' }, h('div', { class: 'side' }, el.left, el.checks), stageBox, right));

  const stage = new Stage(canvas, video, {
    safe: meta.safe.tt,
    onChange: kind => { touched(); if (kind === 'size' || kind === 'move') syncInputs(); },
    onTime: t => { if (document.activeElement !== seek || !video.paused) seek.value = t; clock.textContent = `${time(t, true)} / ${time(stage.length, true)}`;
      playBtn.textContent = video.paused ? 'Смотреть' : 'Пауза'; drawTape(); drawZoom(); },
  });

  // ---------- сохранение ----------
  const save = debounce(async () => {
    const c = clip, body = { settings: { ...c.settings, captions: { ...c.settings.captions } } };
    try { const r = await api('PATCH', `/api/clips/${c.id}`, body); c.status = r.status; c.error = r.error; if (c === clip) bar(); list(); }
    catch (e) { toast(e.message, true); }
  }, 500);
  const check = debounce(async () => {
    const c = clip;
    if (!c) return;
    const r = await api('POST', '/api/check', { settings: c.settings, start: c.start, end: c.end }).catch(() => null);
    if (r && c === clip) { checks = r; stage.windows = r.windows; showChecks(); }
  }, 120);
  function touched() { save(); check(); }

  async function open(c) {
    await save.flush();
    clip = c;
    history.replaceState(null, '', c ? `#/video/${id}/${c.id}` : `#/video/${id}`); // без hashchange: иначе страница откроется заново
    stageBox.classList.toggle('empty', !c); right.classList.toggle('empty', !c); el.checks.hidden = !c;
    if (!c) { stage.s = null; stage.clip = null; list(); return; }
    stage.chunks = [];
    stage.setClip(c);
    stage.setBanner(banners.find(b => b.id === c.settings.banner.id) || null);
    seek.max = stage.length;
    safeZone(); lock(); list(); bar(); tabs(); trim(); loadZoom(); check();
    stage.chunks = await api('GET', `/api/clips/${c.id}/captions`);
    if (tab === 'captions') panel();
  }
  const profile = () => meta.profiles.find(p => p.id === clip?.settings.profile);
  function safeZone() { stage.safe = meta.safe[profile()?.platforms[0] || 'tt']; }
  function lock() { const on = ['queued', 'rendering'].includes(clip?.status); stage.locked = on; right.classList.toggle('locked', on); el.panel.inert = on; el.trim.inert = on; }

  // ---------- дорожка исходника: главный элемент экрана ----------
  function drawTape() {
    const c = el.tape, W = c.clientWidth, H = c.clientHeight, dpr = devicePixelRatio || 1;
    if (!W) return;
    if (c.width !== Math.round(W * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const x = c.getContext('2d'), D = src.duration, px = t => t / D * W;
    x.setTransform(dpr, 0, 0, dpr, 0, 0); x.clearRect(0, 0, W, H);
    const mid = H / 2, bars = Math.floor(W / 4), wave = src.wave;
    const ranges = src.clips.length ? src.clips.map(k => [k.start, k.end, k === clip ? 2 : 1]) : src.moments.map((m, i) => [m.start, m.end, picked.has(i) ? 1 : 0]);
    for (const [a, b, on] of ranges) {
      x.fillStyle = on === 2 ? '#00a651' : on ? '#bfe8d0' : '#dfe6e3';
      x.beginPath(); x.roundRect(px(a), 0, Math.max(3, px(b) - px(a)), H, 4); x.fill();
    }
    for (let i = 0; i < bars; i++) {
      const t = (i + .5) / bars * D, r = ranges.find(([a, b]) => t >= a && t <= b);
      const v = wave.length ? Math.max(...wave.slice(Math.floor(i / bars * wave.length), Math.floor((i + 1) / bars * wave.length) + 1)) : 0.05;
      x.fillStyle = r?.[2] === 2 ? '#fff' : r?.[2] ? '#00713a' : '#9fb0a9';
      const k = Math.max(1.5, v * (mid - 6)); x.fillRect(i * 4, mid - k, 2.4, k * 2);
    }
    if (clip) { x.fillStyle = '#14201b'; x.fillRect(px(video.currentTime) - 1, 0, 2, H); }
  }
  el.tape.addEventListener('click', e => {
    const t = e.offsetX / el.tape.clientWidth * src.duration;
    const c = src.clips.find(k => t >= k.start && t <= k.end);
    if (c) return c === clip ? stage.seek((t - c.start) / stage.speed) : open(c);
    const i = src.clips.length ? -1 : src.moments.findIndex(m => t >= m.start && t <= m.end);
    if (i >= 0) { picked.has(i) ? picked.delete(i) : picked.add(i); list(); drawTape(); }
  });
  el.tape.title = 'Нажми на вырезанный кусок, чтобы открыть его';

  // ---------- точная подрезка ----------
  const zoom = h('canvas', { class: 'zoom' }), trimLen = h('span', { class: 'mute' });
  let zr = [0, 1], grab = null;
  const tIn = h('input', { class: 'tc', 'aria-label': 'Начало', onchange: () => setRange(parseTime(tIn.value), clip.end) });
  const tOut = h('input', { class: 'tc', 'aria-label': 'Конец', onchange: () => setRange(clip.start, parseTime(tOut.value)) });
  function trim() {
    tIn.value = time(clip.start, true); tOut.value = time(clip.end, true);
    if (!el.trim.children.length) el.trim.append(zoom, h('div', { class: 'row' }, h('label', {}, 'Начало ', tIn), h('label', {}, 'Конец ', tOut), trimLen));
    trimLen.textContent = `Ролик ${time(stage.length, true)}`;
  }
  async function loadZoom() {
    const pad = Math.max(8, (clip.end - clip.start) * 0.35);
    zr = [Math.max(0, clip.start - pad), Math.min(src.duration, clip.end + pad)];
    zoomWave = await api('GET', `/api/sources/${id}/wave?a=${zr[0]}&b=${zr[1]}`);
  }
  function drawZoom() {
    const W = zoom.clientWidth, H = 44, dpr = devicePixelRatio || 1;
    if (!clip || !W) return;
    if (zoom.width !== Math.round(W * dpr)) { zoom.width = Math.round(W * dpr); zoom.height = H * dpr; }
    const x = zoom.getContext('2d'), px = t => (t - zr[0]) / (zr[1] - zr[0]) * W;
    x.setTransform(dpr, 0, 0, dpr, 0, 0); x.clearRect(0, 0, W, H);
    const a = px(clip.start), b = px(clip.end);
    x.fillStyle = '#bfe8d0'; x.fillRect(a, 0, b - a, H);
    zoomWave.forEach((v, i) => { const p = (i + .5) / zoomWave.length * W, k = Math.max(1, v * (H / 2 - 4)); x.fillStyle = p >= a && p <= b ? '#00713a' : '#b4c1bb'; x.fillRect(p, H / 2 - k, Math.max(1, W / zoomWave.length - 1), k * 2); });
    for (const [w0, w1] of checks.windows) { if (stage.banner) { x.fillStyle = '#e08a00'; x.fillRect(px(clip.start + w0 * stage.speed), H - 4, px(clip.start + w1 * stage.speed) - px(clip.start + w0 * stage.speed), 4); } }
    x.fillStyle = '#00a651'; for (const p of [a, b]) { x.beginPath(); x.roundRect(p - 4, 0, 8, H, 3); x.fill(); }
    x.fillStyle = '#14201b'; x.fillRect(px(video.currentTime) - 1, 0, 2, H);
  }
  const zt = e => zr[0] + e.offsetX / zoom.clientWidth * (zr[1] - zr[0]);
  zoom.addEventListener('pointerdown', e => {
    const t = zt(e), tol = 12 / zoom.clientWidth * (zr[1] - zr[0]);
    video.pause();
    grab = Math.abs(t - clip.start) < tol ? 'start' : Math.abs(t - clip.end) < tol ? 'end' : null;
    if (grab) zoom.setPointerCapture(e.pointerId); else video.currentTime = Math.min(clip.end - .05, Math.max(clip.start, t));
  });
  zoom.addEventListener('pointermove', e => {
    if (!grab) { const t = zt(e), tol = 12 / zoom.clientWidth * (zr[1] - zr[0]); zoom.style.cursor = clip && (Math.abs(t - clip.start) < tol || Math.abs(t - clip.end) < tol) ? 'ew-resize' : 'pointer'; return; }
    const t = Math.round(Math.min(zr[1], Math.max(zr[0], zt(e))) * 10) / 10;
    if (grab === 'start') clip.start = Math.min(t, clip.end - 1); else clip.end = Math.max(t, clip.start + 1);
    video.currentTime = grab === 'start' ? clip.start : Math.max(clip.start, clip.end - .1);
    seek.max = stage.length; trim(); check();
  });
  zoom.addEventListener('pointerup', () => { if (grab) { grab = null; setRange(clip.start, clip.end); } });
  const setRange = async (a, b) => {
    try {
      if (a === null || b === null) throw new Error('Время пишется так: 1:23.5');
      const r = await api('PATCH', `/api/clips/${clip.id}`, { start: a, end: b });
      Object.assign(clip, { start: r.start, end: r.end, status: r.status });
      stage.chunks = await api('GET', `/api/clips/${clip.id}/captions`);
      if (tab === 'captions') panel();
    } catch (e) { toast(e.message, true); }
    seek.max = stage.length; trim(); loadZoom(); check(); bar(); list();
  };

  // ---------- левая колонка ----------
  function list() {
    if (el.left.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
    const hasClips = src.clips.length > 0;
    fill(el.left, ...(hasClips ? clipList() : momentList()));
  }
  function finder() {
    const num = (k, label) => h('label', {}, label, h('input', { type: 'number', min: k === 'count' ? 1 : 5, max: k === 'count' ? 40 : 180, value: len[k], onchange: e => { len[k] = +e.target.value; } }));
    return h('div', { class: 'finder' }, h('div', { class: 'row' }, num('min_len', 'От, сек'), num('max_len', 'До, сек'), num('count', 'Сколько')),
      h('button', { onclick: act(async () => { src.moments = await api('POST', `/api/sources/${id}/moments`, len); picked = new Set(src.moments.map((_, i) => i)); src.showMoments = true; list(); drawTape(); }) }, 'Найти заново'));
  }
  function momentList() {
    const n = picked.size;
    return [h('h2', {}, 'Яркие моменты'),
      h('p', { class: 'mute' }, src.has_audio ? 'Нашли по всплескам громкости' + (src.transcript === 'ready' ? ' и речи.' : '. С распознанной речью границы точнее.') : 'В видео нет звука, поэтому куски взяты подряд.'),
      h('div', { class: 'items' }, src.moments.map((m, i) => h('label', { class: 'item' },
        h('input', { type: 'checkbox', checked: picked.has(i), onchange: e => { e.target.checked ? picked.add(i) : picked.delete(i); e.target.blur(); list(); drawTape(); } }),
        h('span', {}, h('b', {}, `${time(m.start)} – ${time(m.end)}`), h('small', {}, m.text || `пик на ${time(m.peak)}`)), h('span', { class: 'heat', title: 'Насколько момент ярче остальных', style: `--v:${m.score}%` })))),
      h('button', { class: 'main', disabled: !n, onclick: act(() => create([...picked].sort((a, b) => a - b).map(i => src.moments[i]))) }, n ? `Создать ${plural(n, 'ролик', 'ролика', 'роликов')}` : 'Отметь моменты'),
      finder(), h('button', { class: 'quiet', onclick: act(() => create([{ start: 0, end: Math.min(30, src.duration) }])) }, 'Вырезать вручную'), src.clips.length ? h('button', { class: 'quiet', onclick: () => { src.showMoments = false; list(); } }, 'К роликам') : null];
  }
  function clipList() {
    if (src.showMoments) return momentList();
    const todo = src.clips.filter(c => ['draft', 'error'].includes(c.status));
    return [h('h2', {}, 'Ролики'),
      h('div', { class: 'items' }, src.clips.map(c => h('button', { class: 'item clip' + (c === clip ? ' on' : ''), onclick: () => open(c) },
        h('span', {}, h('b', {}, c.title), h('small', {}, `${time(c.start)} – ${time(c.end)}`)), h('span', { class: 'st ' + c.status }, NAMES[c.status])))),
      h('button', { class: 'main', disabled: !todo.length, onclick: act(async () => { await render(todo.map(c => c.id)); }) }, todo.length ? `Собрать ${plural(todo.length, 'ролик', 'ролика', 'роликов')}` : 'Все ролики собраны'),
      src.clips.some(c => c.status === 'done') ? h('a', { class: 'btn', href: '#/publish' }, 'К публикации') : null,
      h('button', { class: 'quiet', onclick: () => { src.showMoments = true; picked = new Set(); list(); } }, 'Добавить моменты')];
  }
  async function create(moments) {
    const base = clip ? { settings: clip.settings } : templates.length ? { settings: templates.at(-1).settings } : {};
    const made = await api('POST', `/api/sources/${id}/clips`, { moments, ...base });
    src.clips.push(...made); src.showMoments = false;
    await open(src.clips.find(c => c.id === made[0].id));
  }
  async function render(ids) {
    await save.flush();
    await api('POST', '/api/render', { ids });
    src.clips.forEach(c => { if (ids.includes(c.id)) { c.status = 'queued'; c.error = null; } });
    list(); bar(); lock();
    dispatchEvent(new Event('jobs'));
  }

  // ---------- правая колонка ----------
  function bar() {
    if (!clip) return;
    const s = clip.status, busy = s === 'queued' || s === 'rendering';
    if (!el.bar.contains(document.activeElement) || document.activeElement.tagName !== 'INPUT') {
      fill(el.bar, 
        h('input', { class: 'title', value: clip.title, 'aria-label': 'Название ролика', onchange: act(async e => { clip.title = e.target.value; await api('PATCH', `/api/clips/${clip.id}`, { title: clip.title }); e.target.blur(); list(); }) }),
        h('div', { class: 'row' },
          h('button', { class: 'main', disabled: busy, onclick: act(() => render([clip.id])) }, busy ? 'Собирается' : s === 'done' ? 'Собрать заново' : 'Собрать ролик'),
          s === 'done' ? h('a', { class: 'btn', href: `/media/clip/${clip.id}/download` }, 'Скачать') : null,
          h('button', { class: 'quiet danger', onclick: act(async () => { if (!confirm(`Удалить «${clip.title}»?`)) return; const c = clip; save.flush(); await api('DELETE', `/api/clips/${c.id}`); src.clips = src.clips.filter(k => k !== c); clip = null; await open(src.clips[0] || null); }) }, 'Удалить')),
        clip.error ? h('p', { class: 'err' }, clip.error) : '');
    }
  }
  const TABS = { frame: 'Кадр', banner: 'Баннер', captions: 'Субтитры', hook: 'Текст', style: 'Шаблоны' };
  function tabs() {
    fill(el.tabs, ...Object.entries(TABS).map(([k, n]) => h('button', { role: 'tab', 'aria-selected': String(k === tab), onclick: () => { tab = k; tabs(); } }, n)));
    panel();
  }
  const S = () => clip.settings;
  const range = (label, o, k, min, max, step, fmt, then) => {
    const out = h('output', {}, fmt(o[k]));
    return h('label', { class: 'field' }, h('span', {}, label, out), h('input', { type: 'range', min, max, step, value: o[k], 'data-k': k, oninput: e => { o[k] = +e.target.value; out.textContent = fmt(o[k]); then?.(); touched(); } }));
  };
  const toggle = (label, o, k, then) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: o[k], onchange: e => { o[k] = e.target.checked; then?.(); touched(); } }), label);
  const color = (label, o, k) => h('label', { class: 'color' }, h('input', { type: 'color', value: o[k], oninput: e => { o[k] = e.target.value; touched(); } }), label);
  const choice = (opts, o, k, then) => h('div', { class: 'choice', role: 'group' }, Object.entries(opts).map(([v, n]) => h('button', { 'aria-pressed': String(String(o[k]) === v), onclick: () => { o[k] = typeof o[k] === 'number' ? +v : v; then?.(); touched(); panel(); } }, n)));
  const pct = v => Math.round(v * 100) + '%';
  function syncInputs() { if (tab !== 'banner') return; const i = el.panel.querySelector('[data-k=w]'); if (i) { i.value = S().banner.w; i.previousSibling.lastChild.textContent = pct(S().banner.w); } }

  function panel() {
    if (!clip) return;
    const s = S(), P = {
      frame: () => [choice({ blur: 'Размытый фон', crop: 'На весь экран', split: 'Вебка + игра' }, s, 'layout'),
        s.layout === 'blur' && range('Приближение', s, 'zoom', 1, Math.max(1.05, src.width / src.height * 16 / 9), .01, v => '×' + v.toFixed(2)),
        (s.layout !== 'blur' || s.zoom > 1) && range('Что в центре кадра', s, 'crop_x', 0, 1, .01, v => v < .47 ? 'левее' : v > .53 ? 'правее' : 'центр'),
        s.layout === 'split' && [h('p', { class: 'mute' }, 'Обведи вебку на кадре:'), facePicker(), range('Высота вебки', s.split, 'ratio', .2, .6, .01, pct)],
        range('Скорость', s, 'speed', .75, 2, .05, v => '×' + v.toFixed(2), () => { seek.max = stage.length; trim(); }),
        range('Громкость исходника', s, 'volume', 0, 2, .05, pct),
        h('div', { class: 'field' }, h('span', {}, 'Кадров в секунду'), choice({ 30: '30', 60: '60' }, s, 'fps')),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: stage.guides, onchange: e => { stage.guides = e.target.checked; } }), 'Показывать, где кнопки соцсети закроют кадр')],
      banner: () => bannerPanel(s.banner),
      captions: () => captionsPanel(s.captions),
      hook: () => [h('label', { class: 'field' }, h('span', {}, 'Текст, который цепляет в первые секунды'),
        h('textarea', { rows: 3, value: s.hook.text, placeholder: 'Он не ожидал такого дропа', oninput: e => { s.hook.text = e.target.value; touched(); } })),
        ...textStyle(s.hook), range('Сколько секунд держать', s.hook, 'dur', 0, 20, .5, v => v ? v + ' сек' : 'весь ролик')],
      style: stylePanel,
    };
    fill(el.panel, profileRow(), ...P[tab]().flat(9).filter(Boolean));
  }

  function profileRow() {
    const p = profile();
    return h('div', { class: 'profile' }, h('label', { class: 'field' }, h('span', {}, 'Для кого ролик'),
      h('select', { onchange: e => applyProfile(meta.profiles.find(x => x.id === e.target.value)) }, h('option', { value: '' }, 'Без заказчика'),
        meta.profiles.map(x => h('option', { value: x.id, selected: x.id === s_profile() }, x.name)))),
      p && h('p', { class: 'mute' }, `${p.rate}. ${p.note} Связь: ${p.contact}. Условия на ${p.checked}, перед стартом сверь.`));
  }
  const s_profile = () => clip.settings.profile;
  function applyProfile(p) {
    const s = S(), b = s.banner;
    s.profile = p?.id || null;
    if (p) {
      if (p.no_banner) { b.id = null; stage.setBanner(null); }
      if (p.mode) { b.mode = p.mode; b.dur = p.dur || 0; }
      if (p.chroma) b.chroma = true;
      if (p.sound) { b.sound = true; b.volume = Math.max(b.volume, 1); }
      if (p.max_speed) s.speed = Math.min(s.speed, p.max_speed);
      fit(p);
    }
    safeZone(); touched(); panel();
  }
  function fit(p) { // минимальная ширина, при которой баннер проходит по размеру
    const b = S().banner, n = stage.banner;
    if (!n || !p) return;
    let w = b.w;
    if (p.min_width) w = Math.max(w, 1);
    if (p.min_area) w = Math.max(w, Math.min(1, Math.ceil(Math.sqrt(p.min_area / (9 / 16 * n.height / n.width)) * 100) / 100));
    if (w !== b.w || b.x < 0 || b.x + w > 1) { b.w = Math.min(1, w); b.x = Math.round((1 - b.w) / 2 * 1000) / 1000; }
    const tall = b.w * 9 / 16 * n.height / n.width;
    b.y = Math.max(0, Math.min(b.y, 1 - tall));
  }

  function bannerPanel(b) {
    const cur = stage.banner, add = h('input', { type: 'file', accept: '.png,.jpg,.jpeg,.webp,.gif,.mp4,.mov,.webm', hidden: true, onchange: async e => {
      try { for (const f of e.target.files) { const n = await api('PUT', `/api/banners/upload?name=${encodeURIComponent(f.name)}`, f); banners.unshift(n); pick(n); } } catch (err) { toast(err.message, true); } } });
    const pick = n => {
      b.id = n?.id || null; stage.setBanner(n);
      if (n) { const tall = n.height / n.width * 9 / 16; if (b.w * tall > .6) b.w = Math.round(.5 / tall * 100) / 100; b.x = Math.round((1 - b.w) / 2 * 1000) / 1000; b.y = Math.min(b.y, Math.max(0, .8 - b.w * tall)); fit(profile()); }
      touched(); panel();
    };
    return [h('div', { class: 'shelf' }, h('button', { class: 'none', 'aria-pressed': String(!cur), onclick: () => pick(null) }, 'Без баннера'),
      banners.map(n => h('button', { 'aria-pressed': String(cur?.id === n.id), title: n.name, onclick: () => pick(n) }, thumb(n))),
      h('label', { class: 'add' }, 'Загрузить', add)),
    cur ? [h('p', { class: 'mute' }, 'Двигай баннер прямо в кадре, тяни за угол, чтобы изменить размер.'),
      range('Ширина', b, 'w', .1, 1.2, .01, pct),
      h('div', { class: 'field' }, h('span', {}, 'Когда показывать'), choice(MODES, b, 'mode')),
      b.mode === 'once' && range('С какой секунды', b, 'at', 0, Math.max(1, Math.floor(stage.length)), .5, v => v + ' сек'),
      b.mode !== 'full' && range('Сколько секунд', b, 'dur', 0, 20, .5, v => v ? v + ' сек' : cur.duration ? `как в файле, ${cur.duration.toFixed(1)}` : '5 сек'),
      cur.has_audio ? [toggle('Звук баннера', b, 'sound', panel), b.sound && range('Громкость баннера', b, 'volume', .1, 2, .05, pct), b.sound && toggle('Приглушать исходник, пока звучит баннер', b, 'duck')] : null,
      toggle('Вырезать однотонный фон', b, 'chroma', panel), b.chroma && color('Цвет фона', b, 'chroma_color'),
      range('Непрозрачность', b, 'opacity', .2, 1, .05, pct), b.mode !== 'full' && toggle('Плавное появление', b, 'fade')] : h('p', { class: 'mute' }, 'Выбери баннер или загрузи свой: картинку, GIF или видео.')];
  }

  const textStyle = o => [
    h('div', { class: 'field' }, h('span', {}, 'Шрифт'), choice(Object.fromEntries(Object.entries(FONTS).map(([k, f]) => [k, f.name])), o, 'font')),
    range('Размер', o, 'size', 50, 220, 2, v => v),
    h('div', { class: 'row' }, color('Текст', o, 'color'), o.style === 'box' && color('Плашка', o, 'box_color'), o.style === 'karaoke' && color('Текущее слово', o, 'accent')),
    h('div', { class: 'field' }, h('span', {}, 'Вид'), choice(o === S().captions ? { karaoke: 'Подсветка слова', bold: 'С обводкой', box: 'На плашке' } : { box: 'На плашке', bold: 'С обводкой' }, o, 'style'))];

  function captionsPanel(o) {
    const st = src.transcript;
    if (!src.has_audio) return [h('p', { class: 'mute' }, 'В этом видео нет звука, распознавать нечего.')];
    if (st !== 'ready') return [h('p', {}, st === 'running' ? 'Речь распознаётся, это видно в задачах сверху.' : 'Чтобы сделать субтитры, нужно распознать речь. Всё считается на этом компьютере.'),
      src.transcript_error && h('p', { class: 'err' }, src.transcript_error),
      st !== 'running' && h('button', { class: 'main', onclick: act(async () => { await api('POST', `/api/sources/${id}/transcribe`); src.transcript = 'running'; dispatchEvent(new Event('jobs')); panel(); }) }, 'Распознать речь')];
    const inputs = [];
    const send = act(async () => { await save.flush(); stage.chunks = await api('PUT', `/api/clips/${clip.id}/captions`, { texts: inputs.map(i => i.value) }); clip.settings.captions.chunks = stage.chunks; clip.status = 'draft'; bar(); });
    return [toggle('Показывать субтитры', o, 'on', panel), o.on && [...textStyle(o), toggle('Заглавными буквами', o, 'upper'),
      h('div', { class: 'field' }, h('span', {}, 'Текст: поправь ошибки, пустую строку не покажем')),
      stage.chunks.length ? h('div', { class: 'lines' }, stage.chunks.map(c => { const i = h('input', { value: c.text, onfocus: () => { video.pause(); stage.seek((c.s - clip.start) / stage.speed + .05); }, onchange: send }); inputs.push(i); return h('label', {}, h('small', {}, time(Math.max(0, (c.s - clip.start) / stage.speed), true)), i); }))
        : h('p', { class: 'mute' }, 'В этом куске речи не нашлось.'),
      clip.settings.captions.chunks && h('button', { class: 'quiet', onclick: act(async () => { stage.chunks = await api('PUT', `/api/clips/${clip.id}/captions`, { texts: null }); clip.settings.captions.chunks = null; panel(); }) }, 'Вернуть как распознано')]];
  }

  function stylePanel() {
    const name = h('input', { placeholder: 'CS2 + TopSkin', 'aria-label': 'Название шаблона' });
    return [h('p', { class: 'mute' }, 'Оформление переносится целиком: кадр, баннер, субтитры, заказчик. Тексты у каждого ролика остаются свои.'),
      src.clips.length > 1 && h('button', { onclick: act(async () => { await save.flush(); const r = await api('POST', `/api/clips/${clip.id}/apply-style`); await refresh(); toast(`Оформление перенесено: ${plural(r.count, 'ролик', 'ролика', 'роликов')}`); }) }, 'Применить ко всем роликам этого видео'),
      h('div', { class: 'row' }, name, h('button', { onclick: act(async () => { if (!name.value.trim()) throw new Error('Дай шаблону название'); templates.push(await api('POST', '/api/templates', { name: name.value, settings: S() })); panel(); toast('Шаблон сохранён'); }) }, 'Сохранить')),
      templates.map(t => h('div', { class: 'tpl' }, h('b', {}, t.name),
        h('button', { onclick: () => { const own = S(); clip.settings = structuredClone(t.settings); clip.settings.captions.chunks = own.captions.chunks; clip.settings.hook.text = own.hook.text; stage.s = clip.settings; stage.setBanner(banners.find(b => b.id === clip.settings.banner.id) || null); if (!stage.banner) clip.settings.banner.id = null; safeZone(); seek.max = stage.length; touched(); panel(); } }, 'Применить'),
        h('button', { class: 'quiet danger', onclick: act(async () => { await api('DELETE', `/api/templates/${t.id}`); templates = templates.filter(x => x !== t); panel(); }) }, 'Удалить')))];
  }

  function facePicker() {
    const f = S().split.face, box = h('div', { class: 'face-box' }), wrap = h('div', { class: 'face', style: `aspect-ratio:${src.width}/${src.height}` }, h('img', { src: `/media/poster/${id}`, alt: '', draggable: false }), box);
    const show = () => { box.style.cssText = `left:${f[0] * 100}%;top:${f[1] * 100}%;width:${f[2] * 100}%;height:${f[3] * 100}%`; };
    let from = null;
    const at = e => { const r = wrap.getBoundingClientRect(); return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))]; };
    wrap.addEventListener('pointerdown', e => { from = at(e); wrap.setPointerCapture(e.pointerId); });
    wrap.addEventListener('pointermove', e => { if (!from) return; const [x, y] = at(e); const w = Math.abs(x - from[0]), hh = Math.abs(y - from[1]); if (w < .05 || hh < .05) return; f.splice(0, 4, Math.min(x, from[0]), Math.min(y, from[1]), w, hh); show(); touched(); });
    for (const n of ['pointerup', 'pointercancel']) wrap.addEventListener(n, () => { from = null; });
    show();
    return wrap;
  }

  function showChecks() { // выполненное сворачиваем в счётчик, на виду только то, что надо исправить
    const all = checks.checks, hard = all.filter(c => c.ok !== null), done = hard.filter(c => c.ok).length, left = all.filter(c => !c.ok);
    const p = profile();
    fill(el.checks, hard.length || left.length ? [
      hard.length ? h('h3', { class: done === hard.length ? 'good' : '' }, `${p?.name || 'Проверка'}: ${done === hard.length ? 'условия выполнены' : `выполнено ${done} из ${hard.length}`}`) : null,
      left.length ? h('ul', {}, left.sort((a, b) => (a.ok === null) - (b.ok === null)).map(c => h('li', { class: c.ok === null ? 'look' : 'no' }, c.text))) : null] : []);
  }

  async function refresh() { // после фоновых задач
    const fresh = await api('GET', `/api/sources/${id}`);
    const cap = src.transcript !== fresh.transcript;
    for (const c of fresh.clips) { const mine = src.clips.find(k => k.id === c.id); if (mine) Object.assign(mine, { status: c.status, error: c.error, ...(mine === clip ? {} : { settings: c.settings }) }); else src.clips.push(c); }
    if (!src.clips.length && cap) { src.moments = fresh.moments; picked = new Set(src.moments.map((_, i) => i)); }
    src.transcript = fresh.transcript; src.transcript_error = fresh.transcript_error;
    list(); bar(); lock();
    if (cap && clip) { stage.chunks = await api('GET', `/api/clips/${clip.id}/captions`); if (tab === 'captions') panel(); }
    if (cap && !clip) list();
  }

  await open(src.clips.find(c => c.id === clipId) || src.clips[0] || null);
  drawTape();
  const ro = new ResizeObserver(drawTape); ro.observe(el.tape);
  return { refresh, leave: () => { ro.disconnect(); stage.destroy(); return save.flush(); } };
}

export function thumb(b) {
  return b.kind === 'image' || b.gif ? h('img', { src: `/media/banner/${b.id}`, alt: b.name }) : h('video', { src: `/media/banner/${b.id}#t=0.5`, muted: true, preload: 'metadata', 'aria-label': b.name });
}
