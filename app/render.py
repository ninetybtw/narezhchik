"""Сборка вертикального ролика 1080×1920 одной командой ffmpeg."""
import copy
import subprocess
from functools import lru_cache
from pathlib import Path

from . import banners, captions, config, media, overlays, story
from .profanity import bad_spans, is_bad, mask

W, H = config.OUT_W, config.OUT_H
FON_BG = "0x0b0b10"  # цвет фона нарисованных залипалок

DEFAULTS = {
    "layout": "blur", "zoom": 1.0, "crop_x": 0.5,
    "split": {"face": [0.0, 0.0, 0.3, 0.3], "ratio": 0.36, "pos": "top"},
    "fon": {"id": None, "start": 0, "room": 0}, "ads": [],
    "speed": 1.0, "volume": 1.0, "fps": 30, "loud": True,
    "mat": {"mask": True, "clean": "youtube"},
    "punch": {"on": False}, "bar": {"on": False, "color": "#ffd700"}, "sfx": {"id": None, "volume": 0.5},
    "music": {"id": None, "start": 0.0, "volume": 0.35, "duck": True, "only": False, "beat": False}, "follow": [],
    "banner": {"id": None, "mode": "full", "at": 3, "dur": 0, "x": 0.05, "y": 0.62, "w": 0.9, "opacity": 1.0,
               "fade": True, "chroma": False, "chroma_color": "#00ff00", "sound": True, "volume": 1.0, "duck": True,
               "auto": True, "where": "middle", "stop": "blur", "repeat": False},
    "captions": {"on": False, "style": "karaoke", "font": "montserrat", "size": 112, "color": "#ffffff",
                 "accent": "#ffe14d", "box_color": "#000000", "y": 0.52, "upper": True, "chunks": None},
    "hook": {"text": "", "style": "box", "font": "rubik", "size": 84, "color": "#111111", "box_color": "#ffffff",
             "accent": "#e0312d", "y": 0.14, "dur": 0},
    "profile": None,
}


def merge(base: dict, over: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = merge(out[k], v) if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out


def clamp(v, lo, hi):
    return max(lo, min(hi, float(v)))


def even(x: float) -> int:
    return max(2, round(x / 2) * 2)


def out_duration(clip: dict) -> float:
    return (clip["end"] - clip["start"]) / clamp(clip["settings"].get("speed", 1), 0.5, 2)


def _filter_path(p: Path) -> str:
    """Путь внутри filter_complex: на Windows надо экранировать двоеточие диска."""
    return str(p).replace("\\", "/").replace(":", r"\:").replace("'", r"\'\''")


@lru_cache
def encoder() -> list[str]:
    """Видеокарта, если она реально работает; иначе процессор."""
    for args in (["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "0", "-maxrate", "16M",
                  "-bufsize", "24M"],
                 ["-c:v", "h264_videotoolbox", "-b:v", "10M", "-maxrate", "16M"]):
        test = [config.ffmpeg(), "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=s=640x360:d=0.2", *args,
                "-pix_fmt", "yuv420p", "-f", "null", "-"]
        if subprocess.run(test, capture_output=True).returncode == 0:
            return args
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-maxrate", "16M", "-bufsize", "24M"]


def base_words(clip: dict, words: list[dict]) -> list[dict]:
    """Слова ролика во времени ролика без баннера-паузы."""
    speed = clamp(clip["settings"].get("speed", 1), 0.5, 2)
    return [{**w, "s": max(0.0, (w["s"] - clip["start"]) / speed), "e": (min(w["e"], clip["end"]) - clip["start"]) / speed}
            for w in words if w["e"] > clip["start"] and w["s"] < clip["end"]]


def timeline(clip: dict, banner: dict | None, words: list[dict] = (), source: dict | None = None) -> tuple[float, tuple | None]:
    """Полная длина ролика и баннер-пауза (когда, сколько) или None."""
    base = out_duration(clip)
    b = merge(DEFAULTS, clip["settings"])["banner"]
    speed = clamp(clip["settings"].get("speed", 1), 0.5, 2)
    joints = [(t - clip["start"]) / speed for t in (source or {}).get("joints") or [] if clip["start"] + 1 < t < clip["end"] - 0.5]
    p = banners.pause(b, base, banner, [w for w in base_words(clip, words) if not w.get("x")], joints)
    return base + (p[1] if p else 0), p


def beeps(clip: dict, words: list[dict], pause=None, extra=()) -> list[tuple[float, float]]:
    """Где запикивать мат, во времени готового ролика."""
    out = []
    for s, e in bad_spans(base_words(clip, words), extra):
        out += captions.split_pause(s, e, pause)
    return out


PUNCH = {"zoom": 0.12, "up": 0.2, "hold": 1.5, "down": 0.3}  # приближение на сильной фразе
BEAT = {"zoom": 0.07, "up": 0.06, "hold": 0.02, "down": 0.35}  # толчок в такт музыке


def look_at(track: list[dict], start: float, speed: float) -> str:
    """Выражение ffmpeg: середина кадра (доля ширины) для каждого плана."""
    out, was = f"{track[0]['x']:.3f}", track[0]["x"]
    for p in track[1:80]:
        t = (p["t"] - start) / speed
        out += f"+({p['x'] - was:.3f})*gte(t,{t:.3f})"
        was = p["x"]
    return out


def punch(label: str, times: list[float], w: int, h: int, tag: str, k: dict = PUNCH) -> str:
    """Плавно увеличивает середину кадра в указанные секунды. Размер кадра не меняется."""
    z = "1+" + "+".join(f"{k['zoom']}*clip((t-{t:.3f})/{k['up']},0,1)*(1-clip((t-{t + k['up'] + k['hold']:.3f})/{k['down']},0,1))"
                        for t in times)
    return (f"[{label}]split[pa{tag}][pb{tag}];[pb{tag}]scale=w='2*trunc({w}*({z})/2)':h='2*trunc({h}*({z})/2)':eval=frame[pc{tag}];"
            f"[pa{tag}][pc{tag}]overlay=x='(W-w)/2':y='(H-h)/2':eval=frame[{label}z]")


def shade(k: float) -> str:
    """Затемнение как полупрозрачный чёрный слой: так же рисует предпросмотр."""
    return f"lutyuv=y=16+(val-16)*{k}:u=128+(val-128)*{k}:v=128+(val-128)*{k}"


STOP = {"blur": f"gblur=sigma=18:enable='{{on}}',{shade(0.8)}:enable='{{on}}'", "dim": f"{shade(0.6)}:enable='{{on}}'",
        "gray": f"hue=s=0:enable='{{on}}',{shade(0.8)}:enable='{{on}}'", "none": "null"}


def build(clip: dict, source: dict, src_path: Path, banner: dict | None, banner_path: Path | None, ass_path: Path,
          chunks: list[dict], words: list[dict] = (), fon_path: Path | None = None, extra=(), fon_square: bool = False, punches=(), sfx: Path | None = None, song: Path | None = None) -> tuple[list[str], str]:
    """Возвращает аргументы ffmpeg и текст ASS-файла (его надо записать до запуска)."""
    s = merge(DEFAULTS, clip["settings"])
    speed = clamp(s["speed"], 0.5, 2)
    fps = 60 if int(s["fps"]) == 60 else 30
    dur = (clip["end"] - clip["start"]) / speed
    total, pause = timeline(clip, banner, words, source)
    inputs = ["-ss", f"{clip['start']:.3f}", "-t", f"{clip['end'] - clip['start']:.3f}", "-i", str(src_path)]
    n = 1
    f = [f"[0:v:0]setpts=(PTS-STARTPTS)/{speed},fps={fps},scale=trunc(iw*sar/2)*2:ih:out_color_matrix=bt709:out_range=tv,setsar=1,format=yuv420p[src0]"]
    last = "src0"
    for i, ad in enumerate(s["ads"][:8]):  # чужая реклама на записи
        f.append(story.blur_box(last, f"ad{i}", *map(float, ad), tag=f"a{i}"))
        last = f"ad{i}"
    f.append(f"[{last}]null[src]")

    # --- кадр ---
    cx = clamp(s["crop_x"], 0, 1)
    x, y, w, h = s["split"]["face"]
    w, h = clamp(w, .05, 1), clamp(h, .05, 1)
    x, y = clamp(x, 0, 1 - w), clamp(y, 0, 1 - h)
    face = f"crop=iw*{w}:ih*{h}:iw*{x}:ih*{y}"
    layout = s["layout"]
    zoom = s["punch"]["on"] and len(punches) > 0
    cam = "facez" if zoom else "face"
    if layout == "fon" and not fon_path:
        raise media.MediaError("Выбери фон под вебку")
    swing = BEAT if s["music"]["beat"] and song else PUNCH
    if layout == "crop":
        z = clamp(s["zoom"], 1, 4)
        x0 = f"'clip(iw*({look_at(s['follow'], clip['start'], speed)})-{W / 2:.0f},0,iw-{W})'" if s["follow"] else f"(iw-{W})*{cx}"
        f.append(f"[src]scale={even(W * z)}:{even(H * z)}:force_original_aspect_ratio=increase,crop={W}:{H}:{x0}:(ih-{H})/2[v0]")
    elif layout == "cam":
        f.append(f"[src]{face},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}[v0]")
    elif layout in ("split", "fon"):
        top = even(H * clamp(s["split"]["ratio"], .2, .7))
        if layout == "fon":
            inputs += ["-stream_loop", "-1", "-ss", f"{max(0, float(s['fon']['start'])):.3f}", "-t", f"{dur:.3f}", "-i", str(fon_path)]
            room = int(clamp(s["fon"]["room"], 0, 400)) // 2 * 2  # тёмная полоса под надпись на стыке с вебкой
            free = H - top - room
            how = (f"scale={W}:{free}:out_color_matrix=bt709:out_range=tv:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={W}:{free}:(ow-iw)/2:(oh-ih)/2:color={FON_BG}"
                   if fon_square else f"scale={W}:{free}:out_color_matrix=bt709:out_range=tv:force_original_aspect_ratio=increase,crop={W}:{free}")
            pad_y = 0 if s["split"]["pos"] == "bottom" else room
            f.append(f"[src]null[a];[{n}:v:0]setpts=PTS-STARTPTS,fps={fps},{how},pad={W}:{H - top}:0:{pad_y}:color={FON_BG},setsar=1[b]")
            n, cx = n + 1, 0.5
        else:
            f.append("[src]split[a][b]")
        f += [f"[a]{face},scale={W}:{top}:force_original_aspect_ratio=increase,crop={W}:{top}[face]",
              f"[b]scale={W}:{H - top}:force_original_aspect_ratio=increase,crop={W}:{H - top}:(iw-{W})*{cx}:(ih-{H - top})/2[game]",
              *([punch("face", punches, W, top, "f", swing)] if zoom else []),
              (f"[game][{cam}]" if s["split"]["pos"] == "bottom" else f"[{cam}][game]") + "vstack[v0]"]
    else:
        ar = source["width"] / source["height"]
        fit_w, fit_h = (W, W / ar) if ar > W / H else (H * ar, H)
        z = clamp(s["zoom"], 1, 4)
        fw, fh = even(fit_w * z), even(fit_h * z)
        f += ["[src]split[a][b]",
              "[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=9,"
              f"scale={W}:{H}:flags=bilinear,{shade(0.78)}[bg]",
              f"[b]scale={fw}:{fh},crop='min(iw,{W})':'min(ih,{H})':(iw-ow)*{cx}:(ih-oh)/2[fg]",
              "[bg][fg]overlay=(W-w)/2:(H-h)/2[v0]"]
    last = "v0"
    if zoom and layout not in ("split", "fon"):
        f.append(punch("v0", punches, W, H, "v", swing))
        last = "v0z"
    if pause:  # замираем: повторяем один кадр нужное число раз
        on = f"between(t,{pause[0]:.4f},{pause[0] + pause[1] - 0.5 / fps:.4f})"
        f.append(f"[{last}]loop=loop={round(pause[1] * fps)}:size=1:start={round(pause[0] * fps)},"
                 f"{STOP.get(s['banner']['stop'], STOP['blur']).format(on=on)}[vp]")
        last = "vp"

    # --- баннер ---
    b = s["banner"]
    wins = banners.windows(b, total, banner, pause)
    sounds = []
    if wins:
        bx, by, bw, bh = banners.box(b, banner)
        pw, ph = even(bw * W), even(bh * H)
        for i, (t0, t1) in enumerate(wins):
            length = t1 - t0
            if banner["kind"] == "image":
                inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{length:.3f}", "-i", str(banner_path)]
            else:
                if banner.get("vcodec") in ("vp9", "libvpx-vp9") and banner.get("alpha"):
                    inputs += ["-c:v", "libvpx-vp9"]  # встроенный декодер теряет прозрачность
                inputs += ["-stream_loop", "-1", "-t", f"{length:.3f}", "-i", str(banner_path)]
            chain = f"[{n}:v:0]fps={fps},scale={pw}:{ph},setsar=1,format=rgba"
            if b["chroma"]:  # despill не ставим: он портит жёлтый и другие цвета бренда
                chain += f",chromakey=0x{b['chroma_color'].lstrip('#')[:6]}:{banners.KEY[0]}:{banners.KEY[1]}"
            if clamp(b["opacity"], 0, 1) < 1:
                chain += f",format=rgba,colorchannelmixer=aa={clamp(b['opacity'], 0, 1)}"
            if b["fade"] and b["mode"] != "full" and length > 1:
                chain += f",fade=in:st=0:d=0.25:alpha=1,fade=out:st={length - 0.25:.3f}:d=0.25:alpha=1"
            # цвета бренда: переводим в ту же матрицу, что у ролика, иначе оттенок уплывёт
            f.append(f"{chain},format=rgba,scale=out_color_matrix=bt709:out_range=tv,format=yuva420p,setpts=PTS-STARTPTS+{t0:.3f}/TB[b{i}]")
            f.append(f"[{last}][b{i}]overlay={round(bx * W)}:{round(by * H)}:eof_action=pass:"
                     f"enable='between(t,{t0:.3f},{t1:.3f})'[o{i}]")
            last = f"o{i}"
            if banner.get("has_audio") and b["sound"]:
                sounds.append((n, t0, length))
            n += 1

    if s["bar"]["on"]:  # полоса прогресса: на стыке с вебкой, а где стыка нет — сверху
        seam = even(H * clamp(s["split"]["ratio"], .2, .7)) if layout in ("split", "fon") else 5
        seam = H - seam if s["split"]["pos"] == "bottom" and seam > 5 else seam
        f.append(f"color=c=0x{captions.rgb(s['bar']['color'])}:s={W}x10:r={fps}:d={total:.3f},format=yuv420p[pbar];"
                 f"[{last}][pbar]overlay=x='-W+W*t/{total:.3f}':y={seam - 5}:eof_action=pass[vbar]")
        last = "vbar"

    # --- текст ---
    hide = (lambda t: mask(t) if is_bad(t, extra) else t) if s["mat"]["mask"] else None
    events = overlays.for_clip(source.get("overlays"), clip["start"], clip["end"], speed, pause)
    if banner and b["mode"] == "full":  # чат истории стоит там же, где баннер на весь ролик
        events = [e for e in events if e["kind"] != "chat"]
    text = captions.ass(captions.for_clip(chunks, clip["start"], clip["end"], speed, pause, hide), s["captions"], s["hook"], total, pause, events)
    f.append(f"[{last}]ass=filename='{_filter_path(ass_path)}':fontsdir='{_filter_path(config.FONTS)}',format=yuv420p[v]")

    # --- звук ---
    if source.get("has_audio"):
        a = f"[0:a:0]asetpts=PTS-STARTPTS,atempo={speed},aresample=48000:async=1:first_pts=0,volume={clamp(s['volume'], 0, 2)}"
        f.append(f"{a},aformat=channel_layouts=stereo,apad[a0]")
    else:
        f.append("anullsrc=r=48000:cl=stereo[a0]")
    main = "a0"
    if pause:
        at, d = pause
        f.append(f"[a0]asplit[q1][q2];[q1]atrim=0:{at:.4f},asetpts=PTS-STARTPTS[t1];[q2]atrim=start={at:.4f},asetpts=PTS-STARTPTS[t3];"
                 f"anullsrc=r=48000:cl=stereo,atrim=0:{d:.4f}[t2];[t1][t2][t3]concat=n=3:v=0:a=1[ap]")
        main = "ap"
    quiet = [(t0, d) for _, t0, d in sounds if not (pause and abs(t0 - pause[0]) < 0.01)]
    if quiet and b["duck"]:
        when = "+".join(f"between(t,{t0:.3f},{t0 + d:.3f})" for t0, d in quiet)
        f.append(f"[{main}]volume=0.2:enable='{when}'[aq]")
        main = "aq"
    for k, (idx, t0, d) in enumerate(sounds):
        f.append(f"[{idx}:a:0]aresample=48000,atrim=0:{d:.3f},asetpts=PTS-STARTPTS,volume={clamp(b['volume'], 0, 2)},"
                 f"aformat=channel_layouts=stereo,adelay={int(t0 * 1000)}:all=1[s{k}]")
    tracks = [f"[s{k}]" for k in range(len(sounds))]
    if sfx and zoom:  # звук на приближении, не больше двух за ролик
        for k, t in enumerate(punches[:2]):
            inputs += ["-i", str(sfx)]
            at = captions.split_pause(t, t + 0.1, pause)[-1][0]
            f.append(f"[{n}:a:0]aresample=48000,atrim=0:4,volume={clamp(s['sfx']['volume'], 0, 1)},aformat=channel_layouts=stereo,"
                     f"adelay={int(at * 1000)}:all=1[x{k}]")
            tracks.append(f"[x{k}]")
            n += 1
    m = s["music"]
    if song:
        inputs += ["-stream_loop", "-1", "-ss", f"{max(0, float(m['start'])):.3f}", "-t", f"{total:.3f}", "-i", str(song)]
        low = [f"between(t,{t0:.3f},{t0 + d:.3f})" for _, t0, d in sounds]  # под звук баннера музыка отходит
        f.append(f"[{n}:a:0]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{total:.3f},asetpts=PTS-STARTPTS,volume={clamp(m['volume'], 0, 2)}"
                 + (f",volume=0.15:enable='{'+'.join(low)}'" if low else "") + f",afade=t=out:st={max(0, total - 1.2):.3f}:d=1.2,apad[mu]")
        n += 1
        if m["only"]:
            f.append(f"[{main}]volume=0[ms]")
            tracks.append("[mu]")
        elif m["duck"]:  # музыка сама приседает, когда говорят
            f.append(f"[{main}]asplit[ms][mk];[mu][mk]sidechaincompress=threshold=0.02:ratio=8:attack=30:release=600[md]")
            tracks.append("[md]")
        else:
            tracks.append("[mu]")
        main = main if not (m["only"] or m["duck"]) else "ms"
    mix = "".join(tracks)
    level = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000" if s["loud"] else "alimiter=limit=0.95"
    f.append(f"[{main}]{mix}amix=inputs={len(tracks) + 1}:duration=first:normalize=0,{level}[a]")
    dur = total

    args = [*inputs, "-filter_complex", ";".join(f), "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}",
            *encoder(), "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
            "-g", str(fps * 2), "-flags", "+cgop", "-r", str(fps),
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-movflags", "+faststart",
            "-map_metadata", "-1"]
    return args, text


def render(clip, source, src_path, banner, banner_path, chunks, out: Path, on_progress=None, cancelled=None,
           words=(), fon_path=None, extra=(), fon_square=False, punches=(), sfx=None, song=None) -> bool:
    """Собирает ролик. Возвращает True, если рядом сделана версия с запикиванием (*.clean.mp4)."""
    ass_path, part, clean = out.with_suffix(".ass"), out.with_suffix(".part.mp4"), out.with_suffix(".clean.mp4")
    args, text = build(clip, source, src_path, banner, banner_path, ass_path, chunks, words, fon_path, extra, fon_square, punches, sfx, song)
    ass_path.write_text(text, encoding="utf-8")
    total, pause = timeline(clip, banner, words, source)
    how = merge(DEFAULTS, clip["settings"])["mat"]["clean"]
    spans = beeps(clip, words, pause, extra) if how != "off" else []
    clean_part = out.with_suffix(".clean.part.mp4")
    try:
        media.run_ffmpeg([*args, str(part)], total, on_progress, cancelled)
        if spans:
            bleep(part, spans, total, clean_part)
        clean.unlink(missing_ok=True)
        if spans and how == "always":
            clean_part.replace(out)
        else:
            part.replace(out)
            if spans:
                clean_part.replace(clean)
        return bool(spans) and how != "always"
    finally:
        for p in (ass_path, part, clean_part):
            p.unlink(missing_ok=True)


def bleep(src: Path, spans: list[tuple[float, float]], total: float, out: Path) -> None:
    """Глушит отрезки и кладёт тон 1 кГц. Картинка копируется без пересжатия."""
    on = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in spans)
    media.run_ffmpeg(["-i", str(src), "-filter_complex",
                      f"[0:a]volume=0:enable='{on}'[a];sine=f=1000:r=48000:d={total:.3f},aformat=channel_layouts=stereo,volume=1.2,"
                      f"volume=0:enable='not({on})'[b];[a][b]amix=inputs=2:normalize=0:duration=first[o]",
                      "-map", "0:v", "-map", "[o]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)])
