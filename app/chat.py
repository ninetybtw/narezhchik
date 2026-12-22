"""Чат стрима: чтение файла и поиск всплесков реакций (алгоритм из комплекта «Ферма»)."""
import json
import re

import numpy as np

WIN = 5  # окно счёта, секунд
AROUND = 300  # сравниваем с пятью минутами вокруг: у бойкого чата «взрыв» иначе всегда
MAX_LAG, DEFAULT_LAG = 30, 12  # чат пишет позже, чем случилось

REACTION = re.compile(
    r"(а?х[аех]{2,}|[ао]?ржу|лол|кек|бля|пизд|хуя|жесть|мда+|чего+|lol|lmf?ao|rofl|kekw?|omegalul|lul|pog|wtf|wow|omg|"
    r"\bha(?:ha)+|holy|insane|no way|clutch|bruh|sheesh|icant|let'?s? ?go+|^\s*[wl]+\s*$|\)\)\)+|\?\?\?+|!!!+)", re.I)
CLIP = re.compile(r"(^|\s)(!?clip|clip (?:it|that)|!?клип|клипните|в нарезку|нарезчик)", re.I)
BOTS = {"nightbot", "streamelements", "streamlabs", "moobot", "fossabot"}
LINE = re.compile(r"^\[?(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.\d+)?(?: UTC)?\]?\s+([^:\s]{1,40}):\s?(.*)$")


def parse(raw: bytes) -> list[dict]:
    """TwitchDownloader (JSON или текст) и живой чат YouTube из yt-dlp → [{t, user, text}]."""
    text = raw.decode("utf-8-sig", "replace")
    out = []
    try:
        doc = json.loads(text)
        items = doc.get("comments") if isinstance(doc, dict) else doc
        for c in items if isinstance(items, list) else []:
            who = c.get("commenter") or {}
            out.append((c["content_offset_seconds"], who.get("display_name") or who.get("name") or "",
                        (c.get("message") or {}).get("body") or ""))
    except (ValueError, KeyError, TypeError, AttributeError):
        out = []
    if not out:
        for line in text.splitlines():
            if line.startswith("{"):
                out += _youtube(line)
            elif m := LINE.match(line):
                out.append((int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3]), m[4], m[5]))
    msgs = [{"t": round(float(t), 2), "user": str(u)[:60], "text": str(x)[:300]} for t, u, x in out if x and float(t) >= 0]
    return sorted(msgs, key=lambda m: m["t"])


def _youtube(line: str) -> list[tuple]:
    try:
        a = json.loads(line)["replayChatItemAction"]
        out = []
        for x in a["actions"]:
            r = x.get("addChatItemAction", {}).get("item", {}).get("liveChatTextMessageRenderer")
            if r:
                body = "".join(p.get("text") or (p.get("emoji", {}).get("shortcuts") or [""])[0] for p in r["message"]["runs"])
                out.append((int(a["videoOffsetTimeMsec"]) / 1000, r.get("authorName", {}).get("simpleText", ""), body))
        return out
    except (ValueError, KeyError, TypeError):
        return []


def series(msgs: list[dict], dur: float, ignore=()) -> np.ndarray:
    """Вес разных людей в окне: просьба о клипе 5, реакция 3, обычное сообщение 1."""
    best: dict[tuple[int, str], int] = {}
    skip = BOTS | {u.lower().lstrip("@") for u in ignore}
    for m in msgs:
        u, t = m["user"].lower(), int(m["t"])
        if u in skip or not 0 <= t < dur:
            continue
        w = 5 if CLIP.search(m["text"]) else 3 if REACTION.search(m["text"]) else 1
        best[(t // WIN, u)] = max(best.get((t // WIN, u), 0), w)
    s = np.zeros(int(dur) // WIN + 1)
    for (b, _), w in best.items():
        s[b] += w
    return s


def robust_z(x: np.ndarray, around: int) -> np.ndarray:
    """Насколько точка выше обычного уровня рядом. Медиана не ломается от одного всплеска."""
    half, out = max(1, around // 2), np.zeros(len(x))
    for i in range(len(x)):
        seg = x[max(0, i - half): i + half + 1]
        med = np.median(seg)
        mad = np.median(np.abs(seg - med)) * 1.4826
        out[i] = (x[i] - med) / max(mad, 0.15 * abs(med), 1.0)
    return out


def lag(chat_z: np.ndarray, audio_z: np.ndarray) -> int:
    """На сколько окон чат отстаёт от звука: сдвиг с лучшим совпадением всплесков."""
    a, c = np.clip(audio_z, 0, 8), np.clip(chat_z, 0, 8)
    best, k = 0.15, DEFAULT_LAG // WIN
    if a.std() > 1e-6 and c.std() > 1e-6:
        for i in range(MAX_LAG // WIN + 1):
            n = min(len(a), len(c)) - i
            if n < 3 or a[:n].std() < 1e-9 or c[i:i + n].std() < 1e-9:
                continue
            r = float(np.corrcoef(a[:n], c[i:i + n])[0, 1])
            if r > best:
                best, k = r, i
    return k


def heat(msgs: list[dict], loud: np.ndarray, hop: float, dur: float, ignore=()) -> tuple[np.ndarray, int]:
    """Кривая 0..1 с шагом hop, уже сдвинутая к моменту в эфире, и задержка чата в секундах."""
    n = max(1, int(dur / hop))
    z = robust_z(series(msgs, dur, ignore), AROUND // WIN)
    per = int(WIN / hop)
    a = np.array([loud[i * per:(i + 1) * per].max() if i * per < len(loud) else -60 for i in range(len(z))])
    k = lag(z, robust_z(a, AROUND // WIN))
    z = np.clip(np.concatenate([z[k:], np.zeros(k)]), 0, 8) / 8
    return np.resize(np.repeat(z, per), n) if len(z) * per >= n else np.pad(np.repeat(z, per), (0, n - len(z) * per)), k * WIN
