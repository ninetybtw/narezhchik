// Готовые стили. Раскладки и цвета «вебка + фон» и «игра крупно» — из комплекта «Ферма».
const GOLD = '#ffd700';
const text = (y, size = 104) => ({ style: 'bold', font: 'montserrat', size, color: '#ffffff', accent: GOLD, y });
const seam = 950 / 1920;
export const LOOKS = [
  { name: 'Вебка + залипалка', hint: 'Разговорные стримы: стример сверху, снизу залипалка, надпись на стыке', needs: 'fon', set: {
    layout: 'fon', punch: { on: true }, split: { ratio: seam, pos: 'top' }, fon: { room: 200, top: 'cam' }, hook: { ...text((950 + 100) / 1920, 96), dur: 0 },
    captions: { on: true, style: 'karaoke', font: 'montserrat', size: 112, color: '#ffffff', accent: GOLD, upper: true, y: (950 - 85) / 1920 } } },
  { name: 'Видео + залипалка', hint: 'Подкасты, фильмы, ролики: весь кадр сверху, снизу залипалка', needs: 'fon', set: {
    layout: 'fon', punch: { on: false }, split: { ratio: 0.44, pos: 'top' }, fon: { room: 180, top: 'full' }, hook: { ...text(0.487, 90), dur: 0 },
    captions: { on: true, style: 'karaoke', font: 'montserrat', size: 104, color: '#ffffff', accent: GOLD, upper: true, y: 0.39 } } },
  { name: 'Вебка + игра', hint: 'Игровые стримы: обведи вебку, остальное займёт игра', set: {
    layout: 'split', punch: { on: true }, split: { ratio: 0.4, pos: 'top' }, hook: { ...text(0.45, 96), dur: 0 },
    captions: { on: true, style: 'karaoke', font: 'montserrat', size: 112, color: '#ffffff', accent: GOLD, upper: true, y: 0.72 } } },
  { name: 'Игра крупно', hint: 'Игра занимает 70% кадра: подходит заказчикам с требованием от 60%', set: {
    layout: 'split', punch: { on: true }, split: { ratio: 0.3, pos: 'top' }, hook: { ...text(0.355, 90), dur: 3 },
    captions: { on: true, style: 'karaoke', font: 'montserrat', size: 108, color: '#ffffff', accent: GOLD, upper: true, y: 0.72 } } },
  { name: 'Кино', hint: 'Фильмы и сериалы: на весь экран, субтитры внизу, без подсветки', set: {
    layout: 'crop', punch: { on: false }, hook: { ...text(0.15, 88), dur: 3 },
    captions: { on: true, style: 'bold', font: 'rubik', size: 92, color: '#ffffff', accent: GOLD, upper: false, y: 0.74 } } },
  { name: 'Размытый фон', hint: 'Подходит любому видео: кадр целиком, по краям размытие', set: {
    layout: 'blur', zoom: 1.25, hook: { style: 'box', font: 'rubik', size: 84, color: '#111111', box_color: '#ffffff', accent: '#e0312d', y: 0.14, dur: 0 },
    captions: { on: true, style: 'karaoke', font: 'montserrat', size: 112, color: '#ffffff', accent: '#ffe14d', upper: true, y: 0.72 } } },
];
const ACCENTS = ['#ffd700', '#7cff4f', '#4fe3ff', '#ff5fa2', '#ff8a3d'];
const FONTS = ['montserrat', 'rubik', 'unbounded'];
const other = (list, now) => { const l = list.filter(x => x !== now); return l[Math.floor(Math.random() * l.length)]; };

export function merge(base, over) {
  const out = structuredClone(base);
  for (const [k, v] of Object.entries(over || {})) out[k] = v && typeof v === 'object' && !Array.isArray(v) && out[k] && typeof out[k] === 'object' ? merge(out[k], v) : structuredClone(v);
  return out;
}

// Меняет только оформление: цвет акцента, шрифт, вид надписи. Видео не трогает.
export function shuffle(s) {
  const accent = other(ACCENTS, s.captions.accent), font = other(FONTS, s.captions.font), box = Math.random() < 0.4;
  return merge(s, { captions: { accent, font, size: font === 'unbounded' ? 90 : 112 },
    hook: { font, accent: box ? '#e0312d' : accent, style: box ? 'box' : 'bold', color: box ? '#111111' : '#ffffff', box_color: '#ffffff', size: font === 'unbounded' ? 76 : 96 } });
}
