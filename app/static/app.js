// Страницы и навигация.
import { $, act, api, fill, h, parseTime, plural, time, toast, upload } from './lib.js';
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
    const made = await (name === 'video' ? editor(box, id, meta, sub) : ({ banners: bannersPage, publish: publishPage, settings: settingsPage }[name] || videosPage)(box));
    if (mine !== turn) return made?.leave?.();
    fill(main, box);
    page = { ...made, id: name === 'video' ? id : null };
  } catch (e) { if (mine === turn) fill(main, h('p', { class: 'err' }, e.message)); }
}

// ---------- видео ----------
const SRC = { uploading: 'Загружается', queued: 'В очереди', downloading: 'Скачивается', analyzing: 'Разбирается', error: 'Не получилось' };
async function videosPage(root) {
  const grid = h('div', { class: 'grid' });
  const tr = h('input', { type: 'checkbox', checked: localStorage.tr !== '0', onchange: () => { localStorage.tr = tr.checked ? '1' : '0'; } });
  const url = h('input', { type: 'url', placeholder: 'Ссылка на YouTube, Twitch, Kick, VK Видео', 'aria-label': 'Ссылка на видео' });
  const from = h('input', { class: 'tc', placeholder: '0:00', 'aria-label': 'Скачать с' }), to = h('input', { class: 'tc', placeholder: 'конец', 'aria-label': 'Скачать до' });
  const prog = h('div', { class: 'up' });
  const send = async files => {
    for (const f of files) {
      const line = h('p', {}, f.name, h('progress', { max: 1, value: 0 }));
      prog.append(line);
      try { await upload(`/api/sources/upload?name=${encodeURIComponent(f.name)}&transcribe=${tr.checked}`, f, p => { line.lastChild.value = p; }); } catch (e) { toast(e.message, true); }
      line.remove(); jobsNow(); await draw();
    }
  };
  const file = h('input', { type: 'file', accept: 'video/*,.mkv,.ts,.flv', multiple: true, class: 'sr', onchange: () => { send([...file.files]); file.value = ''; } });
  const drop = h('label', { class: 'drop' }, file, h('b', {}, 'Перетащи видео сюда'), h('span', {}, 'или нажми, чтобы выбрать файл'));
  for (const n of ['dragover', 'dragleave', 'drop']) drop.addEventListener(n, e => { e.preventDefault(); drop.classList.toggle('over', n === 'dragover'); if (n === 'drop') send([...e.dataTransfer.files]); });
  root.append(h('section', { class: 'intake' }, drop,
    h('form', { class: 'link', onsubmit: e => { e.preventDefault(); go({ currentTarget: e.submitter }); } }, h('label', { class: 'field' }, h('span', {}, 'Или вставь ссылку'), url),
      h('div', { class: 'row' }, h('span', { class: 'mute' }, 'Только кусок: с'), from, h('span', { class: 'mute' }, 'до'), to, h('button', { class: 'main' }, 'Скачать')),
      h('label', { class: 'check' }, tr, 'Сразу распознать речь для субтитров'), prog)), grid);
  const go = act(async () => {
    const t = i => { if (!i.value.trim()) return null; const v = parseTime(i.value); if (v === null) throw new Error('Время пишется так: 1:23:45'); return v; };
    await api('POST', '/api/sources/url', { url: url.value, from: t(from), to: t(to), transcribe: tr.checked });
    url.value = from.value = to.value = ''; jobsNow(); await draw();
  });
  async function draw() {
    const list = await api('GET', '/api/sources');
    fill(grid, ...(list.length ? list.map(s => {
      const ready = s.status === 'ready';
      return h('article', { class: 'card' }, h(ready ? 'a' : 'div', { class: 'pic', href: ready ? `#/video/${s.id}` : null }, ready ? h('img', { src: `/media/poster/${s.id}`, alt: '', loading: 'lazy' }) : h('span', {}, SRC[s.status])),
        h('div', { class: 'cap' }, h(ready ? 'a' : 'b', { class: 'name', href: ready ? `#/video/${s.id}` : null }, s.title),
          h('span', { class: 'mute' }, ready ? `${time(s.duration)}, ${s.clips ? plural(s.clips, 'ролик', 'ролика', 'роликов') : 'ещё не нарезано'}` : ''), s.error && h('span', { class: 'err' }, s.error),
          s.status === 'error' && h('button', { onclick: act(async () => { await api('POST', `/api/sources/${s.id}/retry`); jobsNow(); await draw(); }) }, 'Повторить'),
          h('button', { class: 'quiet danger', onclick: act(async () => { if (confirm(`Удалить «${s.title}» и все его ролики? Файлы сотрутся с диска.`)) { await api('DELETE', `/api/sources/${s.id}`); await draw(); } }) }, 'Удалить')));
    }) : [h('p', { class: 'mute wide' }, 'Здесь появятся загруженные видео. Из каждого Нарезчик достанет яркие моменты и соберёт вертикальные ролики.')]));
  }
  await draw();
  return { refresh: draw };
}

// ---------- баннеры ----------
async function bannersPage(root) {
  const grid = h('div', { class: 'grid banners' });
  const file = h('input', { type: 'file', multiple: true, class: 'sr', accept: '.png,.jpg,.jpeg,.webp,.gif,.mp4,.mov,.webm', onchange: () => { send([...file.files]); file.value = ''; } });
  const send = async fs => { for (const f of fs) try { await api('PUT', `/api/banners/upload?name=${encodeURIComponent(f.name)}`, f); } catch (e) { toast(`${f.name}: ${e.message}`, true); } await draw(); };
  const drop = h('label', { class: 'drop low' }, file, h('b', {}, 'Перетащи баннеры сюда'), h('span', {}, 'PNG, JPG, WebP, GIF, MP4, MOV, WebM. Прозрачность и зелёный фон поддерживаются'));
  for (const n of ['dragover', 'dragleave', 'drop']) drop.addEventListener(n, e => { e.preventDefault(); drop.classList.toggle('over', n === 'dragover'); if (n === 'drop') send([...e.dataTransfer.files]); });
  root.append(drop, grid);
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
  root.append(h('div', { class: 'pub' }, h('section', {}, h('h1', {}, 'Готовые ролики'), clipsBox), form), log);
  let clips = [], accounts = [];
  const sel = new Set(), acc = new Set(), o = { privacy: '', paid: null, when: 'now', at: '', gap: 3 };

  const compose = (c, a) => [c.desc_start, c.description, c.desc_end, a.footer].map(x => (x || '').trim()).filter(Boolean).join('\n\n');
  function drawClips() {
    fill(clipsBox, ...(clips.length ? clips.map(c => h('article', { class: 'rc' + (sel.has(c.id) ? ' on' : '') },
      h('video', { src: `/media/clip/${c.id}?v=${c.rendered_at}`, controls: true, preload: 'metadata', playsInline: true }),
      h('div', {}, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: sel.has(c.id), onchange: e => { e.target.checked ? sel.add(c.id) : sel.delete(c.id); e.target.closest('.rc').classList.toggle('on', e.target.checked); drawForm(); } }), 'Публиковать'),
        h('input', { value: c.title, maxLength: 100, 'aria-label': 'Название', onchange: act(async e => { c.title = e.target.value; await api('PATCH', `/api/clips/${c.id}`, { title: c.title }); }) }),
        h('textarea', { rows: 3, value: c.description, placeholder: 'Описание и #хештеги', 'aria-label': 'Описание', onchange: act(async e => { c.description = e.target.value; await api('PATCH', `/api/clips/${c.id}`, { description: c.description }); }) }),
        (c.desc_start || c.desc_end) && h('small', { class: 'mute' }, `Добавим для ${c.profile}: ${c.desc_start || c.desc_end}`),
        h('span', { class: 'mute' }, `${time(c.duration)}, ${(c.size / 1e6).toFixed(1)} МБ${c.profile ? ', ' + c.profile : ''}`),
        h('div', { class: 'row' }, h('a', { class: 'btn', href: `/media/clip/${c.id}/download` }, 'Скачать'), h('a', { class: 'btn', href: `#/video/${c.source_id}/${c.id}` }, 'Изменить')))))
      : [h('p', { class: 'mute' }, 'Собранные ролики появятся здесь. Открой видео и нажми «Собрать».')]));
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
      dup.length ? h('p', { class: 'warn' }, `Один и тот же ролик уйдёт в несколько аккаунтов ${dup.map(k => NET[k]).join(' и ')}. За дубли соцсети режут охваты и банят. Лучше раздать разным аккаунтам разные ролики.`) : '',
      h('div', { class: 'choice' }, [['now', 'Сейчас'], ['plan', 'По расписанию']].map(([k, t]) => h('button', { 'aria-pressed': String(o.when === k), onclick: () => { o.when = k; drawForm(); } }, t))),
      ...(o.when === 'plan' ? [h('label', { class: 'field' }, h('span', {}, 'Первый ролик'), h('input', { type: 'datetime-local', value: o.at, onchange: e => { o.at = e.target.value; } })),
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
  const day = t => new Date(t * 1000).toLocaleString('ru', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  async function drawLog() {
    const posts = await api('GET', '/api/posts');
    fill(log, ...(posts.length ? [h('h2', {}, 'Отправленные и запланированные'), h('div', { class: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, ['Ролик', 'Аккаунт', 'Когда', 'Статус', ''].map(t => h('th', {}, t)))), h('tbody', {}, posts.map(p => {
      const later = p.status === 'published' && p.publish_at && p.live_at * 1000 > Date.now();
      return h('tr', {}, h('td', {}, p.title || p.clip_title), h('td', {}, p.account.name || 'отключён', h('small', {}, NET[p.account.platform])), h('td', {}, day(p.scheduled_at || p.published_at || p.created)),
        h('td', {}, h('span', { class: 'st ' + p.status }, later ? 'загружен, выйдет сам' : POST[p.status]), p.error && h('small', { class: 'err' }, p.error), p.submit_by && h('small', {}, `Сдать ${p.advertiser} до ${day(p.submit_by)}`)),
        h('td', {}, h('div', { class: 'row' }, p.url && h('a', { class: 'btn', href: p.url, target: '_blank', rel: 'noopener' }, 'Открыть'),
          p.status === 'draft_sent' && h('button', { onclick: act(async () => { await navigator.clipboard.writeText([p.title, p.description].filter(Boolean).join('\n\n')); toast('Описание скопировано'); }) }, 'Скопировать описание'),
          ['error', 'missed', 'cancelled'].includes(p.status) && h('button', { onclick: act(async () => { if (p.status === 'error' && !confirm('Проверь в аккаунте, что ролик не вышел. Отправить ещё раз?')) return; await api('POST', `/api/posts/${p.id}/retry`); await drawLog(); jobsNow(); }) }, 'Отправить сейчас'),
          !['queued', 'publishing'].includes(p.status) && h('button', { class: 'quiet danger', onclick: act(async () => { await api('DELETE', `/api/posts/${p.id}`); await drawLog(); }) }, p.status === 'scheduled' ? 'Отменить' : 'Убрать'))));
    }))))] : []));
  }
  async function refresh() {
    const fresh = (await api('GET', '/api/clips')).filter(c => c.status === 'done');
    if (JSON.stringify(fresh.map(c => [c.id, c.rendered_at])) !== JSON.stringify(clips.map(c => [c.id, c.rendered_at]))) {
      clips = fresh; for (const id of [...sel]) if (!clips.some(c => c.id === id)) sel.delete(id);
      drawClips(); drawForm();
    }
    await drawLog();
  }
  [clips, accounts] = await Promise.all([api('GET', '/api/clips').then(l => l.filter(c => c.status === 'done')), api('GET', '/api/accounts')]);
  drawClips(); drawForm(); await drawLog();
  const t = setInterval(() => drawLog().catch(() => {}), 15000);
  return { refresh, leave: () => clearInterval(t) };
}

// ---------- настройки ----------
async function settingsPage(root) {
  const link = (t, u) => h('a', { href: u, target: '_blank', rel: 'noopener' }, t);
  const keyForm = fields => {
    const ins = fields.map(([k, t]) => [k, h('input', { type: 'password', autocomplete: 'off', placeholder: meta.keys[k] ? 'сохранён' : '', 'aria-label': t }), t]);
    return h('div', { class: 'keys' }, ins.map(([, i, t]) => h('label', { class: 'field' }, h('span', {}, t), i)), h('button', { onclick: act(async () => { meta = await api('POST', '/api/settings', Object.fromEntries(ins.map(([k, i]) => [k, i.value]))); toast('Ключи сохранены'); await draw(); }) }, 'Сохранить ключи'));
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
    const K = meta.keys;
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
            ['Открой ', link('Graph API Explorer', 'https://developers.facebook.com/tools/explorer'), ', выбери своё приложение и добавь права pages_show_list, pages_read_engagement, instagram_basic, instagram_content_publish.'],
            'Нажми Generate Access Token, отметь нужные страницы и вставь токен в поле, которое появится здесь. Обновлять его потом не нужно.'], [['fb_app_id', 'App ID'], ['fb_app_secret', 'App Secret']]),
        net('tt', 'Отправляет ролик в черновики, публикуешь в приложении одним нажатием. Полную автопубликацию TikTok даёт только приложениям, прошедшим его аудит.', K.tiktok_client_key && K.tiktok_client_secret, h('a', { class: 'btn main', href: '/oauth/tt/start' }, 'Подключить TikTok'), [
          ['Создай приложение в ', link('TikTok for Developers', 'https://developers.tiktok.com/apps'), ', платформа Desktop.'], 'Добавь продукты Login Kit и Content Posting API, право video.upload.',
          ['В Login Kit укажи адрес возврата: ', copy(meta.redirects.tt)], 'В режиме Sandbox добавь свои аккаунты в тестовые пользователи. Вставь сюда Client key и Client secret.'], [['tiktok_client_key', 'Client key'], ['tiktok_client_secret', 'Client secret']])),
      h('section', { class: 'net speech' }, h('h2', {}, 'Распознавание речи'), h('div', { class: 'row' },
        h('label', { class: 'field' }, h('span', {}, 'Модель'), h('select', { onchange: act(async e => { meta = await api('POST', '/api/settings', { whisper_model: e.target.value }); toast('Модель выбрана'); }) }, Object.entries(meta.models).map(([k, t]) => h('option', { value: k, selected: k === meta.model }, `${k}: ${t}`)))),
        h('label', { class: 'field' }, h('span', {}, 'Язык видео'), h('select', { onchange: act(async e => { meta = await api('POST', '/api/settings', { language: e.target.value }); toast('Язык выбран'); }) }, [['ru', 'Русский'], ['en', 'Английский'], ['', 'Определять самому']].map(([k, t]) => h('option', { value: k, selected: k === (meta.language || '') }, t)))))));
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
