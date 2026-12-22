"""Мат в расшифровке: закрыть в субтитрах и запикать в звуке. Основа — словарь из комплекта «Ферма»."""
import re

ROOTS = re.compile(
    r"(?:^|[^а-яё])(?:"
    r"(?:на|по|о|ни|до|за|от|вы|рас|подъ?|при|а)?ху[йеёяюи](?!д)[а-яё]*"
    r"|(?:с|от|на|рас|вы|за|про|под|ис|о|у)?пизд[а-яё]*"
    r"|бля(?:[дт]ь?[а-яё]*|ха)?(?![а-яё])"
    r"|(?:за|вы|на|до|по|у|от|про|съ|разъ?|подъ?|объ?|взъ?|въ|при)?[её]б(?:а|у|л|н|ё|е|и|ы)[а-яё]*"
    r"|муд(?:ак|ил|озвон)[а-яё]*"
    r"|д[оа]лбо[её]б[а-яё]*"
    r")|\b(?:mother|cluster)?f(?:uc|u|\*+c?)k(?:\b|(?:ed|er|ers|in|ing|s|face|tard|boy|up|off)\b)|\b(?:bull|horse|dip|ape|bat)?sh(?:i|\*+)t(?:\b|(?:s|ty|ter|ting|head|show|hole|less)\b)"
    r"|\b(?:son)?b(?:i|\*+)tch(?:\b|(?:es|y|in|ing)\b)|\b(?:ass|arse)holes?\b|\bcunts?\b|\bpuss(?:y|ies)\b|\bcocksuck\w*|\bdick(?:head|s)?\b|\bnigg\w+|\bfag(?:got)?s?\b"
    r"|\bretard(?:ed|s)?\b|\bwhores?\b|\bsluts?\b|\bwank\w*|\btwats?\b|\bf\*{2,}\w*|\bs\*{2,}\w*", re.I)
SAFE = re.compile(r"(?:^|[^а-яё])(?:подстрахуй|страхуй|застрахуй|психуй|бляшк|бляха|ебилд|[её]бург)[а-яё]*", re.I)


def is_bad(word: str, extra=()) -> bool:
    w = word.strip().lower()
    if any(x and x in w for x in extra):
        return True
    return bool(ROOTS.search(w)) and not SAFE.search(w)


def mask(word: str) -> str:
    """Первая и последняя буква остаются, остальное — звёздочки."""
    a, core, b = re.match(r"^(\W*)(.*?)(\W*)$", word, re.S).groups()
    return a + (core[0] + "*" * (len(core) - 2) + core[-1] if len(core) > 2 else "**") + b


def bad_spans(words: list[dict], extra=(), pad=0.06, join=0.15) -> list[tuple[float, float]]:
    """Отрезки под запикивание. Соседние слова склеиваются в один."""
    out: list[list[float]] = []
    for w in sorted(words, key=lambda w: w["s"]):
        if not is_bad(w["w"], extra):
            continue
        s, e = max(0.0, w["s"] - pad), w["e"] + pad
        if out and s - out[-1][1] < join:
            out[-1][1] = max(e, out[-1][1])
        else:
            out.append([s, e])
    return [(round(s, 3), round(e, 3)) for s, e in out]
