// Карточки стримеров: канал, записи, слежение за эфиром, что запомнено про кадр.
import { act, api, fill, h, plural, time, toast } from './lib.js';

export async function streamersPage(root, meta, jobs) {
  let list = await api('GET', '/api/streamers'), templates = await api('GET', '/api/templates'), cur = list[0]?.id || null, draft = null;
  const left = h('div', { class: 'client-list' }), right = h('section', { class: 'client' });
  root.append(h('div', { class: 'clients' }, left, right));
  const reload = async id => { list = await api('GET', '/api/streamers'); draft = null; cur = id && list.some(c => c.id === id) ? id : list[0]?.id || null; draw(); };
  function draw() {
    fill(left, h('button', { class: 'main', onclick: () => { draft = {}; draw(); } }, 'Новый стример'), h('h2', {}, 'Стримеры'),
      list.length ? list.map(s => h('button', { class: 'item clip' + (!draft && s.id === cur ? ' on' : ''), onclick: () => { cur = s.id; draft = null; draw(); } },
        h('span', {}, h('b', {}, s.name), h('small', {}, s.watch ? 'слежу за эфирами' : s.url || 'без ссылки')))) : h('p', { class: 'mute' }, 'Пока никого нет.'));
    const s = list.find(x => x.id === cur);
    if (draft) return edit(draft);
    s ? show(s) : fill(right, h('h1', {}, 'Зачем карточка стримера'), h('p', {}, 'Один раз обведи вебку и чужую рекламу, и каждый новый ролик с этим стримером начнётся уже с ними. Ещё здесь видны записи канала, а программа может сама записывать его эфиры.'));
  }
  function show(s) {
    const box = h('div', { class: 'vods' });
    const know = [s.face && 'рамка вебки', s.ads?.length && `закрыто рекламы: ${s.ads.length}`, s.template && 'шаблон', s.lang && `язык: ${meta.langs[s.lang].toLowerCase()}`, s.description && 'начало описания', s.words?.length && `подсказок для речи: ${s.words.length}`].filter(Boolean);
    fill(right, h('h1', {}, s.name), s.url && h('p', {}, h('a', { href: s.url, target: '_blank', rel: 'noopener' }, s.url)),
      h('p', {}, know.length ? `Помню: ${know.join(', ')}.` : 'Пока ничего не запомнено. Открой ролик с этим стримером, обведи вебку и нажми «Запомнить для стримера».'),
      s.no_banner && h('p', { class: 'warn' }, 'Программа этого стримера не платит за ролики с чужим баннером.'), s.ne_brat && h('p', {}, h('b', {}, 'Не брать: '), s.ne_brat),
      s.url && h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: s.watch, onchange: act(async e => { await api('PATCH', `/api/streamers/${s.id}`, { watch: e.target.checked }); await reload(s.id); }) }),
        h('span', {}, 'Записывать эфиры самому', h('small', {}, 'Раз в минуту проверяю канал, пока программа открыта. Час эфира занимает 3–4 ГБ'))),
      s.url && s.watch && h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: s.auto, onchange: act(async e => { await api('PATCH', `/api/streamers/${s.id}`, { auto: e.target.checked }); await reload(s.id); }) }),
        h('span', {}, 'И сразу делать из них ролики', h('small', {}, 'Автопилот соберёт ролики после эфира и спросит, выкладывать ли'))),
      h('div', { class: 'row' }, s.url && h('button', { class: 'main', onclick: act(async () => { fill(box, h('p', { class: 'mute' }, 'Читаю канал…')); try { vods(s, box, await api('GET', `/api/streamers/${s.id}/videos`)); } catch (e) { fill(box); throw e; } }) }, 'Показать записи канала'),
        s.url && h('button', { onclick: act(async () => { await api('POST', '/api/sources/url', { url: s.url, live: true, transcribe: true, streamer: s.id }); jobs(); toast('Записываю эфир. Он появился в списке видео'); }) }, 'Записать эфир сейчас'),
        h('button', { onclick: () => { draft = structuredClone(s); draw(); } }, 'Изменить'),
        h('button', { class: 'quiet danger', onclick: act(async () => { if (confirm(`Удалить карточку «${s.name}»? Видео и ролики останутся.`)) { await api('DELETE', `/api/streamers/${s.id}`); await reload(); } }) }, 'Удалить')), box);
  }
  function vods(s, box, vs) {
    const pick = new Set(), go = h('button', { class: 'main', disabled: true, onclick: act(async () => {
      for (const v of vs.filter(v => pick.has(v.url))) await api('POST', '/api/sources/url', { url: v.url, transcribe: true, chat: true, streamer: s.id });
      jobs(); toast(`Скачиваю: ${plural(pick.size, 'запись', 'записи', 'записей')}`); location.hash = '#/'; }) }, 'Отметь записи');
    fill(box, vs.length ? [h('div', { class: 'items' }, vs.map(v => h('label', { class: 'item' }, h('input', { type: 'checkbox', onchange: e => { e.target.checked ? pick.add(v.url) : pick.delete(v.url); go.disabled = !pick.size; go.textContent = pick.size ? `Скачать ${plural(pick.size, 'запись', 'записи', 'записей')}` : 'Отметь записи'; } }),
      h('span', {}, h('b', {}, v.title), h('small', {}, [v.date && new Date(v.date * 1000).toLocaleDateString('ru'), v.duration && time(v.duration), v.have && 'уже скачана'].filter(Boolean).join(', ')))))), go] : h('p', { class: 'mute' }, 'Записей на канале не нашлось.'));
  }
  function edit(d) {
    const v = { name: '', url: '', description: '', ne_brat: '', words: [], ignore_chat: [], template: null, lang: null, no_banner: false, min_score: null, per_stream: null, ...d };
    const f = (t, el, hint) => h('label', { class: 'field' }, h('span', {}, t), el, hint && h('small', {}, hint)), text = (k, area, ph) => h(area ? 'textarea' : 'input', { value: v[k], rows: 2, placeholder: ph || '', oninput: e => { v[k] = e.target.value; } });
    const words = (k, ph) => h('input', { value: v[k].join(', '), placeholder: ph, oninput: e => { v[k] = e.target.value.split(','); } }), num = (k, ph) => h('input', { type: 'number', min: 1, max: 100, value: v[k] ?? '', placeholder: ph, oninput: e => { v[k] = e.target.value || null; } });
    fill(right, h('h1', {}, d.id ? `Изменить: ${d.name}` : 'Новый стример'),
      h('div', { class: 'two' }, f('Имя, как в надписях', text('name', false, 'Строго')), f('Ссылка на канал', text('url', false, 'https://www.twitch.tv/strogo'), 'Twitch, YouTube, Kick'),
        f('Начало описания поста', text('description', true, 'twitch.tv/strogo #строго')), f('Что не брать', text('ne_brat', true, 'Разговоры о семье'), 'Читают нейросети, когда оценивают моменты'),
        f('Имена и сленг', words('words', 'Строго, дроп, апгрейд'), 'Подсказка для распознавания речи'), f('Кого не считать в чате', words('ignore_chat', 'ники ботов и модераторов')),
        f('Шаблон оформления', h('select', { onchange: e => { v.template = e.target.value || null; } }, h('option', { value: '' }, 'Без шаблона'), templates.map(t => h('option', { value: t.id, selected: t.id === v.template }, t.name)))),
        f('Язык', h('select', { onchange: e => { v.lang = e.target.value || null; } }, [['', 'Как в настройках'], ...Object.entries(meta.langs)].map(([k, t]) => h('option', { value: k, selected: k === (v.lang || '') }, t))), 'На нём распознаётся речь и пишутся надписи'),
        f('Моментов с одного эфира', num('per_stream', 'сколько найдётся')), f('Минимальный балл', num('min_score', `как в настройках, ${meta.threshold}`))),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: v.no_banner, onchange: e => { v.no_banner = e.target.checked; } }), 'Его программа не принимает чужие баннеры'),
      h('div', { class: 'row' }, h('button', { class: 'main', onclick: act(async () => { const { id, created, face, ads, watch, auto, hold, ...body } = v; const r = id ? await api('PATCH', `/api/streamers/${id}`, body) : await api('POST', '/api/streamers', body); await reload(r.id); toast('Карточка сохранена'); }) }, 'Сохранить'),
        h('button', { class: 'quiet', onclick: () => { draft = null; draw(); } }, 'Отмена')));
  }
  draw();
}
