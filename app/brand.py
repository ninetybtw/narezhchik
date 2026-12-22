"""Фирменный стиль: цветофильтры, логотипы, свои шрифты и набор оформления, который надевается на ролик целиком."""
import io
import secrets
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import config, db, media


# ---------- цвет ----------
def _matrix(sat=1.0, contrast=1.0, gain=(1, 1, 1), lift=(0, 0, 0)) -> list[list[float]]:
    """Строки R, G, B: три множителя и сдвиг, всё в долях от 0 до 1."""
    luma = np.array([.2126, .7152, .0722])
    m = np.eye(3) * sat + np.outer(np.ones(3), luma) * (1 - sat)
    m = contrast * np.diag(gain) @ m
    off = 0.5 * (1 - contrast) + np.array(lift, float)
    return [[round(float(v), 4) for v in (*m[i], off[i])] for i in range(3)]


GRADES = {
    "juice": ("Сочный", _matrix(1.28, 1.08)),
    "kino": ("Кино", _matrix(.92, 1.14, (1.05, 1, .95), (.01, 0, .035))),
    "warm": ("Тёплый", _matrix(1.08, 1.03, (1.08, 1.01, .9))),
    "cold": ("Холодный", _matrix(1.02, 1.05, (.92, 1, 1.1))),
    "neon": ("Неон", _matrix(1.35, 1.12, (1.06, .92, 1.12), (.02, -.01, .05))),
    "film": ("Плёнка", _matrix(.78, .88, (1.04, 1, .93), (.05, .045, .04))),
    "bw": ("Чёрно-белый", _matrix(0, 1.12)),
}


def grade(look: dict) -> np.ndarray | None:
    """Матрица 3×4 с учётом силы фильтра. Предпросмотр считает её так же."""
    if look.get("grade") not in GRADES:
        return None
    k = max(0.0, min(1.0, float(look.get("power", 1))))
    return np.eye(3, 4) + k * (np.array(GRADES[look["grade"]][1]) - np.eye(3, 4))


def cube(m: np.ndarray, size: int = 17) -> str:
    """Матрица → таблица цветов .cube для ffmpeg."""
    v = np.linspace(0, 1, size)
    b, g, r = np.meshgrid(v, v, v, indexing="ij")  # быстрее всех бежит красный
    p = np.stack([r, g, b, np.ones_like(r)], -1).reshape(-1, 4) @ m.T
    return f"LUT_3D_SIZE {size}\n" + "\n".join("%.5f %.5f %.5f" % tuple(x) for x in np.clip(p, 0, 1)) + "\n"


# ---------- логотип ----------
def add_logo(raw: Path, title: str) -> dict:
    """Любую картинку приводит к PNG разумного размера."""
    file = f"{secrets.token_hex(6)}.png"
    out = config.LOGOS / file
    media.run_ffmpeg(["-i", str(raw), "-frames:v", "1", "-vf", "scale='min(900,iw)':-1,format=rgba", str(out)])
    w, h = media.image_size(out)
    return db.insert("logos", {"name": title, "file": file, "width": w, "height": h})


def logo_file(id: str | None) -> tuple[dict, Path] | None:
    x = db.get("logos", id) if id else None
    return (x, config.LOGOS / x["file"]) if x and (config.LOGOS / x["file"]).exists() else None


# ---------- шрифты ----------
FONTS = {  # id: (семейство внутри файла шрифта, файл)
    "montserrat": ("Montserrat ExtraBold", "Montserrat-ExtraBold.ttf"),
    "rubik": ("Rubik", "Rubik-Bold.ttf"),
    "unbounded": ("Unbounded ExtraBold", "Unbounded-ExtraBold.ttf"),
}


def family(id: str | None) -> str:
    """Имя шрифта для ASS. Своему шрифту при загрузке даём имя, которое ни с чем не совпадёт."""
    if id not in FONTS and id and db.get("fonts", id):
        return f"Narezchik {id}"
    return FONTS.get(id, FONTS["montserrat"])[0]


def fonts_dir() -> Path:
    """libass читает одну папку: если есть свои шрифты, встроенные кладём к ним."""
    if not db.all("fonts"):
        return config.FONTS
    for _, name in FONTS.values():
        if not (config.OWN_FONTS / name).exists():
            (config.OWN_FONTS / name).write_bytes((config.FONTS / name).read_bytes())
    return config.OWN_FONTS


def add_font(data: bytes, title: str) -> dict:
    from fontTools.ttLib import TTFont, TTLibError

    try:
        f = TTFont(io.BytesIO(data), fontNumber=-1)
        chars, os2, upm = f.getBestCmap() or {}, f["OS/2"], f["head"].unitsPerEm
    except (TTLibError, KeyError, OSError, AssertionError, ValueError) as e:
        raise media.MediaError("Файл не похож на шрифт. Подойдут .ttf и .otf") from e
    latin = not all(ord(c) in chars for c in "АЯаяё")
    if latin and not all(ord(c) in chars for c in "AZaz09"):
        raise media.MediaError("В этом шрифте нет ни русских, ни английских букв")
    if os2.fsType & 0x0002 and not os2.fsType & 0x000C:
        raise media.MediaError("Автор шрифта запретил встраивать его в видео. Возьми другой")
    if "fvar" in f:
        from fontTools.varLib.instancer import instantiateVariableFont

        axes = {a.axisTag: a.maxValue if a.axisTag == "wght" and a.maxValue <= 800 else min(a.maxValue, 800) if a.axisTag == "wght" else a.defaultValue
                for a in f["fvar"].axes}
        f = instantiateVariableFont(f, axes)  # берём жирное начертание
        os2 = f["OS/2"]
    x = db.insert("fonts", {"name": title[:60] + (" (только латиница)" if latin else ""), "latin": latin})
    name = f"Narezchik {x['id']}"
    for r in list(f["name"].names):
        if r.nameID in (1, 2, 3, 4, 6, 16, 17, 21, 22, 25):
            f["name"].removeNames(nameID=r.nameID)
    for k, v in ((1, name), (2, "Regular"), (3, name), (4, name), (6, name.replace(" ", ""))):
        f["name"].setName(v, k, 3, 1, 0x409)
        f["name"].setName(v, k, 1, 0, 0)
    os2.usWeightClass, os2.fsSelection = 400, 0x40
    f["head"].macStyle = 0
    file = f"{x['id']}.{'otf' if 'CFF ' in f else 'ttf'}"
    f.save(config.OWN_FONTS / file)
    tall = (os2.usWinAscent + os2.usWinDescent) or (f["hhea"].ascent - f["hhea"].descent)
    up = os2.usWinAscent if os2.usWinAscent + os2.usWinDescent else f["hhea"].ascent
    # k переводит высоту строки ASS в кегль canvas, a — доля над базовой линией
    return db.update("fonts", x["id"], file=file, k=round(upm / tall, 4), a=round(up / tall, 4))


@lru_cache
def _parts() -> dict:
    text = ("style", "font", "size", "color", "accent", "box_color", "anim")
    return {"logo": None, "tag": None, "outro": None, "look": ("grade", "power"), "captions": (*text, "upper"), "hook": text, "bar": ("on", "color")}


def pick(settings: dict) -> dict:
    """Из оформления ролика — только то, что узнаётся как стиль канала."""
    return {k: {n: v for n, v in settings.get(k, {}).items() if not names or n in names} for k, names in _parts().items()}


def default() -> dict:
    b = db.get("brands", db.setting("brand") or "")
    return b["settings"] if b else {}
