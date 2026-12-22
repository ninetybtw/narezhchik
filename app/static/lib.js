// Общие мелочи: запросы, DOM, форматирование.
export async function api(method, url, body) {
  const raw = body instanceof Blob;
  const r = await fetch(url, {
    method, body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    headers: body === undefined || raw ? {} : { 'Content-Type': 'application/json' },
  });
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof data?.detail === 'string' ? data.detail : `Ошибка ${r.status}`);
  return data;
}

export function upload(url, file, onProgress) {
  return new Promise((ok, fail) => {
    const x = new XMLHttpRequest();
    x.open('PUT', url);
    x.upload.onprogress = e => e.lengthComputable && onProgress?.(e.loaded / e.total);
    x.onload = () => {
      let d = null;
      try { d = JSON.parse(x.responseText); } catch { /* не JSON */ }
      x.status < 300 ? ok(d) : fail(new Error(d?.detail || `Ошибка ${x.status}`));
    };
    x.onerror = () => fail(new Error('Загрузка прервалась. Проверь, что Нарезчик запущен'));
    x.send(file);
  });
}

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'style') el.style.cssText = v;
    else if (k in el && !['list', 'form', 'type'].includes(k)) el[k === 'class' ? 'className' : k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  return fill(el, ...kids);
}

// Заменяет содержимое; null и false пропускает.
export function fill(el, ...kids) {
  el.replaceChildren(...kids.flat(9).filter(x => x !== null && x !== undefined && x !== false));
  return el;
}

export const $ = s => document.querySelector(s);

export function time(s, tenth) {
  s = Math.max(0, tenth ? Math.round(s * 10) / 10 : Math.round(s));
  const hh = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  const sec = tenth ? (s % 60).toFixed(1).padStart(4, '0') : String(Math.floor(s % 60)).padStart(2, '0');
  return (hh ? `${hh}:${String(m).padStart(2, '0')}` : m) + ':' + sec;
}

export function parseTime(t) {
  const p = String(t).trim().replace(',', '.').split(':').map(Number);
  if (!String(t).trim() || p.length > 3 || p.some(x => !Number.isFinite(x) || x < 0)) return null;
  return p.reduce((a, b) => a * 60 + b, 0);
}

export function plural(n, one, few, many) {
  const a = n % 10, b = n % 100;
  return `${n} ${a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many}`;
}

export function toast(text, bad) {
  const t = h('div', { class: 'toast' + (bad ? ' bad' : '') }, text);
  $('#toasts').append(t);
  setTimeout(() => t.remove(), bad ? 8000 : 3500);
}

// Обёртка для кнопок: ошибка всегда доходит до человека, а двойной клик не шлёт два запроса.
export const act = fn => async e => {
  const b = e?.currentTarget;
  if (b?.tagName === 'BUTTON') b.disabled = true;
  try { await fn(e); } catch (err) { toast(err.message, true); } finally { if (b?.tagName === 'BUTTON') b.disabled = false; }
};

export function debounce(fn, ms) {
  let t, args;
  const run = (...a) => { args = a; clearTimeout(t); t = setTimeout(() => { t = null; fn(...args); }, ms); };
  run.flush = () => { if (t) { clearTimeout(t); t = null; return fn(...args); } };
  return run;
}
