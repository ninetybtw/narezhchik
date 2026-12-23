// Рабочее место: дорожка, список роликов, кадр и настройки.
import { act, api, debounce, fill, h, parseTime, plural, time, toast } from './lib.js';
import { LOOKS, merge, shuffle } from './looks.js';
import { FONTS, Stage, fontsReady, ownFonts } from './stage.js';
import { pick as pickSound } from './library.js';
import { storyForm } from './story.js';

const NAMES = { draft: 'не собран', queued: 'в очереди', rendering: 'собирается', done: 'готов', error: 'ошибка' };
const MODES = { full: 'Весь ролик', once: 'Один раз', middle: 'Посередине, раз в минуту', early: 'В начале, раз в минуту', every: 'Повторять', pause: 'На стоп-кадре' };
const STOPS = { blur: 'Размыть', dim: 'Затемнить', gray: 'Обесцветить', none: 'Не менять' };
const LAYOUTS = { blur: 'Размытый фон', crop: 'На весь экран', split: 'Вебка + игра', fon: 'С залипалкой', cam: 'Только вебка' };

const ENTER = { none: 'Сразу', fade: 'Проявиться', pop: 'Выпрыгнуть', left: 'Слева', right: 'Справа', up: 'Снизу', down: 'Сверху' };
const IDLE = { none: 'Стоит', breathe: 'Дышит', sway: 'Плавает', shake: 'Вздрагивает' };
const ANIM = { none: 'Сразу', pop: 'Выпрыгивает', rise: 'Всплывает' };
const CORNERS = { '0.05,0.09': '↖', '0.5,0.09': '↑', '0.95,0.09': '↗', '0.05,0.76': '↙', '0.5,0.76': '↓', '0.95,0.76': '↘' };

export async function editor(root, id, meta, clipId) {
  let src = await api('GET', `/api/sources/${id}`);
  let banners = await api('GET', '/api/banners'), templates = await api('GET', '/api/templates');
  let fons = (await api('GET', '/api/fons')).filter(f => f.status === 'ready'), sfx = await api('GET', '/api/sfx'), songs = await api('GET', '/api/music'), people = await api('GET', '/api/streamers'), vary = localStorage.vary === '1';
  let logos = await api('GET', '/api/logos'), brands = await api('GET', '/api/brands');
  await Promise.all([fontsReady, ownFonts(await api('GET', '/api/fonts'))]);
  let clip = null, peeked = null, building = null, tab = 'frame', checks = { checks: [], windows: [] }, picked = new Set(src.moments.map((_, i) => i));
  let len = { min_len: 20, max_len: 45, count: 10 }, zoomWave = [];

  const video = h('video', { src: `/media/source/${id}`, preload: 'auto', playsInline: true, class: 'hidden-video' });
  const canvas = h('canvas', { class: 'frame', tabIndex: 0, 'aria-label': 'Кадр ролика. Пробел — воспроизведение, стрелки двигают баннер' });
  const clock = h('span', { class: 'clock' }), playBtn = h('button', { class: 'play', onclick: () => stage.toggle() }, 'Смотреть');
  const seek = h('input', { type: 'range', min: 0, step: 0.05, value: 0, 'aria-label': 'Позиция в ролике', oninput: () => { stage.stop(); stage.seek(+seek.value); } });
  const el = { tape: h('canvas', { class: 'tape' }), left: h('section', { class: 'left' }), panel: h('div', { class: 'panel' }),
    tabs: h('div', { class: 'tabs', role: 'tablist' }), trim: h('div', { class: 'trim' }), bar: h('div', { class: 'clip-bar' }), checks: h('div', { class: 'checks' }) };
  const stageBox = h('section', { class: 'stage' }, canvas, h('div', { class: 'transport' }, playBtn, seek, clock), el.trim);
  const right = h('section', { class: 'right' }, el.bar, el.tabs, el.panel);

  fill(root, video,
    h('div', { class: 'src-head' }, h('a', { href: '#/', class: 'back' }, 'Все видео'), h('h1', {}, src.title), h('span', { class: 'mute', title: src.map ? 'Здесь собраны только сильные места длинной записи' : null }, time(src.duration) + (src.full ? `, сильные места из ${time(src.full)}` : '')), !src.story && h('label', { class: 'who' }, 'Это ', h('select', { onchange: act(async e => { const film = e.target.value === 'film'; const x = await api('PATCH', `/api/sources/${id}`, { kind: e.target.value }); src.kind = x.kind; if (x.status !== 'ready') { toast('Ищу сцены, это видно в задачах'); dispatchEvent(new Event('jobs')); location.hash = '#/'; } else { toast(film ? 'Моменты теперь по сценам и репликам' : 'Моменты теперь как для стрима'); await reload(); } }) }, [['stream', 'стрим'], ['film', 'фильм, сериал']].map(([k, t]) => h('option', { value: k, selected: k === (src.kind || 'stream') }, t)))),
      !src.story && h('label', { class: 'who' }, 'Язык ', h('select', { onchange: act(async e => {
        const x = await api('PATCH', `/api/sources/${id}`, { lang: e.target.value }); src.lang = x.lang; src.heard = x.heard;
        if (src.transcript === 'ready' && confirm('Распознать речь заново на этом языке? Правки субтитров в роликах останутся.')) { await api('POST', `/api/sources/${id}/transcribe`); src.transcript = 'running'; dispatchEvent(new Event('jobs')); }
      }) }, [['default', 'по умолчанию'], ...Object.entries(meta.langs).map(([k, t]) => [k, t.toLowerCase()]), ['', src.heard && src.lang === '' ? `сам: ${(meta.langs[src.heard] || src.heard).toLowerCase()}` : 'определить самому']].map(([k, t]) => h('option', { value: k, selected: k === (src.lang ?? 'default') }, t)))),
      !src.story && src.kind !== 'film' && h('label', { class: 'who' }, 'Стример ', h('select', { onchange: act(async e => { await api('PATCH', `/api/sources/${id}`, { streamer: e.target.value || null }); await reload(true); }) }, h('option', { value: '' }, 'не указан'), people.map(x => h('option', { value: x.id, selected: x.id === src.streamer }, x.name))))),
    h('div', { class: 'tape-wrap' }, el.tape),
    h('div', { class: 'work' }, h('div', { class: 'side' }, el.left, el.checks), stageBox, right));

  const zoom = h('canvas', { class: 'zoom' }), trimLen = h('span', { class: 'mute' });
  const stage = new Stage(canvas, video, {
    safe: meta.safe.tt, styles: meta.overlays, key: meta.key,
    onChange: kind => { touched(); if (kind === 'size' || kind === 'move') syncInputs(); },
    onTime: t => { seek.max = stage.length; if (document.activeElement !== seek || stage.playing) seek.value = t; clock.textContent = `${time(t, true)} / ${time(stage.length, true)}`;
      playBtn.textContent = stage.playing ? 'Пауза' : 'Смотреть'; drawTape(); drawZoom(); },
  });

  stage.punchCfg = meta.punch; stage.beatCfg = meta.punch_beat; stage.grades = meta.grades; stage.sounds = sfx;
  // ---------- сохранение ----------
  const save = debounce(async () => {
    const c = clip, body = { settings: { ...c.settings, captions: { ...c.settings.captions } } };
    try { const r = await api('PATCH', `/api/clips/${c.id}`, body); c.status = r.status; c.error = r.error; if (c === clip) bar(); list(); }
    catch (e) { toast(e.message, true); }
  }, 500);
  const check = debounce(async () => {
    const c = clip;
    if (!c) return;
    const r = await api('POST', '/api/check', { id: c.id, settings: c.settings, start: c.start, end: c.end, source_id: id }).catch(() => null);
    if (r && c === clip) { checks = r; stage.punches = r.punches; stage.cuts = r.cuts; stage.setTiming(r.windows, r.pause); trimLen.textContent = `Ролик ${time(stage.length, true)}`; showChecks(); }
  }, 120);
  function touched() { stage.sounds = sfx; save(); check(); }

  async function open(c) {
    await save.flush();
    clip = c;
    history.replaceState(null, '', c ? `#/video/${id}/${c.id}` : `#/video/${id}`); // без hashchange: иначе страница откроется заново
    stageBox.classList.toggle('empty', !c); right.classList.toggle('empty', !c); el.checks.hidden = !c;
    peeked = null;
    if (!c) { stage.s = null; stage.clip = null; list(); return; }
    stage.chunks = []; stage.pause = null; stage.windows = []; stage.punches = []; stage.overlays = src.overlays || [];
    stage.setClip(c);
    stage.setBanner(banners.find(b => b.id === c.settings.banner.id) || null);
    stage.setFon(fons.find(f => f.id === c.settings.fon.id) || null);
    stage.setSong(songs.find(m => m.id === c.settings.music.id) || null); stage.setLogo(logos.find(x => x.id === c.settings.logo.id) || null);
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
    if (c) return c === clip ? stage.seekSource(t) : open(c);
    const i = src.clips.length ? -1 : src.moments.findIndex(m => t >= m.start && t <= m.end);
    if (i >= 0) { picked.has(i) ? picked.delete(i) : picked.add(i); list(); drawTape(); }
  });
  el.tape.title = 'Нажми на вырезанный кусок, чтобы открыть его';

  // ---------- точная подрезка ----------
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
    for (const [w0, w1] of checks.windows) { if (stage.banner) { const p = px(clip.start + stage.toBase(w0) * stage.speed); x.fillStyle = '#e08a00'; x.fillRect(p, H - 4, Math.max(5, px(clip.start + stage.toBase(w1) * stage.speed) - p), 4); } }
    x.fillStyle = '#00a651'; for (const p of [a, b]) { x.beginPath(); x.roundRect(p - 4, 0, 8, H, 3); x.fill(); }
    x.fillStyle = '#14201b'; x.fillRect(px(video.currentTime) - 1, 0, 2, H);
  }
  const zt = e => zr[0] + e.offsetX / zoom.clientWidth * (zr[1] - zr[0]);
  zoom.addEventListener('pointerdown', e => {
    const t = zt(e), tol = 12 / zoom.clientWidth * (zr[1] - zr[0]);
    stage.stop();
    grab = Math.abs(t - clip.start) < tol ? 'start' : Math.abs(t - clip.end) < tol ? 'end' : null;
    if (grab) zoom.setPointerCapture(e.pointerId); else stage.seekSource(Math.min(clip.end - .05, Math.max(clip.start, t)));
  });
  zoom.addEventListener('pointermove', e => {
    if (!grab) { const t = zt(e), tol = 12 / zoom.clientWidth * (zr[1] - zr[0]); zoom.style.cursor = clip && (Math.abs(t - clip.start) < tol || Math.abs(t - clip.end) < tol) ? 'ew-resize' : 'pointer'; return; }
    const t = Math.round(Math.min(zr[1], Math.max(zr[0], zt(e))) * 10) / 10;
    if (grab === 'start') clip.start = Math.min(t, clip.end - 1); else clip.end = Math.max(t, clip.start + 1);
    stage.seekSource(grab === 'start' ? clip.start : Math.max(clip.start, clip.end - .1));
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
    if (el.left.contains(document.activeElement) && ['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
    if (building) return fill(el.left, building);
    fill(el.left, src.clips.length > 0 ? clipList() : momentList());
  }
  function peek(m) { // посмотреть кусок, не создавая ролик
    if (peeked === m) return stage.toggle();
    peeked = m; clip = null;
    stageBox.classList.remove('empty'); el.trim.hidden = true; right.classList.add('empty'); el.checks.hidden = true;
    stage.setBanner(null); stage.setSong(null); stage.setLogo(null); stage.pause = null; stage.windows = []; stage.overlays = []; stage.chunks = [];
    stage.setClip({ start: m.start, end: m.end, settings: merge(meta.defaults, {}) });
    stage.toggle();
  }
  async function dropMoment(m, reason) {
    if (!reason) return;
    const i = src.moments.indexOf(m), keep = new Set([...picked].map(k => src.moments[k]));
    src.moments = src.moments.filter(x => x !== m);
    await api('POST', `/api/sources/${id}/drop`, { start: m.start0 ?? m.start, reason });
    picked = new Set(src.moments.flatMap((x, k) => keep.has(x) ? [k] : []));
    document.activeElement?.blur();
    if (peeked === m) { stage.stop(); peeked = null; if (src.moments.length) peek(src.moments[Math.min(i, src.moments.length - 1)]); }
    list(); drawTape();
  }
  function nudge(k, d) {
    const m = peeked, v = Math.round((m[k] + d) * 100) / 100;
    if (k === 'start' ? v < 0 || v > m.end - 1 : v > src.duration || v < m.start + 1) return;
    m.start0 ??= m.start; m[k] = v; stage.stop();
    stage.setClip({ start: m.start, end: m.end, settings: stage.s });
    if (k === 'end') stage.seek(stage.length - 1.5);
    list(); drawTape();
  }
  function keys(e) { // разбор моментов с клавиатуры
    if (building || ((clip || src.clips.length) && !src.showMoments) || !src.moments.length || e.ctrlKey || e.metaKey || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    const i = src.moments.indexOf(peeked), key = e.code;
    if (key === 'ArrowDown' || key === 'ArrowUp') { e.preventDefault(); peek(src.moments[Math.min(src.moments.length - 1, Math.max(0, i + (key === 'ArrowDown' ? 1 : -1)))]); list(); document.querySelector('#moments .on')?.scrollIntoView({ block: 'nearest' }); }
    else if (key === 'Space' && e.target !== canvas) { e.preventDefault(); if (i >= 0) stage.toggle(); else peek(src.moments[0]); list(); }
    else if (key === 'KeyA' && i >= 0) { picked.has(i) ? picked.delete(i) : picked.add(i); list(); drawTape(); }
    else if (key === 'KeyX' && i >= 0) { const s = document.querySelector('#moments .on .drop-why'); s?.focus(); s?.showPicker?.(); }
  }
  addEventListener('keydown', keys);
  // ---------- истории ----------
  function build(spec, title) {
    const chosen = src.clips.length && !src.showMoments ? src.clips : src.moments.map((m, i) => ({ ...m, off: !picked.has(i) }));
    building = storyForm({
      spec, title, parent: src, rubrics: mainLang() === 'ru' ? meta.rubrics : meta.rubrics_en,
      candidates: chosen.map(c => ({ start: c.start, end: c.end, label: c.title || c.text || '', on: !c.off })),
      play: p => peek({ start: p.start, end: p.end }),
      close: () => { building = null; if (!clip && src.clips.length) open(src.clips[0]); else list(); },
      suggest: () => api('POST', `/api/sources/${id}/story/suggest`),
      submit: async body => {
        await save.flush();
        const s = await api('POST', `/api/sources/${id}/story`, { ...body, settings: clip?.settings || src.clips[0]?.settings || templates.at(-1)?.settings || {} });
        dispatchEvent(new Event('jobs')); toast('Склеиваю историю. Она появится в списке видео');
        location.hash = '#/'; return s;
      } });
    list();
  }
  async function rebuild() {
    const parent = await api('GET', `/api/sources/${src.parent}`).catch(() => { throw new Error('Исходное видео удалено, историю уже не пересобрать'); });
    building = storyForm({ spec: src.story, title: '', parent, edit: true, rubrics: mainLang() === 'ru' ? meta.rubrics : meta.rubrics_en, candidates: src.story.parts.map(p => ({ ...p, label: '', on: true })),
      close: () => { building = null; list(); },
      submit: async body => { await save.flush(); await api('PUT', `/api/sources/${id}/story`, { ...body, settings: { ads: src.story.ads, split: { face: src.story.cam || [0, 0, 1, 1] }, layout: src.story.cam ? 'split' : 'blur' } });
        dispatchEvent(new Event('jobs')); toast('Пересобираю историю'); location.hash = '#/'; } });
    list();
  }
  function finder() {
    const num = (k, label) => h('label', {}, label, h('input', { type: 'number', min: k === 'count' ? 1 : 5, max: k === 'count' ? 40 : 180, value: len[k], onchange: e => { len[k] = +e.target.value; } }));
    return h('div', { class: 'finder' }, h('div', { class: 'row' }, num('min_len', 'От, сек'), num('max_len', 'До, сек'), num('count', 'Сколько')),
      h('button', { onclick: act(async () => { src.moments = await api('POST', `/api/sources/${id}/moments`, len); picked = new Set(src.moments.map((_, i) => i)); src.showMoments = true; list(); drawTape(); }) }, 'Найти заново'));
  }
  function momentList() {
    const n = picked.size, chatIn = h('input', { type: 'file', accept: '.json,.txt', class: 'sr', onchange: async () => {
      try { const x = await api('PUT', `/api/sources/${id}/chat`, chatIn.files[0]); toast(`Чат загружен: ${plural(x.count, 'сообщение', 'сообщения', 'сообщений')}`); await reload(); } catch (e) { toast(e.message, true); } } });
    const how = ['громкости', src.transcript === 'ready' && 'речи', src.chat && 'реакциям чата'].filter(Boolean);
    return [h('h2', {}, 'Яркие моменты'),
      h('p', { class: 'mute' }, src.kind === 'film' ? 'Нашли по сценам: плотный диалог, быстрый монтаж, острые реплики.' : src.has_audio || src.chat ? `Нашли по ${how.join(how.length > 2 ? ', ' : ' и ')}.` : 'В видео нет звука, поэтому куски взяты подряд.'),
      h('div', { class: 'items', id: 'moments' }, src.moments.map((m, i) => h('div', { class: 'item' + (peeked === m ? ' on' : '') },
        h('input', { type: 'checkbox', checked: picked.has(i), 'aria-label': `Взять ${time(m.start)}`, onchange: e => { e.target.checked ? picked.add(i) : picked.delete(i); e.target.blur(); list(); drawTape(); } }),
        h('button', { class: 'peek', title: 'Посмотреть', onclick: () => { peek(m); list(); } }, h('b', {}, `${time(m.start)} – ${time(m.end)}`), m.why?.length ? h('span', { class: 'why' }, m.why.join(', ')) : null,
          h('small', {}, m.reject ? `Не брать: ${m.reject}` : m.reason || m.text || `пик на ${time(m.peak)}`), src.map && h('small', { class: 'mute' }, `в записи ${inRecord(m.start)}`), m.hint && !m.reason && h('small', {}, m.hint), m.see && h('small', {}, `На экране: ${m.see}`), m.taste && h('small', {}, m.taste > 0 ? `Похожие у тебя заходили: +${m.taste}` : `Похожие заходили хуже: ${m.taste}`), m.split && h('small', { class: 'warnt full' }, `Мнения разошлись (${m.by}): ${m.split}`), m.eyes && !m.reject && h('small', { class: 'warnt' }, 'Проверь сам: непонятно, что случилось')),
        h('span', { class: 'heat', title: `Сила момента: ${m.score} из 100${m.by ? `, оценил ${m.by}` : ''}`, style: `--v:${m.score}%` }),
        h('select', { class: 'drop-why', 'aria-label': 'Отбросить момент', title: 'Отбросить (X)', onchange: act(async e => { await dropMoment(m, e.target.value); }) }, h('option', { value: '' }, '✕'), Object.entries(meta.reasons).map(([k, t]) => h('option', { value: k }, t)))))),
      src.moments.length ? h('p', { class: 'mute keys' }, 'Клавиши: стрелки — выбрать, пробел — смотреть, A — взять или снять, X — отбросить') : null,
      peeked && h('div', { class: 'row nudge' }, [['start', 'Начало'], ['end', 'Конец']].map(([k, t]) => h('span', {}, t, [-.5, .5].map(d => h('button', { onclick: () => nudge(k, d) }, d < 0 ? '−0,5' : '+0,5'))))),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: vary, onchange: e => { vary = e.target.checked; localStorage.vary = vary ? '1' : '0'; e.target.blur(); } }), 'Разный стиль у каждого ролика'),
      h('button', { class: 'main', disabled: !n, onclick: act(() => create([...picked].sort((a, b) => a - b).map(i => src.moments[i]))) }, n ? `Создать ${plural(n, 'ролик', 'ролика', 'роликов')}` : 'Отметь моменты'),
      n > 1 && h('button', { onclick: () => build() }, 'Склеить в историю'),
      src.transcript === 'ready' && h('button', { disabled: src.judging, title: 'Смотрят кадры, слушают звук, читают речь и чат', onclick: act(async () => { await api('POST', `/api/sources/${id}/judge`); src.judging = true; dispatchEvent(new Event('jobs')); list(); }) }, src.judging ? 'Нейросети смотрят…' : 'Оценить нейросетями'),
      src.judge_error && h('p', { class: 'err' }, src.judge_error),
      finder(),
      h('label', { class: 'btn quietish' }, src.chat ? `Чат: ${plural(src.chat, 'сообщение', 'сообщения', 'сообщений')}, заменить` : 'Добавить чат стрима', chatIn),
      h('button', { class: 'quiet', onclick: act(() => create([{ start: 0, end: Math.min(30, src.duration) }])) }, 'Вырезать вручную'), src.clips.length ? h('button', { class: 'quiet', onclick: () => { src.showMoments = false; open(clip || src.clips[0]); } }, 'К роликам') : null];
  }
  function clipList() {
    if (src.showMoments) return momentList();
    const todo = src.clips.filter(c => ['draft', 'error'].includes(c.status));
    return [h('h2', {}, src.story ? 'История' : 'Ролики'),
      h('div', { class: 'items' }, src.clips.map(c => h('button', { class: 'item clip' + (c === clip ? ' on' : ''), onclick: () => open(c) },
        h('span', {}, h('b', {}, c.title), h('small', {}, `${time(c.start)} – ${time(c.end)}`)), h('span', { class: 'st ' + c.status }, NAMES[c.status])))),
      h('button', { class: 'main', disabled: !todo.length, onclick: act(async () => { await render(todo.map(c => c.id)); }) }, todo.length ? `Собрать ${plural(todo.length, 'ролик', 'ролика', 'роликов')}` : 'Все ролики собраны'),
      src.clips.some(c => c.status === 'done') ? h('a', { class: 'btn', href: '#/publish' }, 'К публикации') : null,
      src.story ? h('button', { onclick: act(rebuild) }, 'Изменить историю') : src.clips.length > 1 && h('button', { onclick: () => build() }, 'Склеить в историю'),
      !src.story && h('button', { class: 'quiet', onclick: () => { src.showMoments = true; picked = new Set(); list(); } }, 'Добавить моменты')];
  }
  async function create(moments) {
    const base = clip ? { settings: clip.settings } : templates.length && src.kind !== 'film' ? { settings: templates.at(-1).settings } : {}; // оформление стримов фильму не подходит
    const made = await api('POST', `/api/sources/${id}/clips`, { moments: moments.map(m => ({ start: m.start, end: m.end, card: m.card, was: m.start0 })), ...base, vary });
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
          s === 'done' ? h('button', { onclick: act(async () => { const x = await api('POST', `/api/clips/${clip.id}/export`); toast(`Ролик и памятка лежат в ${x.folder}`); }) }, 'В папку') : null,
          s === 'done' && clip.clean ? h('a', { class: 'btn', href: `/media/clip/${clip.id}/download?clean=true` }, 'Без мата') : null,
          h('button', { class: 'quiet danger', onclick: act(async () => { if (!confirm(`Удалить «${clip.title}»?`)) return; const c = clip; save.flush(); await api('DELETE', `/api/clips/${c.id}`); src.clips = src.clips.filter(k => k !== c); clip = null; await open(src.clips[0] || null); }) }, 'Удалить')),
        clip.error ? h('p', { class: 'err' }, clip.error) : '');
    }
  }
  const TABS = { frame: 'Кадр', banner: 'Баннер', captions: 'Субтитры', hook: 'Текст', music: 'Звук', brand: 'Бренд', style: 'Шаблоны' };
  function tabs() {
    fill(el.tabs, ...Object.entries(TABS).map(([k, n]) => h('button', { role: 'tab', 'aria-selected': String(k === tab), onclick: () => { tab = k; tabs(); } }, n)));
    panel();
  }
  const inRecord = t => { const g = (src.map || []).find(g => t >= g.t0 && t <= g.t1); return g ? time(g.start + t - g.t0) : ''; }; // где это в настоящей записи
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
    el.trim.hidden = false; stage.peekOutro = tab === 'brand';
    const s = S(), P = {
      frame: () => [choice(LAYOUTS, s, 'layout', () => { if (s.layout === 'fon' && !stage.fon && fons[0]) pickFon(fons[0]); }),
        s.layout === 'blur' && range('Приближение', s, 'zoom', 1, Math.max(1.05, src.width / src.height * 16 / 9), .01, v => '×' + v.toFixed(2)),
        s.layout === 'fon' && fonPanel(s.fon),
        needFace(s) && [h('p', { class: 'mute' }, 'Обведи вебку:'), rects([s.split.face], true),
          h('div', { class: 'row' }, !src.story && h('button', { onclick: act(async () => { const c = clip, top = s.layout === 'cam' ? 1 : s.split.ratio, x = await api('POST', `/api/sources/${id}/face`, { aspect: 1080 / (1920 * top) }); if (c !== clip) return; s.split.face = x.face; touched(); panel(); }) }, 'Найти лицо'), remember({ face: s.split.face }))],
        ['split', 'fon'].includes(s.layout) && [range(needFace(s) ? 'Высота вебки' : 'Высота видео', s.split, 'ratio', .2, .7, .01, pct), choice(needFace(s) ? { top: 'Вебка сверху', bottom: 'Вебка снизу' } : { top: 'Видео сверху', bottom: 'Видео снизу' }, s.split, 'pos'),
          !needFace(s) && h('button', { onclick: () => { s.split.ratio = Math.round(Math.min(.7, Math.max(.2, 9 / 16 * src.height / src.width)) * 100) / 100; touched(); panel(); } }, 'Показать кадр без обрезки')],
        s.layout === 'crop' && [range('Приближение', s, 'zoom', 1, 2.5, .01, v => '×' + v.toFixed(2)),
          src.inner < 1 && h('button', { onclick: () => { s.zoom = Math.ceil(100 / src.inner) / 100; touched(); panel(); } }, 'Убрать чёрные полосы'),
          h('button', { onclick: act(async () => { const c = clip, x = await api('POST', `/api/clips/${c.id}/follow`); if (c !== clip) return; s.follow = x.follow; touched(); panel(); toast(x.follow.length > 1 ? `Кадр будет держать героя: ${plural(x.follow.length, 'план', 'плана', 'планов')}` : 'Герой всё время в одном месте'); }) }, s.follow.length ? 'Найти героя заново' : 'Держать героя в кадре'),
          s.follow.length ? h('button', { class: 'quiet', onclick: () => { s.follow = []; touched(); panel(); } }, 'Двигать кадр вручную') : null],
        ((s.layout === 'crop' && !s.follow.length) || s.layout === 'split' || (s.layout === 'fon' && s.fon.top === 'full') || (s.layout === 'blur' && s.zoom > 1)) && range('Что в центре кадра', s, 'crop_x', 0, 1, .01, v => v < .47 ? 'левее' : v > .53 ? 'правее' : 'центр'),
        !src.story && h('details', { open: s.ads.length > 0 }, h('summary', {}, s.ads.length ? `Чужая реклама закрыта: ${s.ads.length}` : 'Закрыть чужую рекламу'),
          h('p', { class: 'mute' }, 'Обведи баннеры, которые висят на записи: в ролике они будут размыты.'), rects(s.ads, false),
          s.ads.length ? remember({ ads: s.ads }) : null, s.ads.length ? h('button', { class: 'quiet', onclick: () => { s.ads.length = 0; touched(); panel(); } }, 'Убрать все рамки') : null),
        qualityNote(s), h('details', { open: s.look.clean || s.look.sharp > 0 }, h('summary', {}, 'Чёткость и шум'), range('Резкость', s.look, 'sharp', 0, 1, .05, v => v ? pct(v) : 'не трогать'), toggle('Убрать шум и квадраты сжатия', s.look, 'clean'), h('p', { class: 'mute' }, 'Видно только в собранном ролике. Резкости хватает 30–50%, больше уже режет глаз.')),
        src.transcript === 'ready' && [toggle('Вырезать паузы в речи', s, 'tight', () => setTimeout(panel, 400)), s.tight && h('p', { class: 'mute' }, checks.cuts ? `Убрал ${(clip.end - clip.start - checks.cuts.at(-1).t1).toFixed(1).replace('.', ',')} сек молчания. Паузы, где стреляют или кричат, оставил.` : 'Лишних пауз здесь нет.')],
        toggle('Приближать на сильных фразах', s.punch, 'on', panel), s.punch.on && h('p', { class: 'mute' }, checks.punches?.length ? `Приближу ${plural(checks.punches.length, 'раз', 'раза', 'раз')}: ${checks.punches.map(t => time(t)).join(', ')}` : 'Резких мест в этом куске пока не видно.'),
        s.punch.on && h('div', { class: 'field' }, h('span', {}, 'Звук на приближении'), h('div', { class: 'row' }, h('button', { onclick: act(async () => { const x = await pickSound('sfx', 'Звук на приближении'); if (!x) return; sound(x); s.sfx.id = x.id; touched(); panel(); }) }, sfx.find(x => x.id === s.sfx.id)?.name || 'Выбрать звук'), s.sfx.id && h('button', { class: 'quiet', onclick: () => { s.sfx.id = null; touched(); panel(); } }, 'Без звука'))),
        toggle('Полоса прогресса', s.bar, 'on', panel), s.bar.on && color('Цвет полосы', s.bar, 'color'),
        range('Скорость', s, 'speed', .75, 2, .05, v => '×' + v.toFixed(2), () => { trim(); }),
        range('Громкость исходника', s, 'volume', 0, 2, .05, pct),
        toggle('Выровнять громкость ролика', s, 'loud'),
        h('div', { class: 'field' }, h('span', {}, 'Кадров в секунду'), choice({ 30: '30', 60: '60' }, s, 'fps')),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: stage.guides, onchange: e => { stage.guides = e.target.checked; } }), 'Показывать, где кнопки соцсети закроют кадр')],
      banner: () => bannerPanel(s.banner),
      captions: () => captionsPanel(s.captions),
      hook: hookPanel,
      music: musicPanel,
      brand: brandPanel,
      style: stylePanel,
    };
    fill(el.panel, profileRow(), ...P[tab]().flat(9).filter(Boolean));
  }

  const needFace = s => ['split', 'cam'].includes(s.layout) || (s.layout === 'fon' && s.fon.top !== 'full');
  function qualityNote(s) { // во сколько раз растянут исходник
    const vw = src.width, vh = src.height, top = 1920 * s.split.ratio, f = s.split.face;
    const k = { crop: Math.max(1080 / vw, 1920 / vh) * s.zoom, cam: Math.max(1080 / f[2] / vw, 1920 / f[3] / vh), blur: Math.min(1080 / vw, 1920 / vh) * s.zoom,
      split: Math.max(1080 / f[2] / vw, top / f[3] / vh), fon: needFace(s) ? Math.max(1080 / f[2] / vw, top / f[3] / vh) : Math.max(1080 / vw, top / vh) }[s.layout];
    if (!(k > 1.7) || (needFace(s) && blankFace(f))) return null;
    return h('p', { class: 'mute' }, `${needFace(s) ? 'Вебка растянута' : 'Кадр растянут'} в ${k.toFixed(1).replace('.', ',')} раза: исходник ${vw}×${vh}. `, Math.min(vw, vh) <= 1080 && src.url ? ['Будет чётче, если видео есть в 1440p или 4K: выбери качество в ', h('a', { href: '#/settings' }, 'Настройках'), ' и скачай заново.'] : 'Чётче сделает только исходник крупнее.');
  }

  function profileRow() {
    const p = profile();
    return h('div', { class: 'profile' }, h('label', { class: 'field' }, h('span', {}, 'Для кого ролик'),
      h('select', { onchange: e => applyProfile(meta.profiles.find(x => x.id === e.target.value)) }, h('option', { value: '' }, 'Без заказчика'),
        meta.profiles.map(x => h('option', { value: x.id, selected: x.id === s_profile() }, x.name)))),
      p && h('p', { class: 'mute' }, [p.rate, p.note, p.contact && `Связь: ${p.contact}`, p.case && 'Сайт с кейсами: TikTok такую рекламу запрещает, аккаунт могут снести'].filter(Boolean).map(t => t.replace(/\.$/, '')).join('. ') + '.'), p && h('p', { class: 'mute' }, p.checked ? `Правила сверены ${p.checked}. ` : `Правила ещё не сверяли (${p.source}). `, h('a', { href: '#/clients' }, 'Карточка заказчика')), p && h('label', { class: 'field' }, h('span', {}, 'Собрать этот же ролик ещё для кого-то'), h('select', { onchange: act(async e => { if (!e.target.value) return; await save.flush(); const c = await api('POST', `/api/clips/${clip.id}/copy`, { profile: e.target.value }); src.clips.push(c); const card = meta.profiles.find(x => x.id === c.settings.profile); await open(c); applyProfile(card); toast(`Копия для ${card.name} готова, выбери её баннер`); }) }, h('option', { value: '' }, 'Выбери заказчика'), meta.profiles.filter(x => x.id !== p.id).map(x => h('option', { value: x.id }, x.name)))));
  }
  function remember(what) { // чтобы не обводить одно и то же в каждом ролике
    const w = people.find(x => x.id === src.streamer);
    return w ? h('button', { class: 'quiet', onclick: act(async () => { Object.assign(w, await api('PATCH', `/api/streamers/${w.id}`, what)); toast(`Запомнил для «${w.name}»: новые ролики начнутся с этой рамкой`); }) }, `Запомнить для «${w.name}»`) : h('small', {}, 'Выбери стримера сверху, чтобы запомнить рамку для всех его роликов.');
  }
  const s_profile = () => clip.settings.profile;
  function applyProfile(p) {
    const s = S(), b = s.banner;
    if (p?.game_share && s.layout !== 'crop') { s.layout = 'split'; s.split.ratio = Math.min(s.split.ratio, Math.floor((1 - p.game_share) * 100) / 100); }
    s.profile = p?.id || null;
    if (p) {
      if (p.no_banner) { b.id = null; stage.setBanner(null); }
      if (p.mode) {
        b.where = p.mode === 'early' ? 'early' : 'middle'; b.repeat = ['middle', 'early'].includes(p.mode);
        if (!(b.mode === 'pause' && ['middle', 'early'].includes(p.mode))) b.mode = p.mode; // стоп-кадр этим правилам тоже подходит
        b.dur = p.dur || 0;
      }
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
    if (p.native_min) w = Math.max(w, Math.min(1, n.width / 1080));
    if (p.min_area) w = Math.max(w, Math.min(1, Math.ceil(Math.sqrt(p.min_area / (checks.solid || 1) / (9 / 16 * n.height / n.width)) * 100) / 100));
    if (w !== b.w || b.x < 0 || b.x + w > 1) { b.w = Math.min(1, w); b.x = Math.round((1 - b.w) / 2 * 1000) / 1000; }
    const tall = b.w * 9 / 16 * n.height / n.width;
    b.y = Math.max(0, Math.min(b.y, 1 - tall));
    if (p.clear_icons) { // уводим из-под кнопок: левее и выше подписи
      const [top, low, side] = p.platforms.map(k => meta.safe[k]).reduce((a, z) => a.map((v, i) => Math.max(v, z[i])));
      b.w = Math.min(b.w, 1 - side); b.x = Math.max(0, Math.min(b.x, 1 - side - b.w));
      const hh = b.w * 9 / 16 * n.height / n.width;
      b.y = Math.round(Math.max(top + .005, Math.min(b.y, 1 - low - .005 - hh)) * 1000) / 1000;
    }
  }

  function bannerPanel(b) {
    const cur = stage.banner, add = h('input', { type: 'file', accept: '.png,.jpg,.jpeg,.webp,.gif,.mp4,.mov,.webm', hidden: true, onchange: async e => {
      try { for (const f of e.target.files) { const n = await api('PUT', `/api/banners/upload?name=${encodeURIComponent(f.name)}`, f); banners.unshift(n); pick(n); } } catch (err) { toast(err.message, true); } } });
    const pick = n => {
      b.id = n?.id || null; stage.setBanner(n);
      if (n?.look) Object.assign(b, structuredClone(n.look));
      else if (n) { const tall = n.height / n.width * 9 / 16; if (b.w * tall > .6) b.w = Math.round(.5 / tall * 100) / 100; b.x = Math.round((1 - b.w) / 2 * 1000) / 1000; b.y = Math.min(b.y, Math.max(0, .8 - b.w * tall)); }
      if (n) fit(profile());
      touched(); panel();
    };
    return [h('div', { class: 'shelf' }, h('button', { class: 'none', 'aria-pressed': String(!cur), onclick: () => pick(null) }, 'Без баннера'),
      banners.map(n => h('button', { 'aria-pressed': String(cur?.id === n.id), title: n.name, onclick: () => pick(n) }, thumb(n))),
      h('label', { class: 'add' }, 'Загрузить', add)),
    cur ? [h('p', { class: 'mute' }, 'Двигай баннер прямо в кадре, тяни за угол, чтобы изменить размер.'),
      range('Ширина', b, 'w', .1, 1.2, .01, pct),
      h('div', { class: 'choice' }, [['Сверху', 0], ['По центру', .5], ['Снизу', 1]].map(([n, k]) => h('button', { onclick: () => { const [a, z] = stage.safe, hh = b.w * 9 / 16 * cur.height / cur.width; b.x = Math.round((1 - b.w) / 2 * 1000) / 1000; b.y = Math.round(Math.max(0, a + (1 - a - z - hh) * k) * 1000) / 1000; touched(); } }, n))),
      h('div', { class: 'field' }, h('span', {}, 'Когда показывать'), choice(MODES, b, 'mode')),
      b.mode === 'pause' && [h('p', { class: 'mute' }, 'Ролик замрёт, баннер проиграется целиком, потом ролик продолжится. Так баннер заметнее всего.'), toggle('Найти место самому: на стыке или в паузе речи', b, 'auto', panel),
        b.auto && choice({ middle: 'В середине', early: 'В начале' }, b, 'where'), h('div', { class: 'field' }, h('span', {}, 'Что со стоп-кадром'), choice(STOPS, b, 'stop'))],
      b.mode === 'every' && range('Раз в сколько секунд', b, 'gap', 5, 60, 1, v => v + ' сек'),
      (b.mode === 'once' || b.mode === 'every' || (b.mode === 'pause' && !b.auto)) && range('С какой секунды', b, 'at', 0, Math.max(1, Math.floor(stage.base)), .5, v => v + ' сек'),
      b.mode !== 'full' && range('Сколько секунд', b, 'dur', 0, 20, .5, v => v ? v + ' сек' : cur.duration ? `как в файле, ${cur.duration.toFixed(1)}` : '5 сек'),
      cur.has_audio ? [toggle('Звук баннера', b, 'sound', panel), b.sound && range('Громкость баннера', b, 'volume', .1, 2, .05, pct), b.sound && b.mode !== 'pause' && toggle('Приглушать исходник, пока звучит баннер', b, 'duck')] : null,
      toggle('Вырезать однотонный фон', b, 'chroma', panel), b.chroma && [color('Цвет фона', b, 'chroma_color'), range('Сколько вырезать', b, 'chroma_sim', .05, .45, .01, pct)],
      b.mode !== 'full' && h('div', { class: 'field' }, h('span', {}, 'Как появляется'), choice(ENTER, b, 'enter', () => { b.fade = b.enter !== 'none'; })),
      h('div', { class: 'field' }, h('span', {}, 'Движение'), choice(IDLE, b, 'idle')),
      h('details', { open: b.radius > 0 || b.border > 0 || b.opacity < 1 }, h('summary', {}, 'Углы, рамка, прозрачность'), range('Скругление углов', b, 'radius', 0, .5, .01, v => v ? pct(v * 2) : 'нет'), range('Рамка', b, 'border', 0, 30, 1, v => v ? v + ' px' : 'нет', () => {}), color('Цвет рамки', b, 'border_color'), range('Непрозрачность', b, 'opacity', .2, 1, .05, pct)),
      h('div', { class: 'row' }, h('button', { onclick: act(async () => { const { id: _, ...look } = b; Object.assign(cur, await api('PATCH', `/api/banners/${cur.id}`, { look })); toast('Запомнил: этот баннер всегда будет вставать так же'); panel(); }) }, 'Запомнить для этого баннера'), cur.look && h('button', { class: 'quiet', onclick: act(async () => { await api('PATCH', `/api/banners/${cur.id}`, { look: null }); cur.look = null; panel(); toast('Забыл настройки баннера'); }) }, 'Забыть'))] : h('p', { class: 'mute' }, 'Выбери баннер или загрузи свой: картинку, GIF или видео.')];
  }

  const fontPick = o => h('div', { class: 'field' }, h('span', {}, 'Шрифт'), choice(Object.fromEntries(Object.entries(FONTS).map(([k, f]) => [k, f.name])), o, 'font'));
  const mainLang = () => src.heard || src.lang || people.find(x => x.id === src.streamer)?.lang || meta.language || 'ru';
  function translation() { // такой же ролик для зрителей на другом языке
    const now = clip.lang || mainLang(), to = h('select', { 'aria-label': 'На какой язык' }, Object.entries(meta.langs).filter(([k]) => k !== now).map(([k, t]) => h('option', { value: k, selected: k === (now === 'ru' ? 'en' : 'ru') }, t)));
    return h('details', {}, h('summary', {}, 'Сделать такой же на другом языке'), h('p', { class: 'mute' }, 'Появится копия ролика: субтитры, надпись, концовка, название и описание на новом языке. Голос останется прежним. Нужна подключённая нейросеть.'),
      h('div', { class: 'row' }, to, h('button', { onclick: act(async () => { await save.flush(); toast('Перевожу, это до минуты'); const c = await api('POST', `/api/clips/${clip.id}/translate`, { to: to.value }); src.clips.push({ ...c, settings: merge(meta.defaults, c.settings) }); await open(src.clips.at(-1)); toast('Готово: проверь перевод во вкладке «Субтитры»'); }) }, 'Перевести')));
  }
  const textStyle = o => [
    fontPick(o),
    range('Размер', o, 'size', 50, 220, 2, v => v),
    h('div', { class: 'row' }, color('Текст', o, 'color'), o.style === 'box' && color('Плашка', o, 'box_color'), (o.style === 'karaoke' || o === S().hook) && color(o === S().hook ? 'Главное слово' : 'Текущее слово', o, 'accent')),
    h('div', { class: 'field' }, h('span', {}, 'Вид'), choice(o === S().captions ? { karaoke: 'Подсветка слова', word: 'По одному слову', bold: 'С обводкой', box: 'На плашке' } : { box: 'На плашке', bold: 'С обводкой' }, o, 'style', panel)),
    h('div', { class: 'field' }, h('span', {}, 'Как появляется'), choice(ANIM, o, 'anim'))];

  function captionsPanel(o) {
    const st = src.transcript;
    if (!src.has_audio) return [h('p', { class: 'mute' }, 'В этом видео нет звука, распознавать нечего.')];
    if (st !== 'ready') return [h('p', {}, st === 'running' ? 'Речь распознаётся, это видно в задачах сверху.' : 'Чтобы сделать субтитры, нужно распознать речь. Всё считается на этом компьютере.'),
      src.transcript_error && h('p', { class: 'err' }, src.transcript_error),
      st !== 'running' && h('button', { class: 'main', onclick: act(async () => { await api('POST', `/api/sources/${id}/transcribe`); src.transcript = 'running'; dispatchEvent(new Event('jobs')); panel(); }) }, 'Распознать речь')];
    const inputs = [];
    const send = act(async () => { await save.flush(); stage.chunks = await api('PUT', `/api/clips/${clip.id}/captions`, { texts: inputs.map(i => i.value) }); clip.settings.captions.chunks = stage.chunks; clip.status = 'draft'; bar(); });
    const mat = S().mat;
    return [toggle('Показывать субтитры', o, 'on', panel), translation(), toggle('Закрывать мат звёздочками', mat, 'mask'),
      h('div', { class: 'field' }, h('span', {}, 'Запикивать мат в звуке'), choice({ youtube: 'Отдельная версия для YouTube', always: 'Всегда', off: 'Нет' }, mat, 'clean')), o.on && [...textStyle(o), toggle('Заглавными буквами', o, 'upper'),
      h('div', { class: 'field' }, h('span', {}, 'Текст: поправь ошибки, пустую строку не покажем')),
      !src.story && h('button', { onclick: act(async () => { await save.flush(); toast('Слушаю этот кусок лучшей моделью. В первый раз она скачается, это 1,6 ГБ'); const c = clip, got = await api('POST', `/api/clips/${c.id}/refine`); c.settings.captions.chunks = null; c.status = 'draft'; if (c === clip) { stage.chunks = got; bar(); check(); panel(); } toast('Субтитры распознаны заново'); }) }, 'Распознать точнее'),
      stage.chunks.length > 0 && h('button', { onclick: act(async () => { await save.flush(); toast('Сверяю текст, это до минуты'); const c = clip, got = await api('POST', `/api/clips/${c.id}/tidy`); c.settings.captions.chunks = got; c.status = 'draft'; if (c === clip) { stage.chunks = got; bar(); panel(); } toast('Готово. Пробеги глазами: нейросеть могла не расслышать'); }) }, 'Исправить ошибки нейросетью'),
      stage.chunks.length ? h('div', { class: 'lines' }, stage.chunks.map(c => { const i = h('input', { value: c.text, onfocus: () => { stage.stop(); stage.seekSource(c.s + .05); }, onchange: send }); inputs.push(i); return h('label', {}, h('small', {}, time(Math.max(0, (c.s - clip.start) / stage.speed), true)), i); }))
        : h('p', { class: 'mute' }, 'В этом куске речи не нашлось.'),
      clip.settings.captions.chunks && h('button', { class: 'quiet', onclick: act(async () => { stage.chunks = await api('PUT', `/api/clips/${clip.id}/captions`, { texts: null }); clip.settings.captions.chunks = null; panel(); }) }, 'Вернуть как распознано')]];
  }

  function stylePanel() {
    const name = h('input', { placeholder: 'CS2 + TopSkin', 'aria-label': 'Название шаблона' });
    return [h('div', { class: 'looks' }, LOOKS.map(l => h('button', { class: 'idea', onclick: () => { if (l.needs === 'fon' && !fons.length) return toast('Сначала нарисуй или загрузи залипалку в разделе «Материалы»', true); wear(merge(S(), l.set)); } }, l.name, h('small', {}, l.hint)))),
      h('button', { onclick: () => wear(shuffle(S())) }, 'Другие цвета и шрифт'),
      h('p', { class: 'mute' }, 'Шаблон запоминает всё оформление: кадр, баннер, субтитры, бренд, заказчика. Надпись у каждого ролика остаётся своя.'),
      src.clips.length > 1 && h('button', { onclick: act(async () => { await save.flush(); const r = await api('POST', `/api/clips/${clip.id}/apply-style`); await refresh(); toast(`Оформление перенесено: ${plural(r.count, 'ролик', 'ролика', 'роликов')}`); }) }, 'Применить ко всем роликам этого видео'),
      h('div', { class: 'row' }, name, h('button', { onclick: act(async () => { if (!name.value.trim()) throw new Error('Дай шаблону название'); templates.push(await api('POST', '/api/templates', { name: name.value, settings: S() })); panel(); toast('Шаблон сохранён'); }) }, 'Сохранить')),
      templates.map(t => h('div', { class: 'tpl' }, h('b', {}, t.name),
        h('button', { onclick: () => wear(merge(meta.defaults, t.settings)) }, 'Применить'),
        h('button', { class: 'quiet danger', onclick: act(async () => { await api('DELETE', `/api/templates/${t.id}`); templates = templates.filter(x => x !== t); panel(); }) }, 'Удалить')))];
  }

  function brandPanel() {
    const s = S(), g = s.logo, now = brands.find(b => b.default), name = h('input', { value: now?.name || '', placeholder: 'Название канала', 'aria-label': 'Название стиля' });
    const pick = x => { g.id = x?.id || null; stage.setLogo(x); touched(); panel(); };
    const add = h('input', { type: 'file', accept: '.png,.jpg,.jpeg,.webp', hidden: true, onchange: act(async e => { const f = e.target.files[0]; if (!f) return; const x = await api('PUT', `/api/logos/upload?name=${encodeURIComponent(f.name)}`, f); logos.unshift(x); pick(x); }) });
    const area = (o, ph) => h('textarea', { rows: 2, value: o.text, placeholder: ph, oninput: e => { o.text = e.target.value; touched(); } });
    return [
      h('p', { class: 'mute' }, 'Логотип, подпись, цвета и шрифт, по которым узнают канал. Сохрани один раз, и новые ролики будут сразу в этом стиле.'),
      h('div', { class: 'row' }, name, h('button', { class: 'main', onclick: act(async () => { const b = await api('POST', '/api/brands', { name: name.value, settings: s }); brands = [...brands.filter(x => x.id !== b.id).map(x => ({ ...x, default: false })), b]; panel(); toast(`Стиль «${b.name}» сохранён, новые ролики начнутся с него`); }) }, 'Сохранить стиль')),
      brands.map(b => h('div', { class: 'tpl' }, h('b', {}, b.name), h('button', { onclick: () => wear(merge(s, b.settings)) }, 'Надеть'),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: b.default, onchange: act(async e => { brands = await api('PATCH', `/api/brands/${b.id}`, { default: e.target.checked }); panel(); }) }), 'на новые'),
        h('button', { class: 'quiet danger', onclick: act(async () => { if (!confirm(`Удалить стиль «${b.name}»?`)) return; await api('DELETE', `/api/brands/${b.id}`); brands = brands.filter(x => x !== b); panel(); }) }, 'Удалить'))),
      h('h3', {}, 'Цвет картинки'), choice({ null: 'Как есть', ...Object.fromEntries(Object.entries(meta.grades).map(([k, x]) => [k, x.name])) }, s.look, 'grade', () => { if (s.look.grade === 'null') s.look.grade = null; }),
      s.look.grade && range('Сила', s.look, 'power', .1, 1, .05, pct),
      h('h3', {}, 'Логотип'), h('div', { class: 'shelf' }, h('button', { class: 'none', 'aria-pressed': String(!stage.logo), onclick: () => pick(null) }, 'Без логотипа'),
        logos.map(x => h('button', { 'aria-pressed': String(x.id === g.id), title: x.name, onclick: () => pick(x) }, h('img', { src: `/media/logo/${x.id}`, alt: x.name }))), h('label', { class: 'add' }, 'Загрузить', add)),
      stage.logo && [h('p', { class: 'mute' }, 'Двигай логотип в кадре, тяни за угол, чтобы изменить размер.'), range('Размер', g, 'w', .05, .6, .01, pct), range('Непрозрачность', g, 'opacity', .2, 1, .05, pct),
        h('div', { class: 'choice' }, Object.entries(CORNERS).map(([k, n]) => h('button', { 'aria-label': 'Место логотипа ' + n, onclick: () => { const [x, y] = k.split(',').map(Number), hh = stage.logoBox().h / 1920; g.x = Math.round((x < .3 ? x : x > .7 ? x - g.w : .5 - g.w / 2) * 1000) / 1000; g.y = Math.round((y > .5 ? y - hh : y) * 1000) / 1000; touched(); } }, n))),
        h('button', { class: 'quiet danger', onclick: act(async () => { const x = stage.logo; if (!confirm(`Удалить логотип «${x.name}» совсем?`)) return; await api('DELETE', `/api/logos/${x.id}`); logos = logos.filter(k => k !== x); pick(null); }) }, 'Удалить логотип')],
      h('h3', {}, 'Подпись канала'), area(s.tag, '@мойканал'), h('p', { class: 'mute' }, 'Висит весь ролик. Место выбери мышью в кадре.'),
      s.tag.text.trim() ? [range('Размер', s.tag, 'size', 24, 110, 2, v => v), range('Непрозрачность', s.tag, 'opacity', .2, 1, .05, pct), fontPick(s.tag), color('Цвет', s.tag, 'color')] : null,
      h('h3', {}, 'Концовка'), area(s.outro, 'Полный стрим в профиле'), h('p', { class: 'mute' }, 'Плашка выпрыгнет в самом конце и позовёт подписаться.'),
      s.outro.text.trim() ? [range('Сколько секунд', s.outro, 'dur', 1, 6, .5, v => v + ' сек'), range('Высота в кадре', s.outro, 'y', .1, .85, .01, pct), range('Размер', s.outro, 'size', 40, 150, 2, v => v), fontPick(s.outro), h('div', { class: 'row' }, color('Текст', s.outro, 'color'), color('Плашка', s.outro, 'box_color'))] : null];
  }

  function coverBox() {
    const c = clip, s = S(), text = h('input', { value: c.cover?.text ?? s.hook.text.replaceAll('*', ''), maxLength: 60, placeholder: 'Слил всё', 'aria-label': 'Текст обложки' }), grid = h('div', { class: 'covers' });
    const place = h('select', { 'aria-label': 'Где текст' }, [['middle', 'По центру'], ['top', 'Сверху'], ['bottom', 'Снизу']].map(([k, t]) => h('option', { value: k }, t)));
    let list = c.cover ? [c.cover] : [];
    const choose = x => act(async () => { const r = await api('POST', `/api/clips/${c.id}/cover`, { ...(x || {}), text: text.value }); c.cover = r.cover; c.status = r.status; if (c === clip) { bar(); show(); } })();
    const show = () => fill(grid, list.map(x => h('button', { 'aria-pressed': String(c.cover?.file === x.file), onclick: () => choose(x) }, h('img', { src: `/media/cover/${x.file}`, alt: 'Вариант обложки' }))));
    show();
    return h('details', { open: !!c.cover }, h('summary', {}, c.cover ? 'Обложка выбрана' : 'Обложка'), h('p', { class: 'mute' }, 'Программа выберет удачные кадры и напишет текст крупно. На YouTube обложка встанет сама, для этого канал должен быть подтверждён по телефону.'),
      h('label', { class: 'field' }, h('span', {}, 'Текст, 2–4 слова'), text), h('div', { class: 'row' }, place, h('button', { onclick: act(async () => { await save.flush(); toast('Рисую варианты, это несколько секунд'); const v = await api('POST', `/api/clips/${c.id}/covers`, { text: text.value, place: place.value }); list = [...(c.cover ? [c.cover] : []), ...v]; show(); }) }, 'Нарисовать варианты'),
        c.cover && h('button', { class: 'quiet', onclick: () => { list = []; choose(null).then(panel); } }, 'Без обложки')), grid,
      toggle('Вклеить обложку последним кадром', s.cover, 'embed'), h('p', { class: 'mute' }, 'Нужно для TikTok и Instagram: там обложку берут из самого ролика. Кадр держится 0,4 секунды.'));
  }

  function hookPanel() {
    const o = S().hook, area = h('textarea', { rows: 3, value: o.text, placeholder: 'Он не ожидал *такого дропа*', oninput: e => { o.text = e.target.value; touched(); } });
    const ideas = h('div', { class: 'ideas' });
    return [h('label', { class: 'field' }, h('span', {}, 'Надпись, которая за секунду объясняет, что происходит'), area),
      h('p', { class: 'mute' }, 'Главное слово возьми в *звёздочки*, оно будет цветным.'),
      src.transcript === 'ready' && h('button', { onclick: act(async () => {
        const c = clip, x = await api('POST', `/api/clips/${c.id}/ideas`);
        if (c !== clip) return;
        fill(ideas, x.variants.map(v => h('button', { class: 'idea', onclick: () => { o.text = area.value = v.text; touched(); } }, v.text.replaceAll('*', ''), h('small', { class: v.ok ? '' : 'warnt' }, v.ok ? `В речи: «${v.proof}»` : 'Проверь сам: этого нет в речи'))),
          h('button', { class: 'idea', onclick: act(async () => { c.description = [x.caption, x.hashtags.join(' ')].filter(Boolean).join('\n\n'); await api('PATCH', `/api/clips/${c.id}`, { description: c.description }); toast('Описание сохранено, оно ждёт на странице публикации'); }) }, 'Взять описание для поста', h('small', {}, `${x.caption} ${x.hashtags.join(' ')}`)));
      }) }, 'Придумать нейросетью'), ideas,
      coverBox(), ...textStyle(o), range('Сколько секунд держать', o, 'dur', 0, 20, .5, v => v ? v + ' сек' : 'весь ролик')];
  }

  const sound = x => { if (!sfx.some(k => k.id === x.id)) sfx.push(x); }; // звук могли добавить в библиотеку, пока открыт редактор
  function cuesBox() { // звуки в нужных секундах
    const s = S(), at = () => Math.round(Math.min(stage.toBase(stage.t), stage.base - .1) * 10) / 10;
    s.cues.sort((a, b) => a.at - b.at);
    return [h('h3', {}, 'Звуки в ролике'), h('p', { class: 'mute' }, 'Останови ролик в нужном месте и добавь звук: он встанет ровно туда.'),
      s.cues.map(q => { const x = sfx.find(k => k.id === q.id); return h('div', { class: 'cue' }, h('input', { class: 'tc', value: time(q.at, true), 'aria-label': 'Когда', onchange: e => { const v = parseTime(e.target.value); if (v === null || v >= stage.base) { toast('Время должно быть внутри ролика', true); e.target.value = time(q.at, true); return; } q.at = v; touched(); panel(); } }),
        h('button', { class: 'quiet name', title: 'Показать это место', onclick: () => { stage.stop(); stage.seek(stage.pause && q.at > stage.pause[0] ? q.at + stage.pause[1] : q.at); } }, x?.name || 'звук удалён'),
        h('input', { type: 'range', min: 0, max: 1.5, step: .05, value: q.volume, 'aria-label': 'Громкость звука', oninput: e => { q.volume = +e.target.value; touched(); } }),
        h('button', { class: 'quiet danger', 'aria-label': 'Убрать звук', onclick: () => { s.cues.splice(s.cues.indexOf(q), 1); touched(); panel(); } }, '×')); }),
      h('button', { disabled: s.cues.length >= 40, onclick: act(async () => { stage.stop(); const t = at(), x = await pickSound('sfx', `Звук на ${time(t, true)}`); if (!x) return; sound(x); s.cues.push({ id: x.id, at: t, volume: 1 }); touched(); panel(); }) }, 'Добавить звук в это место')];
  }
  function musicPanel() {
    const o = S().music, song = stage.song;
    const place = m => { o.start = Math.max(0, Math.min((m.drop || 0) - (checks.peak || 0), Math.max(0, m.duration - stage.length))); };
    const take = act(async () => { const x = await pickSound('music', 'Музыка для ролика'); if (!x) return; songs = await api('GET', '/api/music'); const m = songs.find(k => k.id === x.id); o.id = m.id; stage.setSong(m); place(m); touched(); panel(); });
    return [cuesBox(), h('h3', {}, 'Музыка'), h('div', { class: 'row' }, h('button', { onclick: take }, song ? song.name : 'Выбрать трек'), song && h('button', { class: 'quiet', onclick: () => { o.id = null; stage.setSong(null); touched(); panel(); } }, 'Без музыки')),
      song && [range('С какого места трека', o, 'start', 0, Math.max(1, Math.floor(song.duration - 1)), .1, v => time(v, true)),
        h('button', { onclick: () => { place(song); touched(); panel(); } }, 'Самое сильное место — на пик ролика'),
        range('Громкость музыки', o, 'volume', 0, 1.5, .05, pct),
        toggle('Приглушать музыку, когда говорят', o, 'duck'), toggle('Только музыка, без звука видео', o, 'only', panel),
        song.beats?.length ? toggle('Толчки кадра в такт', o, 'beat', () => { if (o.beat) S().punch.on = true; }) : h('p', { class: 'mute' }, 'Ровного ритма в треке не нашлось.')], rightsNote()];
  }
  const rightsNote = () => h('p', { class: 'mute' }, 'Чужие треки соцсети узнают сами: звук отключат или пришлют страйк. Популярный трек надёжнее добавить из библиотеки TikTok или Instagram при публикации. Свой, купленный или свободный можно класть сюда.');

  function pickFon(f, start) {
    const o = S().fon;
    o.id = f?.id || null; o.start = start ?? Math.floor(Math.random() * Math.max(1, (f?.duration || 1) - stage.base));
    if (o.start < 0) o.start = 0;
    stage.setFon(f); touched();
  }
  function fonPanel(o) {
    if (!fons.length) return h('p', {}, 'Залипалок пока нет. ', h('a', { href: '#/banners' }, 'Нарисовать или загрузить'), ' можно в разделе «Материалы».');
    return [choice({ cam: 'Вебка и залипалка', full: 'Весь кадр и залипалка' }, o, 'top'), h('div', { class: 'shelf' }, fons.map(f => h('button', { 'aria-pressed': String(f.id === o.id), title: f.name, onclick: () => { pickFon(f); panel(); } }, h('img', { src: `/media/fon/${f.id}?poster=true`, alt: f.name })))),
      stage.fon && h('button', { onclick: () => pickFon(stage.fon) }, 'Другой кусок этой залипалки'), range('Темп залипалки', o, 'speed', .5, 2, .05, v => '×' + v.toFixed(2)),
      range('Место под надпись', o, 'room', 0, 300, 10, v => v ? `${Math.round(v / 19.2)}%` : 'нет')];
  }

  function rects(list, single) { // рамки на кадре записи; single — одна, новая заменяет старую
    const shot = h('canvas', { width: 480, height: Math.round(480 * src.height / src.width) }), boxes = h('div', {}), wrap = h('div', { class: 'face', style: `aspect-ratio:${src.width}/${src.height}` }, shot, boxes);
    const x = shot.getContext('2d');
    if (video.readyState >= 2) x.drawImage(video, 0, 0, shot.width, shot.height);
    else { const im = new Image(); im.onload = () => x.drawImage(im, 0, 0, shot.width, shot.height); im.src = `/media/poster/${id}`; }
    const show = () => fill(boxes, list.map(f => h('div', { class: 'face-box' + (single ? '' : ' ad'), style: `left:${f[0] * 100}%;top:${f[1] * 100}%;width:${f[2] * 100}%;height:${f[3] * 100}%` })));
    let from = null, cur = null;
    const at = e => { const b = wrap.getBoundingClientRect(); return [Math.min(1, Math.max(0, (e.clientX - b.left) / b.width)), Math.min(1, Math.max(0, (e.clientY - b.top) / b.height))]; };
    wrap.addEventListener('pointerdown', e => { from = at(e); cur = single ? list[0] : null; wrap.setPointerCapture(e.pointerId); });
    wrap.addEventListener('pointermove', e => {
      if (!from) return;
      const [px, py] = at(e), w = Math.abs(px - from[0]), hh = Math.abs(py - from[1]), min = single ? .05 : .015;
      if (w < min || hh < min) return;
      if (!cur) { if (list.length >= 8) return; cur = [0, 0, 0, 0]; list.push(cur); }
      cur.splice(0, 4, Math.min(px, from[0]), Math.min(py, from[1]), w, hh); show(); touched();
    });
    for (const n of ['pointerup', 'pointercancel']) wrap.addEventListener(n, () => { const added = !single && cur; from = cur = null; if (added) panel(); });
    show();
    return wrap;
  }

  function wear(next) { // надеть готовое оформление, оставив свои тексты
    const own = S();
    next.captions.chunks = own.captions.chunks; next.hook.text = own.hook.text; next.ads = own.ads; next.split.face = own.split.face;
    clip.settings = next; stage.s = next;
    stage.setBanner(banners.find(b => b.id === next.banner.id) || null); if (!stage.banner) next.banner.id = null;
    if (next.layout === 'fon' && !next.fon.id && fons[0]) next.fon.id = fons[0].id;
    stage.setFon(fons.find(f => f.id === next.fon.id) || null); if (!stage.fon) next.fon.id = null;
    next.follow = own.follow; next.cues = own.cues; stage.setSong(songs.find(m => m.id === next.music.id) || null); if (!stage.song) next.music.id = null;
    stage.setLogo(logos.find(x => x.id === next.logo.id) || null); if (!stage.logo) next.logo.id = null;
    if (next.captions.on && src.transcript !== 'ready') next.captions.on = false;
    safeZone(); touched();
    if (needFace(next) && blankFace(next.split.face)) { tab = 'frame'; tabs(); toast('Теперь обведи вебку на кадре справа'); } else panel();
  }

  const blankFace = f => String(f) === String(meta.defaults.split.face);
  function showChecks() { // выполненное сворачиваем в счётчик, на виду только то, что надо исправить
    const all = [...checks.checks];
    if (clip && needFace(S()) && blankFace(S().split.face)) all.push({ ok: false, text: 'Обведи вебку во вкладке «Кадр»' });
    const hard = all.filter(c => c.ok !== null), done = hard.filter(c => c.ok).length, left = all.filter(c => !c.ok);
    const p = profile();
    fill(el.checks, hard.length || left.length ? [
      hard.length ? h('h3', { class: done === hard.length ? 'good' : '' }, `${p?.name || 'Проверка'}: ${done === hard.length ? 'условия выполнены' : `выполнено ${done} из ${hard.length}`}`) : null,
      left.length ? h('ul', {}, left.sort((a, b) => (a.ok === null) - (b.ok === null)).map(c => h('li', { class: c.ok === null ? 'look' : 'no' }, c.text))) : null,
      p && stage.banner && left.some(c => c.ok === false && /Площадь|Ширина|кнопки|обрезан/.test(c.text)) ? h('button', { onclick: () => { fit(p); touched(); if (tab === 'banner') panel(); } }, 'Подогнать баннер') : null] : []);
  }

  const bar60 = () => src.who?.min_score || meta.threshold;
  async function refresh() { // после фоновых задач
    const fresh = await api('GET', `/api/sources/${id}`);
    const cap = src.transcript !== fresh.transcript;
    for (const c of fresh.clips) { const mine = src.clips.find(k => k.id === c.id); if (mine) Object.assign(mine, { status: c.status, error: c.error, clean: c.clean, ...(mine === clip ? {} : { settings: c.settings }) }); else src.clips.push(c); }
    const judged = src.judging && !fresh.judging; src.inner = fresh.inner;
    src.judging = fresh.judging; src.judge_error = fresh.judge_error; src.chat = fresh.chat;
    if (judged) { src.moments = fresh.moments; picked = new Set(src.moments.flatMap((m, i) => m.score >= bar60() && !m.reject ? [i] : [])); if (!fresh.judge_error) toast(`Моменты оценены: отмечены те, где ${bar60()} баллов и больше`); drawTape(); }
    if (!src.clips.length && cap) { src.moments = fresh.moments; picked = new Set(src.moments.map((_, i) => i)); }
    src.transcript = fresh.transcript; src.transcript_error = fresh.transcript_error;
    list(); bar(); lock();
    if (cap && clip) { stage.chunks = await api('GET', `/api/clips/${clip.id}/captions`); if (tab === 'captions') panel(); }
    if (cap && !clip) list();
  }

  async function reload(quiet) { const f = await api('GET', `/api/sources/${id}`); src.who = f.who; src.streamer = f.streamer; if (quiet === true) { list(); if (clip) check(); return; } src.moments = f.moments; src.chat = f.chat; picked = new Set(src.moments.map((_, i) => i)); list(); drawTape(); }

  await open(src.clips.find(c => c.id === clipId) || src.clips[0] || null);
  drawTape();
  const ro = new ResizeObserver(drawTape); ro.observe(el.tape);
  return { refresh, leave: () => { ro.disconnect(); removeEventListener('keydown', keys); stage.destroy(); return save.flush(); } };
}

export function thumb(b) {
  return b.kind === 'image' || b.gif ? h('img', { src: `/media/banner/${b.id}`, alt: b.name }) : h('video', { src: `/media/banner/${b.id}#t=0.5`, muted: true, preload: 'metadata', 'aria-label': b.name });
}
