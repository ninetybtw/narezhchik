// Страницы и навигация.
import { $, act, api, fill, h, parseTime, plural, time, toast, upload } from './lib.js';
import { clientsPage } from './clients.js';
import { streamersPage } from './streamers.js';
import { ownFonts } from './stage.js';
import { soundsPage } from './library.js';
import { editor, thumb } from './editor.js';

const main = $('#main');
const NET = { yt: 'YouTube', ig: 'Instagram', tt: 'TikTok' };
let page = null, meta = null, turn = 0;

async function route() {
  const [, name = '', id, sub] = location.hash.split('/');
  if (name === 'video' && page?.id === id) return; // редактор сам меняет адрес при выборе ролика
  const mine = ++turn;
  await page?.leave?.();
  page = null;
  document.querySelectorAll('#nav a').forEach(a => a.toggleAttribute('aria-current', a.hash === `#/${name === 'video' ? '' : name}`));
  main.className = `page-${name || 'videos'}`;
  try {
    meta = await api('GET', '/api/meta');
    const box = h('div', {});
    const made = await (name === 'video' ? editor(box, id, meta, sub) : ({ banners: materialsPage, sounds: b => soundsPage(b, jobsNow), clients: b => clientsPage(b, meta), streamers: b => streamersPage(b, meta, jobsNow), publish: publishPage, settings: settingsPage }[name] || videosPage)(box));
    if (mine !== turn) return made?.leave?.();
    fill(main, box);
    page = { ...made, id: name === 'video' ? id : null };
  } catch (e) { if (mine === turn) fill(main, h('p', { class: 'err' }, e.message)); }
}

const langPick = (v, on) => h('select', { 'aria-label': 'Язык видео', onchange: e => on(e.target.value) }, [['default', 'Как у стримера или в настройках'], ...Object.entries(meta.langs), ['', 'Определить самому']].map(([k, t]) => h('option', { value: k, selected: k === v }, t)));
// ---------- видео ----------
const SRC = { uploading: 'Загружается', queued: 'В очереди', downloading: 'Скачивается', listening: 'Слушаю запись целиком', fetching: 'Скачиваю сильные места', analyzing: 'Разбирается', live: 'Идёт запись эфира', archived: 'Запись удалена, ролики остались', error: 'Не получилось' };
async function videosPage(root) {
  const grid = h('div', { class: 'grid' });
  const tr = h('input', { type: 'checkbox', checked: localStorage.tr !== '0', onchange: () => { localStorage.tr = tr.checked ? '1' : '0'; } });
  const url = h('input', { type: 'url', placeholder: 'Ссылка на YouTube, Twitch, Kick, VK Видео', 'aria-label': 'Ссылка на видео' });
  const people = await api('GET', '/api/streamers'), who = h('select', { 'aria-label': 'Стример' }, h('option', { value: '' }, 'Не указан'), people.map(p => h('option', { value: p.id, selected: p.id === localStorage.who }, p.name)));
  who.onchange = () => { localStorage.who = who.value; };
  const kind = h('select', { 'aria-label': 'Что за видео' }, h('option', { value: 'stream' }, 'Стрим, ролик, подкаст'), h('option', { value: 'film' }, 'Фильм или сериал'));
  const auto = h('input', { type: 'checkbox', checked: localStorage.auto === '1', onchange: () => { localStorage.auto = auto.checked ? '1' : '0'; } });
  const lean = h('input', { type: 'checkbox', checked: localStorage.lean !== '0', onchange: () => { localStorage.lean = lean.checked ? '1' : '0'; } });
  const lang = langPick(localStorage.lang ?? 'default', v => { localStorage.lang = v; });
  const from = h('input', { class: 'tc', placeholder: '0:00', 'aria-label': 'Скачать с' }), to = h('input', { class: 'tc', placeholder: 'конец', 'aria-label': 'Скачать до' });
  const ch = h('input', { type: 'checkbox', checked: localStorage.ch === '1', onchange: () => { localStorage.ch = ch.checked ? '1' : '0'; } });
  const prog = h('div', { class: 'up' });
  const send = async files => {
    for (const f of files) {
      const line = h('p', {}, f.name, h('progress', { max: 1, value: 0 }));
      prog.append(line);
      try { await upload(`/api/sources/upload?name=${encodeURIComponent(f.name)}&transcribe=${tr.checked}&streamer=${who.value}&kind=${kind.value}&lang=${lang.value}&auto=${auto.checked}`, f, p => { line.lastChild.value = p; }); } catch (e) { toast(e.message, true); }
      line.remove(); jobsNow(); await draw();
    }
  };
  const file = h('input', { type: 'file', accept: 'video/*,.mkv,.ts,.flv', multiple: true, class: 'sr', onchange: () => { send([...file.files]); file.value = ''; } });
  const drop = h('label', { class: 'drop' }, file, h('b', {}, 'Перетащи видео сюда'), h('span', {}, 'или нажми, чтобы выбрать файл'));
  for (const n of ['dragover', 'dragleave', 'drop']) drop.addEventListener(n, e => { e.preventDefault(); drop.classList.toggle('over', n === 'dragover'); if (n === 'drop') send([...e.dataTransfer.files]); });
  root.append(h('section', { class: 'intake' }, drop,
    h('form', { class: 'link', onsubmit: e => { e.preventDefault(); go({ currentTarget: e.submitter }); } }, h('label', { class: 'field' }, h('span', {}, 'Или вставь ссылку'), url),
      h('div', { class: 'row' }, h('span', { class: 'mute' }, 'Только кусок: с'), from, h('span', { class: 'mute' }, 'до'), to, h('button', { class: 'main' }, 'Скачать'), h('button', { type: 'button', title: 'Записывать прямой эфир, пока он идёт', onclick: act(async () => { if (!url.value.trim()) throw new Error('Вставь ссылку на канал или трансляцию'); await api('POST', '/api/sources/url', { url: url.value, live: true, transcribe: tr.checked, streamer: who.value, lang: lang.value, auto: auto.checked }); url.value = ''; jobsNow(); await draw(); toast('Записываю эфир. Остановить можно в любой момент'); }) }, 'Записать эфир')),
      h('label', { class: 'field' }, h('span', {}, 'Что это: от этого зависит, как искать моменты'), kind),
      h('label', { class: 'field' }, h('span', {}, 'На каком языке говорят'), lang),
      people.length ? h('label', { class: 'field' }, h('span', {}, 'Стример'), who) : h('p', { class: 'mute' }, h('a', { href: '#/streamers' }, 'Заведи карточку стримера'), ', чтобы не обводить вебку в каждом ролике.'),
      h('label', { class: 'check' }, auto, h('span', {}, 'Автопилот: программа сама сделает ролики', h('small', {}, 'Найдёт моменты, оформит, соберёт и спросит, выкладывать ли. ', h('a', { href: '#/settings' }, 'Настроить')))),
      h('label', { class: 'check' }, lean, h('span', {}, 'Длинный стрим: скачать только сильные места', h('small', {}, 'От 40 минут. Сначала послушаю всю запись, потом скачаю в хорошем качестве лишь нужные куски: это в разы быстрее и легче для диска'))),
      h('label', { class: 'check' }, tr, 'Сразу распознать речь для субтитров'),
      h('label', { class: 'check' }, ch, h('span', {}, 'Скачать и чат: по реакциям моменты находятся точнее', h('small', {}, meta.twitch_tool ? 'YouTube и Twitch' : 'YouTube. Для Twitch положи TwitchDownloaderCLI в папку data/bin или добавь файл чата вручную'))), prog)), grid);
  const go = act(async () => {
    const t = i => { if (!i.value.trim()) return null; const v = parseTime(i.value); if (v === null) throw new Error('Время пишется так: 1:23:45'); return v; };
    await api('POST', '/api/sources/url', { url: url.value, from: t(from), to: t(to), transcribe: tr.checked, chat: ch.checked, streamer: who.value, kind: kind.value, lang: lang.value, auto: auto.checked, lean: lean.checked });
    url.value = from.value = to.value = ''; jobsNow(); await draw();
  });
  async function draw() {
    const list = await api('GET', '/api/sources');
    fill(grid, ...(list.length ? list.map(s => {
      const ready = s.status === 'ready';
      return h('article', { class: 'card' }, h(ready ? 'a' : 'div', { class: 'pic', href: ready ? `#/video/${s.id}` : null }, ready ? h('img', { src: `/media/poster/${s.id}`, alt: '', loading: 'lazy' }) : h('span', {}, SRC[s.status])),
        h('div', { class: 'cap' }, h(ready ? 'a' : 'b', { class: 'name', href: ready ? `#/video/${s.id}` : null }, s.title),
          h('span', { class: 'mute' }, ready ? `${time(s.duration)}${s.full ? ` из ${time(s.full)}` : ''}, ${s.parent ? 'склейка' : s.clips ? plural(s.clips, 'ролик', 'ролика', 'роликов') : 'ещё не нарезано'}` : ''), s.error && h('span', { class: 'err' }, s.error),
          { on: h('span', { class: 'st queued' }, 'автопилот работает'), making: h('span', { class: 'st queued' }, 'автопилот делает ролики'), failed: h('span', { class: 'st error' }, 'автопилот остановился') }[s.auto],
          ready && !s.parent && !s.clips && !['on', 'making'].includes(s.auto) && h('button', { onclick: act(async () => { await api('POST', `/api/sources/${s.id}/auto`); jobsNow(); await draw(); toast('Автопилот взялся за видео'); }) }, 'Отдать автопилоту'),
          s.status === 'live' && h('button', { class: 'main', onclick: act(async () => { await api('POST', `/api/sources/${s.id}/stop`); toast('Останавливаю. Записанное сейчас разберу на моменты'); }) }, 'Остановить и нарезать'),
          s.status === 'error' && h('button', { onclick: act(async () => { await api('POST', `/api/sources/${s.id}/retry`); jobsNow(); await draw(); }) }, 'Повторить'),
          h('button', { class: 'quiet danger', onclick: act(async () => { if (confirm(`Удалить «${s.title}» и все его ролики? Файлы сотрутся с диска.`)) { await api('DELETE', `/api/sources/${s.id}`); await draw(); } }) }, 'Удалить')));
    }) : [h('p', { class: 'mute wide' }, 'Здесь появятся загруженные видео. Из каждого Нарезчик достанет яркие моменты и соберёт вертикальные ролики.')]));
  }
  await draw();
  return { refresh: draw };
}

// ---------- баннеры ----------
async function materialsPage(root) {
  const top = h('section', {}), low = h('section', { class: 'fons' });
  root.append(top, low);
  await bannersPart(top);
  const own = h('section', { class: 'fons' }); root.append(own); await fontsPart(own);
  return { refresh: await fonsPart(low) };
}

async function fontsPart(root) {
  const list = h('div', { class: 'items sfx' });
  const file = h('input', { type: 'file', accept: '.ttf,.otf', multiple: true, class: 'sr', onchange: act(async () => { const fs = [...file.files]; file.value = ''; for (const f of fs) await api('PUT', `/api/fonts/upload?name=${encodeURIComponent(f.name)}`, f); await draw(); }) });
  root.append(h('h2', {}, 'Свои шрифты'), h('p', { class: 'mute' }, 'Файл .ttf или .otf. Для русских роликов нужны русские буквы. Появится рядом со встроенными во вкладках «Субтитры», «Текст» и «Бренд». Логотип загружается прямо в ролике, во вкладке «Бренд».'), h('div', { class: 'row' }, h('label', { class: 'btn' }, 'Загрузить шрифт', file)), list);
  async function draw() {
    const fs = await api('GET', '/api/fonts');
    await ownFonts(fs);
    fill(list, fs.map(f => h('div', { class: 'item' }, h('span', {}, h('b', {}, f.name), h('span', { style: `font:26px own${f.id};display:block` }, 'Он не ожидал такого')), h('button', { class: 'quiet danger', onclick: act(async () => { if (confirm(`Удалить шрифт «${f.name}»? Ролики с ним перейдут на встроенный.`)) { await api('DELETE', `/api/fonts/${f.id}`); await draw(); } }) }, 'Удалить'))));
  }
  await draw();
}

async function fonsPart(root) {
  const grid = h('div', { class: 'grid fon-grid' }), names = { ogon: 'огонь', led: 'лёд', kislota: 'кислота', neon: 'неон', raduga: 'радуга', zakat: 'закат', more: 'море' };
  const mode = h('select', { 'aria-label': 'Вид' }, [['all', 'Все виды сразу'], ...Object.entries(meta.fon_modes)].map(([k, t]) => h('option', { value: k }, t)));
  const pal = h('select', { 'aria-label': 'Цвета' }, h('option', { value: '' }, 'Любые цвета'), meta.fon_palettes.map(k => h('option', { value: k }, names[k] || k)));
  const file = h('input', { type: 'file', accept: 'video/*,.mkv', multiple: true, class: 'sr', onchange: act(async () => { const fs = [...file.files]; file.value = ''; for (const f of fs) await upload(`/api/fons/upload?name=${encodeURIComponent(f.name)}`, f); jobsNow(); await draw(); }) });
  root.append(h('h2', {}, 'Залипалки'), h('p', { class: 'mute' }, 'Второе видео под вебкой или под целым кадром, чтобы зритель не листал дальше. Программа рисует их сама, прав ни у кого спрашивать не надо. Можно загрузить и своё: геймплей, слайм, паркур.'),
    h('div', { class: 'row' }, mode, pal, h('button', { class: 'main', onclick: act(async () => { await api('POST', '/api/fons', { mode: mode.value, palette: pal.value, duration: 60 }); jobsNow(); await draw(); }) }, 'Нарисовать'), h('label', { class: 'btn' }, 'Загрузить своё видео', file)), grid);
  async function draw() {
    const list = await api('GET', '/api/fons');
    fill(grid, list.length ? list.map(f => h('article', { class: 'card' }, h('div', { class: 'pic square' }, f.status === 'ready' ? h('video', { src: `/media/fon/${f.id}`, poster: `/media/fon/${f.id}?poster=true`, muted: true, loop: true, playsInline: true, preload: 'none', onmouseenter: e => e.target.play().catch(() => {}), onmouseleave: e => e.target.pause() }) : h('span', {}, f.status === 'error' ? 'Не получилось' : 'Готовится')),
      h('div', { class: 'cap' }, h('b', { class: 'name' }, f.name), h('span', { class: 'mute' }, time(f.duration)), f.error && h('span', { class: 'err' }, f.error),
        h('button', { class: 'quiet danger', onclick: act(async () => { if (confirm(`Удалить залипалку «${f.name}»?`)) { await api('DELETE', `/api/fons/${f.id}`); await draw(); } }) }, 'Удалить')))) : h('p', { class: 'mute wide' }, 'Залипалок пока нет.'));
  }
  await draw();
  return draw;
}

async function bannersPart(root) {
  const grid = h('div', { class: 'grid banners' });
  const file = h('input', { type: 'file', multiple: true, class: 'sr', accept: '.png,.jpg,.jpeg,.webp,.gif,.mp4,.mov,.webm', onchange: () => { send([...file.files]); file.value = ''; } });
  const send = async fs => { for (const f of fs) try { await api('PUT', `/api/banners/upload?name=${encodeURIComponent(f.name)}`, f); } catch (e) { toast(`${f.name}: ${e.message}`, true); } await draw(); };
  const drop = h('label', { class: 'drop low' }, file, h('b', {}, 'Перетащи баннеры сюда'), h('span', {}, 'PNG, JPG, WebP, GIF, MP4, MOV, WebM. Прозрачность и зелёный фон поддерживаются'));
  for (const n of ['dragover', 'dragleave', 'drop']) drop.addEventListener(n, e => { e.preventDefault(); drop.classList.toggle('over', n === 'dragover'); if (n === 'drop') send([...e.dataTransfer.files]); });
  root.append(h('h1', {}, 'Баннеры'), drop, grid);
  async function draw() {
    const list = await api('GET', '/api/banners');
    fill(grid, ...(list.length ? list.map(b => h('article', { class: 'card' }, h('div', { class: 'pic checker' }, thumb(b)), h('div', { class: 'cap' },
      h('input', { class: 'name', value: b.name, 'aria-label': 'Название баннера', onchange: act(e => api('PATCH', `/api/banners/${b.id}`, { name: e.target.value })) }),
      h('span', { class: 'mute' }, `${b.width}×${b.height}${b.duration ? `, ${b.duration.toFixed(1)} сек` : ''}${b.kind === 'video' && !b.gif ? (b.has_audio ? ', со звуком' : ', без звука') : ''}`),
      h('button', { class: 'quiet danger', onclick: act(async () => { if (confirm(`Удалить баннер «${b.name}»?`)) { await api('DELETE', `/api/banners/${b.id}`); await draw(); } }) }, 'Удалить'))))
      : [h('p', { class: 'mute wide' }, 'Баннеров пока нет. Их даёт заказчик: обычно в боте или у менеджера.')]));
  }
  await draw();
}

// ---------- публикация ----------
const POST = { scheduled: 'ждёт времени', queued: 'в очереди', publishing: 'отправляется', published: 'опубликован', draft_sent: 'в черновиках TikTok', error: 'ошибка', missed: 'пропущен', cancelled: 'отменён' };
async function publishPage(root) {
  const clipsBox = h('div', { class: 'ready' }), form = h('section', { class: 'send' }), log = h('section', { class: 'log' });
  const ask = h('section', { class: 'ask' }), works = h('section', { class: 'works' });
  root.append(ask, h('div', { class: 'pub' }, h('section', {}, h('h1', {}, 'Готовые ролики'), clipsBox), form), log, works);
  let clips = [], accounts = [];
  const sel = new Set(), acc = new Set(), o = { privacy: '', paid: null, when: 'now', at: '', gap: 3 };

  const compose = (c, a) => [c.desc_start, c.description, c.desc_end, a.footer].map(x => (x || '').trim()).filter(Boolean).join('\n\n');
  function drawClips() {
    fill(clipsBox, ...(clips.length ? clips.map(c => h('article', { class: 'rc' + (sel.has(c.id) ? ' on' : '') },
      h('video', { src: `/media/clip/${c.id}?v=${c.rendered_at}`, poster: c.cover ? `/media/cover/${c.cover.file}` : null, controls: true, preload: 'metadata', playsInline: true }),
      h('div', {}, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: sel.has(c.id), onchange: e => { e.target.checked ? sel.add(c.id) : sel.delete(c.id); e.target.closest('.rc').classList.toggle('on', e.target.checked); drawForm(); } }), 'Публиковать'),
        h('input', { value: c.title, maxLength: 100, 'aria-label': 'Название', onchange: act(async e => { c.title = e.target.value; await api('PATCH', `/api/clips/${c.id}`, { title: c.title }); }) }),
        h('textarea', { rows: 3, value: c.description, placeholder: 'Описание и #хештеги', 'aria-label': 'Описание', onchange: act(async e => { c.description = e.target.value; await api('PATCH', `/api/clips/${c.id}`, { description: c.description }); }) }),
        (c.desc_start || c.desc_end) && h('small', { class: 'mute' }, `Добавим для ${c.profile}: ${c.desc_start || c.desc_end}`),
        h('span', { class: 'mute' }, `${time(c.duration)}, ${(c.size / 1e6).toFixed(1)} МБ${c.profile ? ', ' + c.profile : ''}${c.lang ? ', ' + (meta.langs[c.lang] || c.lang).toLowerCase() : ''}`),
        c.look.length ? h('details', {}, h('summary', {}, 'Проверь перед постом'), h('ul', { class: 'look-list' }, c.look.map(t => h('li', {}, h('label', { class: 'check' }, h('input', { type: 'checkbox' }), t))))) : null,
        h('div', { class: 'row' }, h('a', { class: 'btn', href: `/media/clip/${c.id}/download` }, 'Скачать'), c.clean && h('a', { class: 'btn', href: `/media/clip/${c.id}/download?clean=true` }, 'Без мата'), c.cover && h('a', { class: 'btn', href: `/media/cover/${c.cover.file}?download=true` }, 'Обложка'), h('a', { class: 'btn', href: `#/video/${c.source_id}/${c.id}` }, 'Изменить'),
          h('button', { onclick: act(async () => { const x = await api('POST', `/api/clips/${c.id}/export`); toast(`Ролик и памятка лежат в ${x.folder}`); }) }, 'В папку'),
          h('button', { class: 'quiet', onclick: e => byHand(c, e.currentTarget.parentElement.parentElement) }, 'Выложил вручную')))))
      : [h('p', { class: 'mute' }, 'Собранные ролики появятся здесь. Открой видео и нажми «Собрать».')]));
  }
  function byHand(c, box) { // учёт роликов, которые выложили без программы
    box.querySelector('.byhand')?.remove();
    const net = h('select', { 'aria-label': 'Площадка' }, Object.entries(NET).map(([k, t]) => h('option', { value: k }, t))), url = h('input', { type: 'url', placeholder: 'Ссылка на пост', 'aria-label': 'Ссылка на пост', oninput: () => { const k = /tiktok/.test(url.value) ? 'tt' : /instagram/.test(url.value) ? 'ig' : /youtu/.test(url.value) ? 'yt' : ''; if (k) net.value = k; } }), who = h('input', { placeholder: 'Аккаунт', 'aria-label': 'Аккаунт' });
    box.append(h('div', { class: 'byhand' }, net, who, url, h('button', { onclick: act(async () => { await api('POST', '/api/posts/manual', { clip_id: c.id, platform: net.value, url: url.value, account: who.value }); box.querySelector('.byhand').remove(); await drawLog(); toast('Записал в учёт'); }) }, 'Записать')));
  }
  function drawForm() {
    const chosen = clips.filter(c => sel.has(c.id)), to = accounts.filter(a => acc.has(a.id));
    const has = k => to.some(a => a.platform === k), n = chosen.length * to.length;
    const dup = Object.keys(NET).filter(k => to.filter(a => a.platform === k).length > 1);
    const paid = o.paid ?? chosen.some(c => c.has_banner);
    fill(form, h('h2', {}, 'Куда и когда'),
      accounts.length ? h('div', { class: 'accs' }, accounts.map(a => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: acc.has(a.id), onchange: e => { e.target.checked ? acc.add(a.id) : acc.delete(a.id); drawForm(); } }), h('span', {}, a.name, h('small', {}, NET[a.platform])))))
        : h('p', {}, 'Аккаунты ещё не подключены. ', h('a', { href: '#/settings' }, 'Подключить'), '. Скачать ролики можно и без них.'),
      ...(has('yt') ? [h('label', { class: 'field' }, h('span', {}, 'Кому виден на YouTube'), h('select', { onchange: e => { o.privacy = e.target.value; drawForm(); } }, [['', 'Выбери'], ['public', 'Всем'], ['unlisted', 'По ссылке'], ['private', 'Только мне']].map(([v, t]) => h('option', { value: v, selected: v === o.privacy }, t)))),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: paid, onchange: e => { o.paid = e.target.checked; } }), 'Пометить на YouTube как рекламу')] : []),
      has('tt') && h('p', { class: 'mute' }, 'В TikTok ролик придёт черновиком: открой уведомление в приложении, вставь описание и опубликуй. TikTok принимает не больше 5 черновиков за сутки.'),
      has('ig') && chosen.some(c => c.has_banner) && h('p', { class: 'mute' }, 'Instagram через API не умеет ставить метку рекламы. Если она нужна, включи её в приложении.'),
      has('yt') && chosen.some(c => c.clean) && h('p', { class: 'mute' }, 'На YouTube уйдёт версия с запиканным матом, в остальные — обычная.'),
      chosen.flatMap(c => to.filter(a => c.platforms && c.profile && !c.platforms.includes(a.platform)).map(a => `${c.profile} не платит за ${NET[a.platform]}`)).filter((t, i, l) => l.indexOf(t) === i).map(t => h('p', { class: 'warn' }, t)),
      n > 2 && o.when === 'now' && h('p', { class: 'mute' }, 'Новым аккаунтам хватит одного-двух роликов в день. Остальные лучше поставить в расписание.'),
      dup.length ? h('p', { class: 'warn' }, `Один и тот же ролик уйдёт в несколько аккаунтов ${dup.map(k => NET[k]).join(' и ')}. За дубли соцсети режут охваты и банят. Лучше раздать разным аккаунтам разные ролики.`) : '',
      h('div', { class: 'choice' }, [['now', 'Сейчас'], ['plan', 'По расписанию']].map(([k, t]) => h('button', { 'aria-pressed': String(o.when === k), onclick: () => { o.when = k; drawForm(); } }, t))),
      ...(o.when === 'plan' ? [h('label', { class: 'field' }, h('span', {}, 'Первый ролик'), h('input', { type: 'datetime-local', value: o.at, onchange: e => { o.at = e.target.value; drawForm(); } })),
        o.at && h('p', { class: 'mute' }, `В Нью-Йорке будет ${new Date(o.at).toLocaleString('ru', { timeZone: 'America/New_York', weekday: 'short', hour: '2-digit', minute: '2-digit' })}, в Лос-Анджелесе ${new Date(o.at).toLocaleString('ru', { timeZone: 'America/Los_Angeles', hour: '2-digit', minute: '2-digit' })}.`),
        chosen.length > 1 && h('label', { class: 'field' }, h('span', {}, 'Следующие через, часов'), h('input', { type: 'number', min: .5, step: .5, value: o.gap, onchange: e => { o.gap = +e.target.value; } })),
        h('p', { class: 'mute' }, 'Публичные ролики для YouTube выйдут сами. Для Instagram и TikTok Нарезчик должен быть запущен в это время.')].filter(Boolean) : []),
      h('button', { class: 'main', disabled: !n, onclick: act(async () => {
        await Promise.resolve();
        let at = null;
        if (o.when === 'plan') { at = new Date(o.at).getTime() / 1000; if (!at) throw new Error('Укажи дату и время первого ролика'); if (chosen.length > 1 && !(o.gap > 0)) throw new Error('Укажи промежуток между роликами'); }
        const items = chosen.flatMap((c, i) => to.map(a => ({ clip_id: c.id, account_id: a.id, title: c.title, description: compose(c, a), privacy: a.platform === 'yt' ? o.privacy : null, paid, scheduled_at: at && at + i * o.gap * 3600 })));
        await api('POST', '/api/posts', { items });
        sel.clear(); drawClips(); drawForm(); await drawLog(); jobsNow(); toast(at ? 'Публикации запланированы' : 'Ролики отправляются');
      }) }, n ? `${o.when === 'now' ? 'Опубликовать' : 'Запланировать'} ${plural(chosen.length, 'ролик', 'ролика', 'роликов')} в ${plural(to.length, 'аккаунт', 'аккаунта', 'аккаунтов')}` : 'Выбери ролики и аккаунты'));
  }
  async function drawAsk() { // ролики автопилота, о которых ещё не решили
    const { wait } = await api('GET', '/api/pilot'), list = wait.filter(c => c.status === 'done' || c.status === 'error');
    const key = JSON.stringify(list.map(c => [c.id, c.rendered_at, c.status])); if (ask.dataset.key === key) return; ask.dataset.key = key; // не сбиваем просмотр
    fill(ask, list.length ? [h('h1', {}, 'Ждут твоего решения'), h('div', { class: 'asks' }, list.map(c => h('article', { class: 'askc' },
      c.status === 'done' ? h('video', { src: `/media/clip/${c.id}?v=${c.rendered_at}`, poster: c.cover ? `/media/cover/${c.cover.file}` : null, controls: true, preload: 'metadata', playsInline: true }) : h('p', { class: 'err' }, 'Не собрался'),
      h('b', {}, c.title), c.moment?.score && h('small', { class: 'mute' }, `балл ${c.moment.score}${c.lang ? ', ' + meta.langs[c.lang].toLowerCase() : ''}`), c.warnings.map(w => h('small', { class: 'warnt' }, w)),
      h('div', { class: 'row' }, c.status === 'done' && h('button', { class: 'main', onclick: act(async () => { toast((await api('POST', `/api/clips/${c.id}/decide`, { yes: true })).text); await refresh(); jobsNow(); }) }, 'Выложить'),
        h('button', { onclick: act(async () => { toast((await api('POST', `/api/clips/${c.id}/decide`, { yes: false })).text); await refresh(); }) }, 'Выкинуть'), h('a', { class: 'btn', href: `#/video/${c.source_id}/${c.id}` }, 'Изменить')))))] : []);
  }
  async function drawWorks() { // чему научили просмотры
    const r = await api('GET', '/api/learn');
    fill(works, h('h2', {}, 'Что заходит'), h('p', { class: 'mute' }, r.count < r.need ? `Просмотры приходят из подключённых аккаунтов сами. Для выводов нужно ${r.need} роликов старше двух дней, сейчас ${r.count}.` : `По ${plural(r.count, 'ролику', 'роликам', 'роликам')} старше двух дней. Эти выводы уже влияют на отбор моментов и подсказки нейросетям.`),
      Object.entries(r.errors).map(([n, t]) => h('p', { class: 'warn' }, `${n}: ${t}`)),
      h('button', { onclick: act(async () => { const x = await api('POST', '/api/learn/refresh'), bad = Object.entries(x.errors); toast(bad.length ? bad.map(([n, t]) => `${n}: ${t}`).join('. ') : x.updated ? `Обновил просмотры: ${plural(x.updated, 'ролик', 'ролика', 'роликов')}` : 'Новых цифр нет', !!bad.length); await drawLog(); await drawWorks(); }) }, 'Обновить просмотры сейчас'),
      r.effects.length ? h('ul', { class: 'eff' }, r.effects.map(e => h('li', { class: e.up ? 'up' : 'down' }, h('b', {}, `${e.what}: ${e.value}`), h('span', {}, `${e.up ? 'больше' : 'меньше'} в ${String(e.times).replace('.', ',')} раза`), h('small', {}, plural(e.n, 'ролик', 'ролика', 'роликов'))))) : r.count >= r.need && h('p', { class: 'mute' }, 'Заметных закономерностей пока нет: просмотры разбросаны случайно.'),
      r.effects.length ? h('p', { class: 'mute' }, 'Это совпадения, а не доказательства: хочешь проверить вывод, сделай пару роликов специально под него.') : null,
      r.best.length ? h('details', {}, h('summary', {}, 'Лучшие ролики'), h('ol', {}, r.best.map(b => h('li', {}, h('a', { href: `#/video/${b.source_id}/${b.clip_id}` }, b.title), ` ${b.views.toLocaleString('ru')}, ${NET[b.net]}`)))) : null);
  }
  const day = t => new Date(t * 1000).toLocaleString('ru', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  async function drawLog() {
    if (log.contains(document.activeElement) && ['INPUT', 'SELECT'].includes(document.activeElement.tagName)) return; // не сбиваем ввод просмотров
    const posts = await api('GET', '/api/posts');
    const PAY = { '': 'не сдан', sent: 'сдан, жду', paid: 'оплачен', rejected: 'отказали' };
    const put = (p, body) => act(async () => { await api('PATCH', `/api/posts/${p.id}`, body()); document.activeElement?.blur(); await drawLog(); })();
    const sum = posts.reduce((a, p) => a + (p.views || 0), 0), wait = posts.filter(p => p.submit_by && !p.payout && p.submit_by * 1000 - Date.now() < 2 * 864e5 && p.submit_by * 1000 > Date.now());
    fill(log, posts.length ? [h('h2', {}, 'Учёт'), h('p', { class: 'mute' }, `Просмотров всего: ${sum.toLocaleString('ru')}.`),
      wait.length ? h('p', { class: 'warn' }, `Скоро срок сдачи: ${wait.map(p => `«${p.title}» для ${p.advertiser} до ${day(p.submit_by)}`).join('; ')}`) : null,
      h('div', { class: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, ['Ролик', 'Аккаунт', 'Когда', 'Статус', 'Просмотры', 'Выплата', ''].map(t => h('th', {}, t)))), h('tbody', {}, posts.map(p => {
        const later = p.status === 'published' && p.publish_at && p.live_at * 1000 > Date.now(), live = ['published', 'draft_sent'].includes(p.status);
        const views = h('input', { class: 'num', type: 'number', min: 0, value: p.views ?? '', 'aria-label': 'Просмотры', onchange: () => put(p, () => ({ views: views.value })) });
        const pay = h('select', { 'aria-label': 'Выплата', onchange: () => put(p, () => ({ payout: pay.value })) }, Object.entries(PAY).map(([k, t]) => h('option', { value: k, selected: k === (p.payout || '') }, t)));
        return h('tr', {}, h('td', {}, p.title || p.clip_title), h('td', {}, p.account.name || 'отключён', h('small', {}, NET[p.account.platform])), h('td', {}, day(p.scheduled_at || p.published_at || p.created)),
          h('td', {}, h('span', { class: 'st ' + p.status }, later ? 'загружен, выйдет сам' : POST[p.status]), p.error && h('small', { class: 'err' }, p.error), p.cover_error && h('small', { class: 'warnt' }, p.cover_error), p.submit_by && !p.payout && h('small', {}, `Сдать ${p.advertiser} до ${day(p.submit_by)}`)),
          h('td', {}, live && views, live && (p.likes != null || p.watch) && h('small', {}, [p.likes != null && `лайков ${p.likes}`, p.watch && `смотрят ${String(p.watch).replace('.', ',')} сек`].filter(Boolean).join(', ')), live && p.min_views && h('small', {}, (p.views || 0) >= p.min_views ? 'порог пройден' : `порог ${p.min_views.toLocaleString('ru')}`)), h('td', {}, live && pay),
          h('td', {}, h('div', { class: 'row' }, p.url && h('a', { class: 'btn', href: p.url, target: '_blank', rel: 'noopener' }, 'Открыть'),
            p.status === 'draft_sent' && h('button', { onclick: act(async () => { await navigator.clipboard.writeText([p.title, p.description].filter(Boolean).join('\n\n')); toast('Описание скопировано'); }) }, 'Скопировать описание'),
            p.status === 'draft_sent' && h('button', { onclick: act(async () => { const u = prompt('Вставь ссылку на опубликованный пост'); if (u) { await api('PATCH', `/api/posts/${p.id}`, { url: u }); await drawLog(); } }) }, 'Вышел, вот ссылка'),
            ['error', 'missed', 'cancelled'].includes(p.status) && h('button', { onclick: act(async () => { if (p.status === 'error' && !confirm('Проверь в аккаунте, что ролик не вышел. Отправить ещё раз?')) return; await api('POST', `/api/posts/${p.id}/retry`); await drawLog(); jobsNow(); }) }, 'Отправить сейчас'),
            !['queued', 'publishing'].includes(p.status) && h('button', { class: 'quiet danger', onclick: act(async () => { if (live && !confirm('Убрать запись из учёта? Сам пост останется.')) return; await api('DELETE', `/api/posts/${p.id}`); await drawLog(); }) }, p.status === 'scheduled' ? 'Отменить' : 'Убрать'))));
      }))))] : []);
  }
  async function refresh() {
    const fresh = (await api('GET', '/api/clips')).filter(c => c.status === 'done');
    if (JSON.stringify(fresh.map(c => [c.id, c.rendered_at])) !== JSON.stringify(clips.map(c => [c.id, c.rendered_at]))) {
      clips = fresh; for (const id of [...sel]) if (!clips.some(c => c.id === id)) sel.delete(id);
      drawClips(); drawForm();
    }
    await drawAsk();
    await drawLog();
  }
  [clips, accounts] = await Promise.all([api('GET', '/api/clips').then(l => l.filter(c => c.status === 'done')), api('GET', '/api/accounts')]);
  drawClips(); drawForm(); await drawLog(); await drawAsk(); await drawWorks();
  const t = setInterval(() => drawLog().catch(() => {}), 15000);
  return { refresh, leave: () => clearInterval(t) };
}

// ---------- настройки ----------
async function settingsPage(root) {
  const link = (t, u) => h('a', { href: u, target: '_blank', rel: 'noopener' }, t);
  const keyForm = fields => {
    const ins = fields.map(([k, t]) => [k, h('input', { type: 'password', autocomplete: 'off', placeholder: meta.keys[k] ? 'сохранён' : '', 'aria-label': t }), t]);
    return h('div', { class: 'keys' }, ins.map(([, i, t]) => h('label', { class: 'field' }, h('span', {}, t), i)), h('button', { onclick: act(async () => { meta = await api('POST', '/api/settings', Object.fromEntries(ins.map(([k, i]) => [k, i.value]))); toast(ins.length > 1 ? 'Ключи сохранены' : 'Ключ сохранён'); await draw(); }) }, ins.length > 1 ? 'Сохранить ключи' : 'Сохранить ключ'));
  };
  const copy = t => h('code', { title: 'Нажми, чтобы скопировать', onclick: act(async () => { await navigator.clipboard.writeText(t); toast('Скопировано'); }) }, t);
  async function draw() {
    const accs = await api('GET', '/api/accounts');
    const mine = k => accs.filter(a => a.platform === k).map(a => h('div', { class: 'acc' }, h('b', {}, a.name),
      h('input', { value: a.footer || '', placeholder: 'Подпись к каждому описанию: ссылка, теги', 'aria-label': `Подпись для ${a.name}`, onchange: act(async e => { await api('PATCH', `/api/accounts/${a.id}`, { footer: e.target.value }); toast('Подпись сохранена'); }) }),
      h('button', { class: 'quiet danger', onclick: act(async () => { if (confirm(`Отключить ${a.name}? Запланированные публикации отменятся.`)) { await api('DELETE', `/api/accounts/${a.id}`); await draw(); } }) }, 'Отключить')));
    const net = (k, what, ready, connect, steps, fields) => h('section', { class: 'net' }, h('h2', {}, NET[k]), h('p', {}, what), mine(k), ready && connect,
      h('details', { open: !ready }, h('summary', {}, ready ? 'Ключи приложения' : 'Как подключить'), h('ol', {}, steps.map(s => h('li', {}, s))), keyForm(fields)));
    const token = h('input', { type: 'password', autocomplete: 'off', 'aria-label': 'Токен из Graph API Explorer' });
    const K = meta.keys, sys = h('div', {}), disk = await api('GET', '/api/storage'), tune = await api('GET', '/api/tuning'), gb = x => (x / 1e9).toFixed(1) + ' ГБ';
    const aiCard = () => {
      const ai = meta.ai, set = (body, what) => act(async () => { meta = await api('POST', '/api/settings', body); toast(what); await draw(); })();
      const pick = (opts, v, on) => h('select', { onchange: e => on(e.target.value) }, Object.entries(opts).map(([k, t]) => h('option', { value: k, selected: k === v }, t)));
      return h('section', { class: 'net ai' }, h('h2', {}, 'Нейросети'), h('p', {}, 'По желанию. Смотрят кадры моментов, читают речь и чат, ставят баллы, ищут истории, пишут надписи. Хватит одной, но с двумя-тремя программа делит нагрузку, а если одна не отвечает, берёт другую.'),
        h('div', { class: 'two' }, h('label', { class: 'field' }, h('span', {}, 'Как работать вместе'), pick(ai.modes, ai.mode, v => set({ ai_mode: v }, 'Режим изменён'))),
          h('p', { class: 'mute' }, { balance: 'Каждое видео целиком оценивает тот, на кого пока потрачено меньше. Дёшево и ровно.', council: 'Каждый момент оценивают двое, балл средний. Где мнения разошлись, увидишь пометку. Вдвое дороже.', thrift: 'Дешёвая модель отсеивает слабое по тексту, сильная смотрит кадры только лучших.' }[ai.mode])),
        h('div', { class: 'ais' }, Object.entries(ai.providers).map(([p, x]) => h('div', { class: 'aibox' }, h('h3', {}, x.name, h('small', {}, x.connected ? `в этом месяце $${x.spent.usd.toFixed(2)}, запросов ${x.spent.calls}` : 'не подключён')),
          keyForm([[x.key, 'Ключ API']]), h('small', {}, 'Создать: ', link(new URL(x.url).host, x.url), '. Подписка в приложении не подходит, нужен отдельный баланс API.'),
          x.connected && h('div', { class: 'keys' }, h('label', { class: 'field' }, h('span', {}, 'Модель, цена за миллион токенов'), pick(x.models, x.model, v => set({ ai: { [p]: { model: v } } }, 'Модель выбрана'))),
            h('label', { class: 'field' }, h('span', {}, 'Не тратить больше, $ в месяц'), h('input', { type: 'number', min: 0, step: 1, value: x.limit ?? '', placeholder: 'без лимита', onchange: e => set({ ai: { [p]: { limit: e.target.value } } }, 'Лимит сохранён') })),
            h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: x.on, onchange: e => set({ ai: { [p]: { on: e.target.checked } } }, e.target.checked ? 'Включено' : 'Выключено') }), 'Использовать'),
            h('button', { onclick: act(async () => { toast((await api('POST', `/api/ai/${p}/test`)).text); }) }, 'Проверить ключ'))))),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: ai.eyes, onchange: e => set({ ai_eyes: e.target.checked }, 'Сохранено') }), h('span', {}, 'Глаза: показывать кадры моментов', h('small', {}, 'По одной картинке на момент: экран целиком и лицо крупно'))),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: ai.ears, onchange: e => set({ ai_ears: e.target.checked }, 'Сохранено') }), h('span', {}, 'Уши: дать послушать звук', h('small', {}, 'Слышит только GPT Astra. Остальным программа описывает звук словами: смех, крик, голос выше обычного'))),
        h('details', {}, h('summary', {}, 'Кто что делает'), h('div', { class: 'two' }, Object.entries(ai.tasks).map(([t, n]) => h('label', { class: 'field' }, h('span', {}, n), pick({ '': 'Выбирать самому', ...Object.fromEntries(Object.entries(ai.providers).map(([p, x]) => [p, x.name])) }, ai.chosen[t] || '', v => set({ ai_tasks: { ...ai.chosen, [t]: v } }, 'Сохранено')))))),
        h('label', { class: 'field' }, h('span', {}, 'Что не брать в ролики'), h('textarea', { rows: 2, value: meta.judge_rules, placeholder: 'Разговоры о политике, личные звонки', onchange: save('judge_rules', 'Сохранено') })));
    };
    const pil = await api('GET', '/api/pilot'), tpls = await api('GET', '/api/templates');
    const pilotCard = () => {
      const o = pil.options, set = (body, what = 'Сохранено') => act(async () => { Object.assign(o, await api('POST', '/api/pilot', body)); toast(what); })();
      const pick = (label, opts, v, k, hint) => h('label', { class: 'field' }, h('span', {}, label), h('select', { onchange: e => set({ [k]: e.target.value }) }, opts.map(([x, t]) => h('option', { value: x, selected: x === (v || '') }, t))), hint && h('small', {}, hint));
      return h('section', { class: 'net ai' }, h('h2', {}, 'Автопилот'), h('p', {}, 'Берёт ссылку или файл и сам доходит до готовых роликов: моменты, оценка, надписи, обложки, сборка. Готовое ждёт решения в «Публикации» и приходит в Telegram с кнопками «Выложить» и «Выкинуть». Без твоего «да» ничего не выходит. Ссылку можно прислать и прямо боту.'),
        h('div', { class: 'two' }, h('label', { class: 'field' }, h('span', {}, 'Роликов с одного видео, не больше'), h('input', { type: 'number', min: 1, max: 20, value: o.count, onchange: e => set({ count: e.target.value }) })),
          pick('Оформление', [['', 'Программа подберёт'], ...tpls.map(t => [t.id, t.name])], o.template, 'template', 'Шаблон стримера важнее, фирменный стиль надевается сверху'),
          pick('Делать копию на другом языке', [['', 'Нет'], ...Object.entries(meta.langs)], o.translate, 'translate', 'Субтитры и надписи, голос прежний'),
          pick('Кому видны ролики на YouTube', [['public', 'Всем'], ['unlisted', 'По ссылке'], ['private', 'Только мне']], o.privacy, 'privacy'),
          h('label', { class: 'field' }, h('span', {}, 'Во сколько выкладывать'), h('input', { value: o.times.join(', '), placeholder: 'сразу после «Выложить»', onchange: e => set({ times: e.target.value.split(',') }) }), h('small', {}, 'По одному ролику на каждое время в каждом аккаунте')),
          pick('Чьё это время', Object.entries(pil.zones), o.zone, 'zone', 'Для американской аудитории ставь Нью-Йорк')),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: o.covers, onchange: e => set({ covers: e.target.checked }) }), 'Делать обложки'),
        h('div', { class: 'field' }, h('span', {}, 'Куда выкладывать после «да»'), accs.length ? h('div', { class: 'accs' }, accs.map(a => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: o.accounts.includes(a.id), onchange: e => set({ accounts: e.target.checked ? [...o.accounts, a.id] : o.accounts.filter(x => x !== a.id) }) }), h('span', {}, a.name, h('small', {}, NET[a.platform]))))) : h('small', {}, 'Аккаунтов пока нет: одобренные ролики будут ждать в «Публикации».')),
        !meta.ai || Object.values(meta.ai.providers).some(x => x.connected) ? null : h('p', { class: 'warn' }, 'Без нейросети автопилот отберёт моменты по громкости и смеху и не напишет надписей. Лучше подключить хотя бы одну.'));
    };
    const save = (k, what) => act(async e => { meta = await api('POST', '/api/settings', { [k]: e.target.value }); toast(what); });
    fill(root, h('h1', {}, 'Аккаунты'),
      h('p', { class: 'mute' }, 'Нарезчик публикует через официальные API. Пароли от соцсетей он не спрашивает, ключи и доступы лежат только на этом компьютере, в папке data.'),
      h('div', { class: 'nets' },
        net('yt', 'Публикует сам, в том числе по расписанию.', K.google_client_id && K.google_client_secret, h('a', { class: 'btn main', href: '/oauth/yt/start' }, 'Подключить канал'), [
          ['Создай проект в ', link('Google Cloud', 'https://console.cloud.google.com/projectcreate'), ' и включи в нём ', link('YouTube Data API v3', 'https://console.cloud.google.com/apis/library/youtube.googleapis.com'), '.'],
          ['В ', link('Google Auth Platform', 'https://console.cloud.google.com/auth/overview'), ' заполни экран входа, тип External. Потом нажми Publish app: в тестовом режиме доступ слетает через неделю.'],
          'Создай клиент OAuth типа Desktop app и вставь сюда его ID и секрет.', 'При входе Google покажет, что приложение не проверено. Это твоё приложение: открой «Дополнительно» и продолжи.'], [['google_client_id', 'Client ID'], ['google_client_secret', 'Client secret']]),
        net('ig', 'Публикует Reels сам. Нужен профессиональный аккаунт, привязанный к странице Facebook.', K.fb_app_id && K.fb_app_secret,
          h('div', { class: 'keys' }, h('label', { class: 'field' }, h('span', {}, 'Токен из Graph API Explorer'), token), h('button', { class: 'main', onclick: act(async () => { const a = await api('POST', '/api/accounts/instagram', { token: token.value }); toast(`Подключено: ${a.map(x => x.name).join(', ')}`); await draw(); }) }, 'Подключить Instagram')), [
            ['Создай приложение типа Business в ', link('Meta for Developers', 'https://developers.facebook.com/apps'), ' и вставь сюда App ID и App Secret (Settings, Basic).'],
            ['Открой ', link('Graph API Explorer', 'https://developers.facebook.com/tools/explorer'), ', выбери своё приложение и добавь права pages_show_list, pages_read_engagement, instagram_basic, instagram_content_publish, instagram_manage_insights. Последнее нужно, чтобы приходили просмотры.'],
            'Нажми Generate Access Token, отметь нужные страницы и вставь токен в поле, которое появится здесь. Обновлять его потом не нужно.'], [['fb_app_id', 'App ID'], ['fb_app_secret', 'App Secret']]),
        net('tt', 'Отправляет ролик в черновики, публикуешь в приложении одним нажатием. Полную автопубликацию TikTok даёт только приложениям, прошедшим его аудит.', K.tiktok_client_key && K.tiktok_client_secret, h('a', { class: 'btn main', href: '/oauth/tt/start' }, 'Подключить TikTok'), [
          ['Создай приложение в ', link('TikTok for Developers', 'https://developers.tiktok.com/apps'), ', платформа Desktop.'], 'Добавь продукты Login Kit и Content Posting API, право video.upload.',
          ['В Login Kit укажи адрес возврата: ', copy(meta.redirects.tt)], 'В режиме Sandbox добавь свои аккаунты в тестовые пользователи. Вставь сюда Client key и Client secret.'], [['tiktok_client_key', 'Client key'], ['tiktok_client_secret', 'Client secret']])),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: meta.tt_stats, onchange: act(async e => { meta = await api('POST', '/api/settings', { tt_stats: e.target.checked }); toast(e.target.checked ? 'Теперь подключи TikTok заново, чтобы он выдал новое право' : 'Сохранено'); }) }), h('span', {}, 'Забирать просмотры из TikTok', h('small', {}, 'Сначала добавь своему приложению в TikTok for Developers право video.list, иначе вход не откроется. YouTube и Instagram ничего лишнего не просят'))),
      h('div', { class: 'nets' }, pilotCard(), aiCard(),
      h('section', { class: 'net' }, h('h2', {}, 'Мат'), h('p', {}, 'Словарь уже встроен. Сюда допиши слова, которые тоже надо закрывать и запикивать.'), h('textarea', { rows: 3, value: meta.bad_words, 'aria-label': 'Свои слова', placeholder: 'через запятую', onchange: act(async e => { meta = await api('POST', '/api/settings', { bad_words: e.target.value }); toast('Сохранено'); }) })),
      h('section', { class: 'net' }, h('h2', {}, 'Отбор моментов'), h('label', { class: 'field' }, h('span', {}, 'Порог: ниже этого балла моменты не отмечаются'), h('input', { type: 'number', min: 0, max: 100, value: meta.threshold, onchange: save('threshold', 'Порог сохранён') })),
        tune.best && tune.best !== meta.threshold ? h('div', { class: 'warn' }, `По твоим решениям (${tune.count}) лучше подошёл бы порог ${tune.best}. `, h('button', { onclick: act(async () => { meta = await api('POST', '/api/settings', { threshold: tune.best }); toast('Порог изменён'); await draw(); }) }, `Поставить ${tune.best}`)) : h('p', { class: 'mute' }, tune.count < 10 ? `Когда наберётся 10 решений по оценённым моментам, подскажу порог. Сейчас ${tune.count}.` : 'Твои решения совпадают с текущим порогом.'),
        tune.count >= 10 ? h('details', {}, h('summary', {}, 'Что было бы при разных порогах'), h('div', { class: 'scroll' }, h('table', { class: 'tune' }, h('thead', {}, h('tr', {}, ['Порог', 'Годных', 'Лишних', 'Потеряно'].map(t => h('th', {}, t)))), h('tbody', {}, tune.rows.map(r => h('tr', {}, [r.t, r.taken, r.junk, r.lost].map(x => h('td', {}, x)))))))) : null,
        tune.why.length ? h('p', { class: 'mute' }, 'Почему отбрасываешь: ' + tune.why.map(([t, n]) => `${t.toLowerCase()} (${n})`).join(', ')) : null),
      h('section', { class: 'net' }, h('h2', {}, 'Рубрики'), h('p', {}, 'Надписи для историй, по одной на строку. {name} — стример, {delta} — на сколько изменился счётчик, {last} — сколько осталось, {day} — номер серии.'), h('textarea', { rows: 5, value: meta.rubrics.join('\n'), 'aria-label': 'Рубрики', onchange: act(async e => { meta = await api('POST', '/api/settings', { rubrics: e.target.value.split('\n') }); toast('Рубрики сохранены'); }) })),
      h('section', { class: 'net' }, h('h2', {}, 'Telegram'), h('p', {}, 'Бот пришлёт готовые ролики автопилота с кнопками, напишет о сильных моментах эфира, о сроках сдачи и ошибках. Пришлёшь ему ссылку, и автопилот возьмёт её в работу. Создай бота у @BotFather, вставь токен, напиши боту любое слово и подключи.'), keyForm([['tg_token', 'Токен бота']]), K.tg_token ? h('button', { onclick: act(async () => { const x = await api('POST', '/api/telegram'); meta.tg = true; toast(`Подключено: ${x.name}`); }) }, meta.tg ? 'Проверить ещё раз' : 'Подключить') : null),
      h('section', { class: 'net' }, h('h2', {}, 'Место на диске'), h('p', {}, `Записи ${gb(disk.sources)}, ролики ${gb(disk.clips)}, модели ${gb(disk.models)}, выгрузка ${gb(disk.out)}. Свободно ${gb(disk.free)}.`),
        h('label', { class: 'field' }, h('span', {}, 'Стирать записи старше, дней. Ролики остаются'), h('input', { type: 'number', min: 0, max: 365, value: meta.keep_days || '', placeholder: 'не стирать', onchange: save('keep_days', 'Сохранено') })),
        h('button', { onclick: act(async () => { const d = prompt('Стереть записи старше скольких дней? Готовые ролики останутся.', '7'); if (!d) return; const x = await api('POST', '/api/storage/clean', { days: +d }); toast(x.count ? `Стёрто: ${plural(x.count, 'запись', 'записи', 'записей')}` : 'Таких записей нет'); await draw(); }) }, 'Освободить место')),
      h('section', { class: 'net' }, h('h2', {}, 'Проверка системы'), h('p', {}, 'Покажет, всё ли работает на этом компьютере.'), h('button', { onclick: act(async () => { fill(sys, h('ul', { class: 'doc' }, (await api('GET', '/api/doctor')).map(x => h('li', { class: x.ok ? 'fine' : x.ok === false ? 'no' : 'look' }, h('b', {}, x.name), h('small', {}, x.text))))); }) }, 'Проверить'), sys),
      h('section', { class: 'net' }, h('h2', {}, 'Качество'),
        h('label', { class: 'field' }, h('span', {}, 'В каком качестве скачивать видео'), h('select', { onchange: act(async e => { meta = await api('POST', '/api/settings', { source_res: e.target.value }); toast('Сохранено, действует на новые загрузки'); }) }, [[1080, '1080p: быстро'], [1440, '1440p: заметно чётче'], [2160, '4K: чётче всего, файлы в разы тяжелее']].map(([k, t]) => h('option', { value: k, selected: k === meta.source_res }, t)))),
        h('p', { class: 'mute' }, 'Вертикальный кадр вырезается из широкого и растягивается, поэтому крупный исходник даёт больше всего чёткости. Если такого качества у видео нет, скачается лучшее из того, что есть.'),
        h('label', { class: 'field' }, h('span', {}, 'Как собирать ролики'), h('select', { onchange: act(async e => { meta = await api('POST', '/api/settings', { quality: e.target.value }); toast('Сохранено'); }) }, [['normal', 'Обычно: быстрее'], ['best', 'Максимум: дольше, мелкие детали чище']].map(([k, t]) => h('option', { value: k, selected: k === meta.quality }, t))))),
      h('section', { class: 'net speech' }, h('h2', {}, 'Распознавание речи'), h('div', { class: 'row' },
        h('label', { class: 'field' }, h('span', {}, 'Модель'), h('select', { onchange: act(async e => { meta = await api('POST', '/api/settings', { whisper_model: e.target.value }); toast('Модель выбрана'); }) }, Object.entries(meta.models).map(([k, t]) => h('option', { value: k, selected: k === meta.model }, `${k}: ${t}`)))),
        h('label', { class: 'field' }, h('span', {}, 'Язык видео, если не указан у самого видео'), h('select', { onchange: act(async e => { meta = await api('POST', '/api/settings', { language: e.target.value }); toast('Язык выбран'); }) }, [...Object.entries(meta.langs), ['', 'Определять самому']].map(([k, t]) => h('option', { value: k, selected: k === (meta.language || '') }, t))))))));
  }
  await draw();
}

// ---------- задачи ----------
let known = {}, timer, fails = 0;
async function jobsNow() {
  clearTimeout(timer);
  let list = null;
  try { list = await api('GET', '/api/jobs'); if (fails >= 3) toast('Связь с Нарезчиком восстановлена'); fails = 0; } catch { if (++fails === 3) toast('Нарезчик не отвечает. Проверь, что его окно не закрыто', true); }
  if (list) {
    const active = list.filter(j => j.status === 'running' || j.status === 'queued'), btn = $('#jobs-btn');
    btn.hidden = !list.length;
    btn.textContent = active.length ? `${plural(active.length, 'задача', 'задачи', 'задач')}${active[0].progress ? ` ${Math.round(active[0].progress * 100)}%` : ''}` : 'Задачи';
    btn.classList.toggle('busy', !!active.length);
    const word = { queued: 'в очереди', done: 'готово', error: 'ошибка', cancelled: 'отменено' };
    if (!$('#jobs').hidden) $('#jobs').replaceChildren(...list.map(j => h('div', { class: 'job' }, h('b', {}, j.title), h('span', { class: 'mute' }, j.status === 'running' ? j.message || 'выполняется' : word[j.status]),
      j.status === 'running' && h('progress', { max: 1, value: j.progress || 0 }), j.error && h('span', { class: 'err' }, j.error),
      ['queued', 'running'].includes(j.status) && !(j.kind === 'publish' && j.status === 'running') && h('button', { class: 'quiet', onclick: act(async () => { await api('POST', `/api/jobs/${j.id}/cancel`); jobsNow(); }) }, 'Отменить'))));
    const now = Object.fromEntries(list.map(j => [j.id, j.status]));
    if (Object.keys(now).some(k => now[k] !== known[k])) page?.refresh?.().catch(e => toast(e.message, true));
    known = now;
    timer = setTimeout(jobsNow, active.length ? 1000 : 4000);
  } else timer = setTimeout(jobsNow, 3000);
}
$('#jobs-btn').onclick = () => { const j = $('#jobs'); j.hidden = !j.hidden; $('#jobs-btn').setAttribute('aria-expanded', String(!j.hidden)); jobsNow(); };
addEventListener('jobs', jobsNow);
addEventListener('hashchange', route);
route(); jobsNow();
