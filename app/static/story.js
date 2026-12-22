// Сборка истории: куски по порядку времени и переключатели частей.
import { act, api, fill, h, parseTime, time, toast } from './lib.js';

export function storyForm({ spec, title, parent, candidates, edit, submit, suggest, close, play, rubrics }) {
  const o = { teaser: true, cards: true, replay: true, chat: true, question: '', counter: null, ...(spec || {}) };
  let parts = candidates.map(c => ({ card: '', ...c })), peak = spec?.peak || null;
  let pts = (o.counter?.points || []).map(p => ({ ...p }));
  const name = h('input', { value: title || '', placeholder: 'Поспорил *на лям*' }), question = h('input', { value: o.question, maxLength: 60, placeholder: 'Он ещё *вернётся*?' });
  const label = h('input', { value: o.counter?.label || '', maxLength: 20, placeholder: 'баланс' }), unit = h('input', { value: o.counter?.unit || '', maxLength: 6, placeholder: '₽', class: 'tc' });
  const rows = h('div', { class: 'parts' }), nums = h('div', { class: 'parts' }), sum = h('p', { class: 'mute' }), note = h('div', {});
  const counter = () => { const full = pts.filter(c => c.t != null && c.v != null); return full.length ? { label: label.value, unit: unit.value ? ` ${unit.value.trim()}` : '', points: full } : null; };
  const rub = h('select', { onchange: act(async () => { if (!rub.value) return; try { name.value = (await api('POST', '/api/rubric', { source_id: parent.id, rubric: rub.value, counter: counter() })).title; } catch (e) { rub.value = ''; throw e; } }) }, h('option', { value: '' }, 'Своя надпись'), rubrics.map(t => h('option', { value: t, selected: t === spec?.rubric }, t.replaceAll('*', '').replace('{name}', parent.who?.name || 'Имя').replace('{delta}', 'сумма').replace('{last}', 'остаток').replace('{day}', 'N'))));
  const flags = {};
  const flag = (k, text) => { flags[k] = h('input', { type: 'checkbox', checked: o[k], onchange: total }); return h('label', { class: 'check' }, flags[k], text); };
  const on = () => parts.filter(p => p.on).sort((a, b) => a.start - b.start);

  function total() {
    const p = on(), last = p.at(-1);
    let s = p.reduce((a, x) => a + x.end - x.start, 0);
    if (p.length > 1) { if (flags.teaser.checked) s += 1.5 + (flags.cards.checked ? 1.2 : 0); if (flags.cards.checked) s += 1.2 * p.slice(1).filter((x, i) => x.card || x.start - p[i].end >= 60).length; }
    if (flags.replay.checked && last) s += 3;
    sum.textContent = p.length < 2 ? 'Отметь хотя бы два куска' : `Примерно ${time(s)}. ${s > 60 ? 'Лучше уложиться в минуту.' : 'Развязка — последний кусок.'}`;
  }
  const cell = (p, k) => { const i = h('input', { class: 'tc', value: time(p[k], true), 'aria-label': k === 'start' ? 'Начало' : 'Конец', onchange: () => {
    const v = parseTime(i.value);
    if (v === null || (k === 'start' ? v >= p.end : v <= p.start) || v > parent.duration) { toast('Проверь время куска', true); i.value = time(p[k], true); return; }
    p[k] = v; peak = null; total(); } }); return i; };
  function draw() {
    fill(rows, parts.map(p => h('div', { class: 'part' }, h('input', { type: 'checkbox', checked: p.on, 'aria-label': 'Взять кусок', onchange: e => { p.on = e.target.checked; peak = null; total(); } }),
      h('div', {}, h('div', { class: 'row' }, cell(p, 'start'), '–', cell(p, 'end'), play && h('button', { class: 'quiet', onclick: () => play(p) }, 'Смотреть')),
        p.label && h('small', {}, p.label), h('input', { value: p.card, maxLength: 60, placeholder: 'Своя плашка перед куском', 'aria-label': 'Плашка', onchange: e => { p.card = e.target.value; total(); } })))));
    fill(nums, pts.map((c, i) => h('div', { class: 'row' }, h('input', { class: 'tc', value: c.t == null ? '' : time(c.t, true), placeholder: '1:20:05', 'aria-label': 'Когда', onchange: e => { c.t = parseTime(e.target.value); } }),
      h('input', { class: 'num', type: 'number', value: c.v ?? '', placeholder: 'сколько', 'aria-label': 'Число', onchange: e => { c.v = e.target.value === '' ? null : +e.target.value; } }),
      h('button', { class: 'quiet', onclick: () => { pts.splice(i, 1); draw(); } }, 'Убрать'))), h('button', { class: 'quiet', onclick: () => { pts.push({ t: null, v: null }); draw(); } }, 'Добавить число'));
    total();
  }
  const box = h('div', { class: 'story' }, h('h2', {}, edit ? 'Изменить историю' : 'История из кусков'),
    h('p', { class: 'mute' }, 'Ролик начнётся с финала на пару секунд, потом покажет, как всё к нему пришло. Программа сама напишет «за 3 часа до этого».'),
    !edit && parent.transcript === 'ready' && h('button', { onclick: act(async () => {
      const r = await suggest();
      if (!r.story) return fill(note, h('p', { class: 'warn' }, `Истории нет: ${r.reason}`));
      parts = r.story.parts.map(p => ({ ...p, card: '', on: true, label: '' })); peak = r.story.peak; pts = r.story.counter?.points || [];
      label.value = r.story.counter?.label || ''; unit.value = r.story.counter?.unit || ''; question.value = r.story.question; name.value = r.story.title;
      fill(note, h('p', { class: 'warn' }, [r.reason, ...(r.notes || []), 'Проверь факты и числа по записи.'].join(' '))); draw();
    }) }, 'Найти историю нейросетью'), note, rows, sum,
    flag('teaser', 'Начать с финала'), flag('cards', 'Плашки со временем'), flag('replay', 'Замедленный повтор в конце'), flag('chat', parent.chat ? 'Сообщения чата в развязке' : 'Сообщения чата (чат не загружен)'),
    h('label', { class: 'field' }, h('span', {}, 'Вопрос зрителю в конце'), question),
    h('details', { open: pts.length > 0 }, h('summary', {}, 'Счётчик: баланс, проигрыш, смерти'), h('p', { class: 'mute' }, 'Впиши время на записи и число, которое назвал стример. Между ними счётчик пробежит сам.'),
      h('div', { class: 'row' }, h('label', { class: 'field' }, h('span', {}, 'Подпись'), label), h('label', { class: 'field' }, h('span', {}, 'Знак'), unit)), nums),
    !edit && h('label', { class: 'field' }, h('span', {}, 'Рубрика: сумму возьмёт из счётчика'), rub), !edit && h('label', { class: 'field' }, h('span', {}, 'Надпись на весь ролик'), name),
    h('button', { class: 'main', onclick: act(async () => {
      const p = on(), full = pts.filter(c => c.t != null && c.v != null);
      if (p.length < 2) throw new Error('Отметь хотя бы два куска');
      if (pts.length && full.length < 2) throw new Error('Счётчику нужны хотя бы два числа со временем');
      if (rub.value && !edit) name.value = (await api('POST', '/api/rubric', { source_id: parent.id, rubric: rub.value, counter: counter() })).title; // числа могли поправить
      await submit({ rubric: rub.value, parts: p.map(({ start, end, card }) => ({ start, end, card })), peak, ...Object.fromEntries(Object.entries(flags).map(([k, i]) => [k, i.checked])),
        question: question.value, title: name.value, counter: counter() });
    }) }, edit ? 'Пересобрать историю' : 'Собрать историю'),
    h('button', { class: 'quiet', onclick: close }, 'Отмена'));
  draw();
  return box;
}
