"""Библиотека звуков и музыки: разделы, загрузка пачкой и архивом, повторы, одинаковая громкость."""
import hashlib
import logging
import re
import secrets
import shutil
import zipfile
from pathlib import Path

import numpy as np

from . import config, db, jobs, media, music

log = logging.getLogger("narezchik")
AUDIO = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".opus", ".aac", ".wma", ".aif", ".aiff"}
LONG = 20  # секунд: длиннее — это уже музыка
SECTIONS = {
    "sfx": {"hit": "Удары", "whoosh": "Вжухи и переходы", "meme": "Мемы", "laugh": "Смех и реакции", "win": "Победа и деньги", "fail": "Провал",
            "tense": "Напряжение", "ui": "Щелчки и сигналы", "game": "Игры и оружие", "other": "Другое"},
    "music": {"phonk": "Фонк", "energy": "Энергичная", "fun": "Весёлая", "epic": "Эпичная", "calm": "Спокойная", "sad": "Грустная", "tense": "Тревожная", "other": "Другое"},
}
# раздел угадываем по названию файла и папки; порядок важен: первое совпадение побеждает
WORDS = {
    "sfx": [("laugh", r"laugh|giggle|chuckle|crowd|applau|clap|cheer|boo+\b|gasp|scream|aww|смех|смеё|хохот|ржач|аплод|толпа|крик|вздох|ахх"),
            ("fail", r"fail|lose|loss|wrong|error|buzzer|sad.?trombone|wah.?wah|bruh|провал|ошибк|проигр|неверн|облом"),
            ("win", r"win|victor|success|correct|coin|cash|money|jackpot|level.?up|ta.?da|achiev|kaching|register|побед|деньг|монет|касс|успех|верно|джекпот"),
            ("tense", r"suspens|tension|riser|rise\b|heart.?beat|horror|scary|creep|drone|dramatic|dun.?dun|напряж|сердц|страш|ужас|хоррор|тревог|драм"),
            ("whoosh", r"whoo?sh|swoo?sh|swish|transition|sweep|slide|fly.?by|glitch|rewind|вжух|переход|свист|пролёт|глитч|перемот"),
            ("game", r"gun|shot|shoot|reload|sword|awp|headshot|explos|minecraft|roblox|\bcs\d?\b|csgo|case|laser|выстрел|взрыв|перезаряд|кейс|меч\b|ствол"),
            ("hit", r"hit|punch|boom|impact|slam|thud|bass.?drop|kick|bang|smash|knock|vine|удар|бум|бах|шлеп|грохот|стук|бас"),
            ("ui", r"click|pop|beep|ding|bell|notif|button|tick|type|keyboard|camera|shutter|mouse|ping|клик|щелч|щёлч|звонок|уведом|кнопк|писк|дзынь|камер|клавиат|тик\b"),
            ("meme", r"meme|мем|sus|amogus|among|sigma|yeet|oof|cat|duck|quack|goofy|cartoon|mlg|airhorn|прикол|кот|утка|мульт|гудок")],
    "music": [("phonk", r"phonk|фонк|drift|cowbell"), ("sad", r"\bsad|melanch|cry|груст|печал|слёз|тоск"), ("tense", r"suspens|tension|horror|dark|creep|mystery|тревож|страш|хоррор|напряж|мрач"),
              ("epic", r"epic|cinema|trailer|orchestr|hero|battle|эпич|трейлер|оркестр|битв"), ("calm", r"calm|lo.?fi|chill|ambient|relax|piano|soft|sleep|спокой|лоуфай|чилл|расслаб|пианино"),
              ("fun", r"fun|happy|comed|ukulele|quirky|silly|joy|весёл|весел|смешн|комед|радост"), ("energy", r"energ|trap|edm|house|techno|rock|dance|drum|bass|remix|hard|gym|энерг|трэп|трап|клуб|рок|танц|ремикс")],
}


def guess(kind: str, name: str, folder: str = "", bpm: float | None = None) -> str:
    """Раздел: сначала по папке (её назвал человек), потом по имени файла."""
    for text in (folder, name):
        low = re.sub(r"[_\-.]+", " ", text.lower())
        for key, title in SECTIONS[kind].items():  # папка уже называется как раздел
            if low.strip() == title.lower():
                return key
        for key, rx in WORDS[kind]:
            if re.search(rx, low):
                return key
    return "energy" if kind == "music" and (bpm or 0) >= 124 else "other"


def folder_of(kind: str) -> Path:
    return config.SFX if kind == "sfx" else config.MUSIC


def _level(loud: np.ndarray) -> dict:
    """Звуки приходят с разной громкостью и с тишиной в начале: запоминаем, на сколько поправить и сколько отрезать."""
    top = float(loud.max())
    return {"gain": round(max(-14.0, min(20.0, -13 - top)), 1), "lead": round(int(np.argmax(loud > top - 24)) * media.HOP, 2)}


def add(path: Path, name: str, folder: str = "", kind: str | None = None, note: str = "") -> tuple[str, dict | None]:
    """Забирает файл в библиотеку. → (что вышло: new, same или bad; запись)."""
    sha = hashlib.sha1(path.read_bytes()).hexdigest()
    for k in ("sfx", "music"):
        if old := next(iter(db.all(k, sha=sha)), None):
            return "same", {**old, "kind": k}
    loud = media.loudness(path)
    sec = len(loud) * media.HOP
    if not len(loud) or loud.max() < -58:
        return "bad", None
    kind = kind if kind in SECTIONS else "music" if sec >= LONG else "sfx"
    if kind == "music" and sec < 5:
        return "bad", None
    file = f"{secrets.token_hex(6)}{path.suffix.lower()}"
    shutil.copyfile(path, folder_of(kind) / file)
    more = music.analyse(path, sec) if kind == "music" else _level(loud)
    title = re.sub(r"\s+", " ", name.replace("_", " ")).strip()[:120] or "Без названия"
    return "new", {**db.insert(kind, {"name": title, "file": file, "sha": sha, "duration": round(sec, 2), "tag": guess(kind, name, folder, more.get("bpm")),
                                      "note": note[:200], **more}), "kind": kind}


def upgrade() -> None:
    """Звуки, загруженные до появления библиотеки: дописываем длину и громкость."""
    for x in db.all("sfx"):
        if x.get("duration") is None:
            p = config.SFX / x["file"]
            loud = media.loudness(p) if p.exists() else np.zeros(0)
            db.update("sfx", x["id"], duration=round(len(loud) * media.HOP, 2), **(_level(loud) if len(loud) else {}), **({"sha": hashlib.sha1(p.read_bytes()).hexdigest()} if p.exists() else {}))


def listing() -> dict:
    upgrade()

    def row(kind, x):
        return {"kind": kind, "tag": x.get("tag") or guess(kind, x["name"], "", x.get("bpm")), **{k: x.get(k) for k in ("id", "name", "duration", "bpm", "drop", "fav", "note", "gain", "lead", "created")}}
    order = lambda x: (not x["fav"], x["name"].lower())  # noqa: E731
    return {"sections": SECTIONS, "last": db.setting("library_last"), **{k: sorted((row(k, x) for x in db.all(k)), key=order) for k in SECTIONS}}


def change(kind: str, ids: list[str], body: dict) -> int:
    """Правит сразу несколько записей."""
    ch = {}
    if body.get("tag") in SECTIONS[kind]:
        ch["tag"] = body["tag"]
    if "fav" in body:
        ch["fav"] = bool(body["fav"])
    if "note" in body:
        ch["note"] = str(body["note"] or "")[:200]
    if str(body.get("name") or "").strip():
        ch["name"] = str(body["name"]).strip()[:120]
    n = 0
    for id in ids:
        n += bool(db.get(kind, id) and db.update(kind, id, **ch))
    return n


def move(kind: str, id: str) -> dict:
    """Звук ↔ музыка: короткий трек или длинный мем попал не туда."""
    x, to = db.get(kind, id), "music" if kind == "sfx" else "sfx"
    src = folder_of(kind) / x["file"]
    loud = media.loudness(src)
    if to == "music" and len(loud) * media.HOP < 5:
        raise media.MediaError("Для музыки звук слишком короткий: меньше пяти секунд")
    more = music.analyse(src, len(loud) * media.HOP) if to == "music" else _level(loud)
    shutil.copyfile(src, folder_of(to) / x["file"])
    new = db.insert(to, {**{k: x.get(k) for k in ("name", "file", "sha", "note", "fav")}, "duration": round(len(loud) * media.HOP, 2), "tag": guess(to, x["name"], "", more.get("bpm")), **more})
    drop(kind, [id])
    return {**new, "kind": to}


def drop(kind: str, ids: list[str]) -> int:
    n = 0
    for id in ids:
        if x := db.get(kind, id):
            db.delete(kind, id)
            (folder_of(kind) / x["file"]).unlink(missing_ok=True)
            n += 1
    return n


# ---------- архив ----------
MAX_FILES, MAX_ONE, MAX_ALL = 5000, 300_000_000, 8_000_000_000


def _name(i: zipfile.ZipInfo) -> str:
    """Архивы из Windows часто хранят русские имена в cp866, а Python читает их как cp437."""
    if i.flag_bits & 0x800:
        return i.filename
    try:
        return i.filename.encode("cp437").decode("cp866")
    except UnicodeError:
        return i.filename


def _zip_error(job, text, cancelled):
    (config.DATA / "in" / job["ref"]).unlink(missing_ok=True)


@jobs.handler("library", "net", _zip_error)
def unpack(job: dict, ctx: jobs.Ctx) -> None:
    """Разбирает архив: берёт только звук, остальное пропускает. Файлы наружу по путям из архива не пишем."""
    path = config.DATA / "in" / job["ref"]
    count, all_ = {"new": 0, "same": 0, "bad": 0, "skip": 0}, 0
    try:
        with zipfile.ZipFile(path) as z:
            items = [i for i in z.infolist() if not i.is_dir()]
            todo = [i for i in items if Path(_name(i)).suffix.lower() in AUDIO and "__MACOSX" not in i.filename and not Path(_name(i)).name.startswith(".")]
            count["skip"] = len(items) - len(todo)
            for k, i in enumerate(todo[:MAX_FILES]):
                if ctx.cancelled():
                    raise media.Cancelled()
                p = Path(_name(i).replace("\\", "/"))
                ctx.progress(k / len(todo), f"Разбираю звуки: {k + 1} из {len(todo)}")
                tmp = path.with_suffix(f".{k}{p.suffix.lower()}")
                try:
                    size = 0
                    with z.open(i) as src, open(tmp, "wb") as out:
                        while part := src.read(1 << 20):
                            size += len(part)  # считаем сами: размер в заголовке архива может врать
                            if size > MAX_ONE or all_ + size > MAX_ALL:
                                raise ValueError("слишком большой файл")
                            out.write(part)
                    all_ += size
                    count[add(tmp, p.stem, p.parent.name if str(p.parent) != "." else "", note=job["params"].get("note", ""))[0]] += 1
                except (ValueError, RuntimeError, zipfile.BadZipFile, NotImplementedError, OSError) as e:  # RuntimeError — файл под паролем
                    log.warning("Звук из архива: %s", e)
                    count["bad"] += 1
                finally:
                    tmp.unlink(missing_ok=True)
            count["bad"] += max(0, len(todo) - MAX_FILES)
    except zipfile.BadZipFile as e:
        raise media.MediaError("Архив не открылся. Подойдёт обычный .zip") from e
    finally:
        path.unlink(missing_ok=True)
    db.set_setting("library_last", {**count, "title": job["title"]})
