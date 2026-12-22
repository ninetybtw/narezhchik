"""Сборка вертикального ролика 1080×1920 одной командой ffmpeg."""
import copy
import subprocess
from functools import lru_cache
from pathlib import Path

from . import banners, captions, config, media

W, H = config.OUT_W, config.OUT_H

DEFAULTS = {
    "layout": "blur", "zoom": 1.0, "crop_x": 0.5,
    "split": {"face": [0.0, 0.0, 0.3, 0.3], "ratio": 0.36},
    "speed": 1.0, "volume": 1.0, "fps": 30,
    "banner": {"id": None, "mode": "full", "at": 3, "dur": 0, "x": 0.05, "y": 0.62, "w": 0.9, "opacity": 1.0,
               "fade": True, "chroma": False, "chroma_color": "#00ff00", "sound": True, "volume": 1.0, "duck": True},
    "captions": {"on": False, "style": "karaoke", "font": "montserrat", "size": 112, "color": "#ffffff",
                 "accent": "#ffe14d", "box_color": "#000000", "y": 0.52, "upper": True, "chunks": None},
    "hook": {"text": "", "style": "box", "font": "rubik", "size": 84, "color": "#111111", "box_color": "#ffffff",
             "y": 0.14, "dur": 0},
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


def build(clip: dict, source: dict, src_path: Path, banner: dict | None, banner_path: Path | None,
          ass_path: Path, chunks: list[dict]) -> tuple[list[str], str]:
    """Возвращает аргументы ffmpeg и текст ASS-файла (его надо записать до запуска)."""
    s = merge(DEFAULTS, clip["settings"])
    speed = clamp(s["speed"], 0.5, 2)
    fps = 60 if int(s["fps"]) == 60 else 30
    dur = (clip["end"] - clip["start"]) / speed
    inputs = ["-ss", f"{clip['start']:.3f}", "-t", f"{clip['end'] - clip['start']:.3f}", "-i", str(src_path)]
    f = [f"[0:v:0]setpts=(PTS-STARTPTS)/{speed},fps={fps},scale=trunc(iw*sar/2)*2:ih,setsar=1[src]"]

    # --- кадр ---
    cx = clamp(s["crop_x"], 0, 1)
    if s["layout"] == "crop":
        f.append(f"[src]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}:(iw-{W})*{cx}:(ih-{H})/2[v0]")
    elif s["layout"] == "split":
        x, y, w, h = s["split"]["face"]
        w, h = clamp(w, .05, 1), clamp(h, .05, 1)
        x, y = clamp(x, 0, 1 - w), clamp(y, 0, 1 - h)
        top = even(H * clamp(s["split"]["ratio"], .2, .6))
        f += ["[src]split[a][b]",
              f"[a]crop=iw*{w}:ih*{h}:iw*{x}:ih*{y},scale={W}:{top}:force_original_aspect_ratio=increase,crop={W}:{top}[face]",
              f"[b]scale={W}:{H - top}:force_original_aspect_ratio=increase,crop={W}:{H - top}:(iw-{W})*{cx}:(ih-{H - top})/2[game]",
              "[face][game]vstack[v0]"]
    else:
        ar = source["width"] / source["height"]
        fit_w, fit_h = (W, W / ar) if ar > W / H else (H * ar, H)
        z = clamp(s["zoom"], 1, 4)
        fw, fh = even(fit_w * z), even(fit_h * z)
        f += ["[src]split[a][b]",
              "[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=9,"
              f"scale={W}:{H}:flags=bilinear,eq=brightness=-0.12:saturation=1.1[bg]",
              f"[b]scale={fw}:{fh},crop='min(iw,{W})':'min(ih,{H})':(iw-ow)*{cx}:(ih-oh)/2[fg]",
              "[bg][fg]overlay=(W-w)/2:(H-h)/2[v0]"]

    # --- баннер ---
    last, n = "v0", 1
    b = s["banner"]
    wins = banners.windows(b, dur, banner)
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
            if b["chroma"]:
                c = captions._color(b["chroma_color"])[4:]
                chain += f",chromakey=0x{c[4:6]}{c[2:4]}{c[0:2]}:0.14:0.06,despill=type={'blue' if int(c[0:2], 16) > int(c[2:4], 16) else 'green'}"
            if clamp(b["opacity"], 0, 1) < 1:
                chain += f",colorchannelmixer=aa={clamp(b['opacity'], 0, 1)}"
            if b["fade"] and s["banner"]["mode"] != "full" and length > 1:
                chain += f",fade=in:st=0:d=0.25:alpha=1,fade=out:st={length - 0.25:.3f}:d=0.25:alpha=1"
            f.append(f"{chain},setpts=PTS-STARTPTS+{t0:.3f}/TB[b{i}]")
            f.append(f"[{last}][b{i}]overlay={round(bx * W)}:{round(by * H)}:eof_action=pass:"
                     f"enable='between(t,{t0:.3f},{t1:.3f})'[o{i}]")
            last = f"o{i}"
            if banner.get("has_audio") and b["sound"]:
                sounds.append((n, t0, length))
            n += 1

    # --- текст ---
    text = captions.ass(captions.for_clip(chunks, clip["start"], clip["end"], speed), s["captions"], s["hook"], dur)
    f.append(f"[{last}]ass=filename='{_filter_path(ass_path)}':fontsdir='{_filter_path(config.FONTS)}',format=yuv420p[v]")

    # --- звук ---
    if source.get("has_audio"):
        a = f"[0:a:0]asetpts=PTS-STARTPTS,atempo={speed},aresample=48000:async=1:first_pts=0,volume={clamp(s['volume'], 0, 2)}"
        if sounds and b["duck"]:
            when = "+".join(f"between(t,{t0:.3f},{t0 + d:.3f})" for _, t0, d in sounds)
            a += f",volume=0.2:enable='{when}'"
        f.append(f"{a},aformat=channel_layouts=stereo,apad[a0]")
    else:
        f.append("anullsrc=r=48000:cl=stereo[a0]")
    for k, (idx, t0, d) in enumerate(sounds):
        f.append(f"[{idx}:a:0]aresample=48000,atrim=0:{d:.3f},asetpts=PTS-STARTPTS,volume={clamp(b['volume'], 0, 2)},"
                 f"aformat=channel_layouts=stereo,adelay={int(t0 * 1000)}:all=1[s{k}]")
    mix = "".join(f"[s{k}]" for k in range(len(sounds)))
    f.append(f"[a0]{mix}amix=inputs={len(sounds) + 1}:duration=first:normalize=0,alimiter=limit=0.95[a]")

    args = [*inputs, "-filter_complex", ";".join(f), "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}",
            *encoder(), "-pix_fmt", "yuv420p", "-g", str(fps * 2), "-flags", "+cgop", "-r", str(fps),
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-movflags", "+faststart",
            "-map_metadata", "-1"]
    return args, text


def render(clip, source, src_path, banner, banner_path, chunks, out: Path, on_progress=None, cancelled=None) -> None:
    ass_path = out.with_suffix(".ass")
    part = out.with_suffix(".part.mp4")
    args, text = build(clip, source, src_path, banner, banner_path, ass_path, chunks)
    ass_path.write_text(text, encoding="utf-8")
    try:
        media.run_ffmpeg([*args, str(part)], out_duration(clip), on_progress, cancelled)
        part.replace(out)
    finally:
        ass_path.unlink(missing_ok=True)
        part.unlink(missing_ok=True)
