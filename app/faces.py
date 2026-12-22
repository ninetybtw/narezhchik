"""Где на записи вебка: ищем лицо, которое почти не двигается (YuNet, OpenCV, MIT)."""
from pathlib import Path

import numpy as np

MODEL = Path(__file__).parent / "models" / "face_detection_yunet_2023mar.onnx"


def find(video: Path, duration: float, aspect: float = 1080 / 950, shots: int = 15) -> list[float] | None:
    """Рамка вебки в долях кадра с пропорциями aspect (ширина к высоте) или None, если лица нет."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    det = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320), 0.6)
    found, seen, W, H = [], 0, 0, 0
    try:
        for i in range(shots):
            cap.set(cv2.CAP_PROP_POS_MSEC, duration * 1000 * (i + 0.5) / shots)
            ok, img = cap.read()
            if not ok:
                continue
            seen += 1
            H, W = img.shape[:2]
            k = min(1.0, 1280 / W)
            if k < 1:
                img = cv2.resize(img, None, fx=k, fy=k)
            det.setInputSize((img.shape[1], img.shape[0]))
            for f in (lambda r: [] if r is None else r)(det.detect(img)[1]):
                found.append([v / k for v in f[:4]])
    finally:
        cap.release()
    if not found or not W:
        return None
    f = np.array(found)
    c = f[:, :2] + f[:, 2:] / 2
    # лицо стримера — то, рядом с которым набралось больше всего других: лица из игры мелькают
    near = [np.hypot(*(c - p).T) < 1.5 * s for p, s in zip(c, f[:, 3])]
    best = max(near, key=lambda m: m.sum())
    if best.sum() < max(2, seen * 0.3):
        return None
    x, y, w, h = np.median(f[best], axis=0)
    bh = min(H, h * 2.6)
    bw = min(W, bh * aspect)
    bh = min(bh, bw / aspect)
    left = min(max(0, x + w / 2 - bw / 2), W - bw)
    top = min(max(0, y + h * 0.55 - bh * 0.47), H - bh)
    return [round(float(v), 4) for v in (left / W, top / H, bw / W, bh / H)]
