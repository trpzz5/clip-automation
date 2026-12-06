"""Find a streamer's facecam in a clip so the reel can show it large on top (gameplay underneath)."""
from __future__ import annotations

import os
import statistics
import subprocess
import tempfile

from .ffmpeg import FFMPEG


def _frames(src: str, duration: float, n: int = 7) -> list[str]:
    out = []
    tmp = tempfile.mkdtemp()
    for i in range(n):
        t = duration * (i + 1) / (n + 1)
        p = os.path.join(tmp, f"f{i}.png")
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", src, "-frames:v", "1",
                        "-vf", "scale=960:-2", p], capture_output=True)
        if os.path.exists(p):
            out.append(p)
    return out


def find(src: str, duration: float, src_w: int, src_h: int) -> dict | None:
    """Return the facecam box in source pixels {x, y, w, h}, or None if there is no steady small facecam.
    Never raises: any problem just means the classic layout is used."""
    try:
        return _find(src, duration, src_w, src_h)
    except Exception as e:
        print(f"    [facecam] detection unavailable ({str(e)[:80]}); classic layout")
        return None


def _find(src: str, duration: float, src_w: int, src_h: int) -> dict | None:
    import cv2
    # "alt2" finds small streamer facecams (headphones, side light) far more reliably than the default model.
    cascade = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_alt2.xml"))
    hits = []
    for p in _frames(src, duration):
        img = cv2.imread(p)
        if img is None:
            continue
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        fh, fw = gray.shape
        faces = cascade.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=4, minSize=(24, 24))
        for (x, y, w, h) in faces:
            if h > fh * 0.33:          # a full-screen camera (IRL stream), not a facecam overlay
                continue
            hits.append((x + w / 2, y + h / 2, w, h, fw, fh))
    if len(hits) < 3:
        return None
    # keep the face position that shows up most often (the facecam sits still; game characters move)
    best = max(hits, key=lambda a: sum(1 for b in hits if abs(a[0] - b[0]) < 40 and abs(a[1] - b[1]) < 40))
    group = [b for b in hits if abs(best[0] - b[0]) < 40 and abs(best[1] - b[1]) < 40]
    if len(group) < 3:
        return None
    cx = statistics.median(g[0] for g in group)
    cy = statistics.median(g[1] for g in group)
    fwid = statistics.median(g[2] for g in group)
    fw, fh = group[0][4], group[0][5]
    sx, sy = src_w / fw, src_h / fh
    # Facecam box ~3.2 face widths wide, shaped like the reel's top panel (1080x700), face slightly above centre.
    aspect = 1080 / 700
    w = min(fwid * 3.2, fw * 0.6)
    h = w / aspect
    x = max(0, min(fw - w, cx - w / 2))
    y = max(0, min(fh - h, cy - h * 0.45))
    box = {"x": int(x * sx) // 2 * 2, "y": int(y * sy) // 2 * 2, "w": int(w * sx) // 2 * 2, "h": int(h * sy) // 2 * 2}
    if box["w"] < 120 or box["h"] < 80:
        return None
    return box
