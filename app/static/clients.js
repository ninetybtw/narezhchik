// Карточки заказчиков: условия, вопросы, правка и разбор текста условий.
import { act, api, fill, h, toast } from './lib.js';

const NETS = { tt: 'TikTok', ig: 'Reels', yt: 'Shorts' };
const MODE = { '': 'не указано', full: 'Весь ролик', middle: 'В середине', early: 'В первых 30%', once: 'Короткая вставка' };
const PCT = ['min_area', 'min_width', 'game_share'];
const NUM = { min_area: 'Баннер занимает от, % экрана', min_width: 'Ширина баннера от, %', game_share: 'Игра занимает от, % экрана', dur: 'Длина вставки, сек', min_len: 'Ролик от, сек', max_len: 'Ролик до, сек',
  max_speed: 'Ускорение до, раз', submit_days: 'Сдать за, дней', min_views: 'Порог просмотров', day_first: 'Роликов в первый день', day_next: 'Роликов в день дальше', refresh_days: 'Баннер меняют раз в, дней' };
const YES = { sound: 'Звук баннера обязателен', chroma: 'Баннер дают на зелёном фоне', center_solid: 'Центр баннера непрозрачный', clear_icons: 'Не заезжать под кнопки приложения', native_min: 'Баннер нельзя уменьшать',
  no_banner: 'Чужая реклама запрещена', case: 'Сайт с кейсами или казино' };
const TEXT = { rate: 'Ставка', contact: 'Куда писать и сдавать', source: 'Откуда условия', note: 'Заметка', desc_start: 'Начало описания поста', desc_end: 'Конец описания поста' };

export async function clientsPage(root, meta) {
  let list = await api('GET', '/api/advertisers'), cur = list[0].id, draft = null, proof = [];
  const left = h('nav', { class: 'client-list', style: 'height:auto;display:grid' }), right = h('section', { class: 'client' });
  root.append(h('div', { class: 'clients' }, left, right));
  const reload = async id => { list = await api('GET', '/api/advertisers'); draft = null; proof = []; cur = id && list.some(c => c.id === id) ? id : list[0].id; draw(); };

  function draw() {
    const item = c => h('button', { class: 'item clip' + (!draft && c.id === cur ? ' on' : ''), onclick: () => { cur = c.id; draft = null; proof = []; draw(); } }, h('span', {}, h('b', {}, c.name), h('small', {}, c.rate || 'ставка не указана')));
    fill(left, h('button', { class: 'main', onclick: () => { draft = { ...blank(), isNew: true }; proof = []; draw(); } }, 'Новый заказчик'),
      h('h2', {}, 'Платят за баннер'), list.filter(c => c.kind === 'banner').map(item), h('h2', {}, 'Платят за нарезки'), list.filter(c => c.kind === 'streamer').map(item));
    draft ? edit() : show(list.find(c => c.id === cur));
  }
  const blank = () => ({ name: '', kind: 'banner', rate: '', contact: '', note: '', source: '', checked: '', platforms: ['tt', 'ig', 'yt'], games: [], manual: [], ask: [], desc_start: '', desc_end: '', mode: null,
    ...Object.fromEntries(Object.keys(NUM).map(k => [k, null])), ...Object.fromEntries(Object.keys(YES).map(k => [k, false])) });

  function show(c) {
    const need = [c.no_banner && 'без чужой рекламы', c.mode && `баннер: ${MODE[c.mode].toLowerCase()}`, c.min_area && `от ${Math.round(c.min_area * 100)}% экрана`, c.min_width && `от ${Math.round(c.min_width * 100)}% ширины`, c.dur && `вставка ${c.dur} сек`, c.sound && 'со звуком',
      c.native_min && 'не меньше исходного размера', c.center_solid && 'непрозрачный центр', c.clear_icons && 'не под кнопками', c.game_share && `игра от ${Math.round(c.game_share * 100)}% экрана`, c.games.length && `только ${c.games.join(', ')}`,
      c.min_len && `ролик от ${c.min_len} сек`, c.max_len && `ролик до ${c.max_len} сек`, c.max_speed && `ускорение до ×${c.max_speed}`, c.day_next && `до ${c.day_next} роликов в день${c.day_first ? `, в первый — ${c.day_first}` : ''}`].filter(Boolean);
    const when = [c.min_views && `порог ${c.min_views.toLocaleString('ru')} просмотров`, c.submit_days && `сдать за ${c.submit_days} дней после публикации`].filter(Boolean);
    fill(right, h('h1', {}, c.name), h('p', {}, [c.rate, c.platforms.map(p => NETS[p]).join(', ')].filter(Boolean).join('. ')),
      c.case && h('p', { class: 'warn' }, 'Сайт с кейсами. TikTok запрещает такую рекламу: ролик и аккаунт могут снести. Решать тебе.'),
      h('div', {}, h('h3', {}, 'Условия'), h('p', {}, need.length ? need.join(', ') : 'Точных требований к баннеру нет: спроси у заказчика.'), when.length ? h('p', {}, when.join(', ')) : null, c.note && h('p', { class: 'mute' }, c.note)),
      c.manual.length ? h('div', {}, h('h3', {}, 'Проверить глазами'), h('ul', {}, c.manual.map(t => h('li', {}, t)))) : null,
      c.ask.length ? h('div', {}, h('h3', {}, 'Спросить у заказчика'), h('ul', {}, c.ask.map(t => h('li', {}, t)))) : null,
      c.contact && h('p', {}, `Связь: ${c.contact}`),
      h('p', { class: 'mute' }, c.checked ? `Условия сверены ${c.checked}.` : `Условия ещё не сверяли. Источник: ${c.source || 'не указан'}.`),
      h('div', { class: 'row' }, h('button', { class: 'main', onclick: act(async () => { await api('PUT', `/api/advertisers/${c.id}`, { checked: new Date().toLocaleDateString('ru') }); await reload(c.id); toast('Дата сверки сохранена'); }) }, 'Сверил сегодня'),
        h('button', { onclick: () => { draft = structuredClone(c); draw(); } }, 'Изменить'),
        c.edited && h('button', { class: 'quiet danger', onclick: act(async () => { if (!confirm(c.own ? `Удалить карточку «${c.name}»?` : 'Вернуть исходную карточку? Твои правки пропадут.')) return; await api('DELETE', `/api/advertisers/${c.id}`); await reload(c.own ? null : c.id); }) }, c.own ? 'Удалить' : 'Вернуть исходную')));
  }

  function edit() {
    const d = draft, field = (label, el) => h('label', { class: 'field' }, h('span', {}, label), el), why = k => { const p = proof.find(x => x.field === k); return p && h('small', { class: p.ok ? '' : 'warnt' }, p.ok ? `«${p.text}»` : 'Проверь: этого нет в тексте условий'); };
    const text = (k, area) => h(area ? 'textarea' : 'input', { value: d[k] || '', rows: 2, oninput: e => { d[k] = e.target.value; } });
    const lines = k => h('textarea', { rows: 3, value: d[k].join('\n'), oninput: e => { d[k] = e.target.value.split('\n'); } });
    const num = k => h('input', { type: 'number', step: 'any', min: 0, value: d[k] == null ? '' : PCT.includes(k) ? Math.round(d[k] * 1000) / 10 : d[k], oninput: e => { const v = e.target.value; d[k] = v === '' ? null : PCT.includes(k) ? +v / 100 : +v; } });
    const src = h('textarea', { rows: 5, placeholder: 'Вставь пост из канала или правила из бота' });
    fill(right, h('h1', {}, d.isNew ? 'Новый заказчик' : `Изменить: ${d.name}`),
      d.isNew && h('div', { class: 'field' }, h('span', {}, 'Условия текстом. Нейросеть разложит их по полям, а ты проверишь'), src, h('button', { onclick: act(async () => { const r = await api('POST', '/api/advertisers/parse', { name: d.name, text: src.value }); draft = { ...blank(), ...r.card, name: r.card.name || d.name, isNew: true }; proof = r.proof; draw(); toast('Карточка заполнена, проверь поля'); }) }, 'Заполнить нейросетью')),
      h('div', { class: 'two' }, field('Название', text('name')), field('Кто платит', h('select', { onchange: e => { d.kind = e.target.value; } }, [['banner', 'Рекламодатель за баннер'], ['streamer', 'Стример за нарезки']].map(([k, t]) => h('option', { value: k, selected: k === d.kind }, t)))),
        Object.entries(TEXT).map(([k, t]) => h('div', {}, field(t, text(k)), why(k)))),
      h('div', { class: 'row' }, Object.entries(NETS).map(([k, t]) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: d.platforms.includes(k), onchange: e => { d.platforms = e.target.checked ? [...d.platforms, k] : d.platforms.filter(x => x !== k); } }), t))),
      h('div', { class: 'two' }, h('div', {}, field('Когда виден баннер', h('select', { onchange: e => { d.mode = e.target.value || null; } }, Object.entries(MODE).map(([k, t]) => h('option', { value: k, selected: k === (d.mode || '') }, t)))), why('mode')),
        field('Только эти игры, через запятую', h('input', { value: d.games.join(', '), oninput: e => { d.games = e.target.value.split(','); } })), Object.entries(NUM).map(([k, t]) => h('div', {}, field(t, num(k)), why(k)))),
      h('div', { class: 'two' }, Object.entries(YES).map(([k, t]) => h('div', {}, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: d[k], onchange: e => { d[k] = e.target.checked; } }), t), why(k)))),
      field('Проверить глазами, по строке на пункт', lines('manual')), field('Спросить у заказчика, по строке на вопрос', lines('ask')),
      h('div', { class: 'row' }, h('button', { class: 'main', onclick: act(async () => { const { isNew, id, own, edited, ...body } = d; if (!body.platforms.length) throw new Error('Отметь хотя бы одну площадку'); const r = isNew ? await api('POST', '/api/advertisers', body) : await api('PUT', `/api/advertisers/${id}`, body); await reload(r.id); toast('Карточка сохранена'); }) }, 'Сохранить карточку'),
        h('button', { class: 'quiet', onclick: () => { draft = null; proof = []; draw(); } }, 'Отмена')));
    right.scrollIntoView({ block: 'start' });
  }
  draw();
}
