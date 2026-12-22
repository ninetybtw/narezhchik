// Библиотека звуков и музыки: своя страница и окошко выбора в редакторе.
import { act, api, fill, h, plural, time, toast, upload } from './lib.js';

const KINDS = { sfx: 'Звуки', music: 'Музыка' };
const player = new Audio();
let playing = null;
player.onended = () => { playing?.replaceChildren('▶'); playing = null; };

export function hush() { player.pause(); playing?.replaceChildren('▶'); playing = null; }
function listen(x) { // один проигрыватель на всё: новый звук глушит прежний
  const b = h('button', { class: 'play-s', 'aria-label': `Слушать «${x.name}»`, onclick: e => {
    e.preventDefault(); e.stopPropagation();
    if (playing === b) return hush();
    hush(); playing = b; b.replaceChildren('■');
    player.src = `/media/${x.kind}/${x.id}`; player.volume = Math.min(1, 10 ** ((x.gain || 0) / 20)); player.currentTime = 0;
    player.play().catch(() => { hush(); toast('Браузер не смог проиграть этот файл, но в ролике он прозвучит', true); });
  } }, '▶');
  return b;
}
const length = x => !x.duration ? 'не читается' : x.duration < 20 ? `${x.duration.toFixed(1).replace('.', ',')} сек` : time(x.duration);
const about = x => [length(x), x.bpm && `${Math.round(x.bpm)} уд/мин`, x.drop && `сильное место ${time(x.drop)}`].filter(Boolean).join(', ');
const fits = (x, q) => q.toLowerCase().split(/\s+/).every(w => `${x.name} ${x.note || ''}`.toLowerCase().includes(w));

function shelf(kind, lib, row, tools) { // поиск, разделы и список; рисует понемногу, чтобы тысяча звуков не тормозила
  let q = '', tag = '', shown = 60;
  const chips = h('div', { class: 'choice' }), list = h('div', { class: 'lib-list' }), search = h('input', { type: 'search', placeholder: 'Поиск по названию', 'aria-label': 'Поиск', oninput: () => { q = search.value.trim(); shown = 60; draw(); } });
  function draw() {
    const all = lib[kind], names = { fav: '★ Избранное', ...lib.sections[kind] }, count = k => all.filter(x => k === 'fav' ? x.fav : x.tag === k).length;
    fill(chips, h('button', { 'aria-pressed': String(!tag), onclick: () => { tag = ''; draw(); } }, `Все ${all.length}`),
      Object.entries(names).map(([k, n]) => [k, n, count(k)]).filter(([k, , c]) => c || k === tag).map(([k, n, c]) => h('button', { 'aria-pressed': String(tag === k), onclick: () => { tag = tag === k ? '' : k; shown = 60; draw(); } }, `${n} ${c}`)));
    const got = all.filter(x => (!tag || (tag === 'fav' ? x.fav : x.tag === tag)) && (!q || fits(x, q)));
    tools?.(got);
    fill(list, got.length ? got.slice(0, shown).map(row) : h('p', { class: 'mute' }, all.length ? 'Ничего не нашлось.' : kind === 'sfx' ? 'Звуков пока нет.' : 'Музыки пока нет.'), got.length > shown && h('button', { onclick: () => { shown += 120; draw(); } }, `Показать ещё, осталось ${got.length - shown}`));
  }
  draw();
  return { box: h('div', { class: 'lib' }, search, chips, list), draw };
}

// Окно выбора: Promise с записью или null.
export async function pick(kind, title) {
  const lib = await api('GET', '/api/library');
  return new Promise(done => {
    const end = x => { hush(); dlg.close(); dlg.remove(); done(x); };
    const s = shelf(kind, lib, x => h('div', { class: 'lib-row' }, listen(x), h('span', {}, h('b', {}, x.name), h('small', {}, about(x))), h('button', { class: 'main', onclick: () => end(x) }, 'Взять')));
    const dlg = h('dialog', { class: 'picker', oncancel: e => { e.preventDefault(); end(null); } }, h('div', { class: 'row head' }, h('h2', {}, title), h('button', { class: 'quiet', onclick: () => end(null) }, 'Закрыть')),
      lib[kind].length ? s.box : h('p', {}, 'Здесь пока пусто. ', h('a', { href: '#/sounds', onclick: () => end(null) }, 'Открыть библиотеку'), ' и загрузить.'));
    document.body.append(dlg); dlg.showModal();
  });
}

export async function soundsPage(root, jobs) {
  let kind = localStorage.lib === 'music' ? 'music' : 'sfx', lib = await api('GET', '/api/library'), picked = new Set(), view = null, last = JSON.stringify(lib.last);
  const tabs = h('div', { class: 'choice big' }), body = h('div', {}), bulk = h('div', { class: 'bulk' }), prog = h('div', { class: 'up' }), result = h('p', { class: 'mute' });
  const note = h('input', { placeholder: 'Например: Pixabay, свободная лицензия', 'aria-label': 'Откуда звуки' });

  async function take(files) { // files: [{file, folder}]
    const sum = { new: 0, same: 0, bad: 0 }, bar = h('progress', { max: 1, value: 0 }), line = h('p', {}, h('span', {}, 'Загружаю'), bar), zips = files.filter(f => /\.zip$/i.test(f.file.name)), rest = files.filter(f => /\.(mp3|wav|ogg|m4a|flac|opus|aac|wma|aiff?)$/i.test(f.file.name));
    if (!zips.length && !rest.length) return toast('Здесь нет звуков. Подойдут mp3, wav, ogg, m4a, flac и архив zip', true);
    prog.append(line);
    try {
      for (const z of zips) { await upload(`/api/library/zip?name=${encodeURIComponent(z.file.name)}&note=${encodeURIComponent(note.value)}`, z.file, p => { bar.value = p; }); jobs(); toast('Архив принят, разбираю. Ход виден в задачах'); }
      let i = 0;
      const one = async () => { while (i < rest.length) { const { file, folder } = rest[i++]; try { const x = await upload(`/api/library/upload?name=${encodeURIComponent(file.name)}&folder=${encodeURIComponent(folder)}&note=${encodeURIComponent(note.value)}`, file); sum[x.same ? 'same' : 'new']++; } catch { sum.bad++; } bar.value = (sum.new + sum.same + sum.bad) / rest.length; line.firstChild.textContent = `Загружаю ${sum.new + sum.same + sum.bad} из ${rest.length}`; } };
      await Promise.all([one(), one(), one()]);
      if (rest.length) result.textContent = say(sum);
    } finally { line.remove(); }
    await reload();
  }
  const say = c => [`Добавлено: ${c.new}`, c.same && `уже были: ${c.same}`, c.bad && `не открылись: ${c.bad}`, c.skip && `не звуки: ${c.skip}`].filter(Boolean).join(', ') + '.';
  async function walk(items) { // папки, которые бросили мышью, обходим сами
    const out = [], dive = async (e, folder) => {
      if (e.isFile) out.push({ file: await new Promise((a, b) => e.file(a, b)), folder });
      else { const r = e.createReader(); for (;;) { const part = await new Promise((a, b) => r.readEntries(a, b)); if (!part.length) break; for (const x of part) await dive(x, e.name); } }
    };
    for (const e of items.map(i => i.webkitGetAsEntry?.()).filter(Boolean)) await dive(e, '');
    return out;
  }
  const plain = l => [...l].map(file => ({ file, folder: file.webkitRelativePath?.split('/').at(-2) || '' }));
  const input = (label, more) => { const i = h('input', { type: 'file', multiple: true, class: 'sr', ...more, onchange: act(async () => { const l = plain(i.files); i.value = ''; await take(l); }) }); if (more.dir) i.webkitdirectory = true; return h('label', { class: 'btn' }, label, i); };
  const drop = h('div', { class: 'drop sounds-drop' }, h('b', {}, 'Перетащи сюда звуки, музыку, папку или архив zip'), h('span', {}, 'Хоть тысячу сразу. Программа сама разложит их по разделам, выровняет громкость и уберёт повторы'),
    h('div', { class: 'row' }, input('Выбрать файлы', { accept: 'audio/*,.zip,.opus,.flac' }), input('Выбрать папку', { dir: true })));
  for (const n of ['dragover', 'dragleave', 'drop']) drop.addEventListener(n, act(async e => { e.preventDefault(); drop.classList.toggle('over', n === 'dragover'); if (n === 'drop') await take(await walk([...e.dataTransfer.items])); }));

  const change = async (ids, b) => { await api('PATCH', `/api/library/${kind}`, { ids, ...b }); for (const x of lib[kind]) if (ids.includes(x.id)) Object.assign(x, b); };
  function row(x) {
    const extra = h('div', { class: 'lib-more', hidden: true });
    return h('div', { class: 'lib-row' }, h('input', { type: 'checkbox', checked: picked.has(x.id), 'aria-label': `Отметить «${x.name}»`, onchange: e => { e.target.checked ? picked.add(x.id) : picked.delete(x.id); tools(); } }), listen(x),
      h('span', {}, h('b', {}, x.name), h('small', {}, [about(x), x.note].filter(Boolean).join(', '))),
      h('select', { 'aria-label': 'Раздел', onchange: act(async e => { await change([x.id], { tag: e.target.value }); view.draw(); }) }, Object.entries(lib.sections[kind]).map(([k, n]) => h('option', { value: k, selected: k === x.tag }, n))),
      h('button', { class: 'quiet star', 'aria-pressed': String(!!x.fav), 'aria-label': 'Избранное', onclick: act(async () => { await change([x.id], { fav: !x.fav }); view.draw(); }) }, x.fav ? '★' : '☆'),
      h('button', { class: 'quiet', 'aria-label': `Изменить «${x.name}»`, onclick: () => { extra.hidden = !extra.hidden; if (!extra.hidden) fill(extra, h('label', { class: 'field' }, h('span', {}, 'Название'), h('input', { value: x.name, onchange: act(async e => { await change([x.id], { name: e.target.value }); view.draw(); }) })),
        h('label', { class: 'field' }, h('span', {}, 'Откуда звук, лицензия'), h('input', { value: x.note || '', onchange: act(async e => { await change([x.id], { note: e.target.value }); toast('Сохранено'); }) })),
        h('button', { onclick: act(async () => { await api('POST', `/api/library/${kind}/${x.id}/move`); await reload(); toast(kind === 'sfx' ? 'Теперь это музыка' : 'Теперь это звук'); }) }, kind === 'sfx' ? 'Перенести в музыку' : 'Перенести в звуки')); } }, 'Изменить'), extra);
  }
  let found = [];
  function tools(got) {
    if (got) found = got;
    const ids = [...picked];
    fill(bulk, h('button', { class: 'quiet', onclick: () => { const all = found.every(x => picked.has(x.id)); for (const x of found) all ? picked.delete(x.id) : picked.add(x.id); view.draw(); } }, found.length && found.every(x => picked.has(x.id)) ? 'Снять отметки' : `Отметить всё на экране: ${found.length}`),
      ids.length ? [h('b', {}, `Отмечено: ${ids.length}`), h('select', { 'aria-label': 'Переложить в раздел', onchange: act(async e => { await change(ids, { tag: e.target.value }); picked.clear(); view.draw(); }) }, h('option', { value: '' }, 'Переложить в…'), Object.entries(lib.sections[kind]).map(([k, n]) => h('option', { value: k }, n))),
        h('button', { class: 'quiet danger', onclick: act(async () => { if (!confirm(`Удалить: ${plural(ids.length, 'запись', 'записи', 'записей')}? В роликах, где они стояли, станет тихо.`)) return; await api('POST', `/api/library/${kind}/delete`, { ids }); picked.clear(); await reload(); }) }, 'Удалить')] : null);
  }
  function draw() {
    fill(tabs, Object.entries(KINDS).map(([k, n]) => h('button', { 'aria-pressed': String(k === kind), onclick: () => { hush(); kind = localStorage.lib = k; picked.clear(); draw(); } }, `${n} ${lib[k].length}`)));
    view = shelf(kind, lib, row, tools); fill(body, view.box); view.box.insertBefore(bulk, view.box.lastChild);
  }
  async function reload() { lib = await api('GET', '/api/library'); if (JSON.stringify(lib.last) !== last) { last = JSON.stringify(lib.last); result.textContent = `${lib.last.title}. ${say(lib.last)}`; } draw(); }
  root.append(h('h1', {}, 'Звуки и музыка'), drop, prog, h('label', { class: 'field from' }, h('span', {}, 'Откуда эти звуки: запишется к каждому, чтобы потом не гадать о правах'), note), result, tabs, body,
    h('p', { class: 'mute' }, 'Чужие треки соцсети узнают сами: звук отключат или пришлют страйк. Клади свои, купленные или свободные, а популярный трек добавляй из библиотеки TikTok или Instagram при публикации.'));
  draw();
  return { refresh: async () => { const x = await api('GET', '/api/library'); if (x.sfx.length + x.music.length !== lib.sfx.length + lib.music.length || JSON.stringify(x.last) !== last) await reload(); }, leave: hush };
}
