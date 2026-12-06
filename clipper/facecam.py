"""Find a streamer's facecam in a clip so the reel can show it large on top (gameplay underneath).

How it tells the real facecam apart from other faces on screen:
- it looks at many frames and groups face detections that stay in roughly the same place (a facecam overlay
  doesn't wander around the screen like game characters do);
- a group whose position never changes AT ALL is a still picture (YouTube thumbnail, poster, emote), not a
  live person, so it is skipped - a real person always moves a little;
- among the remaining groups it takes the one seen most often, bigger faces winning ties.
"""
from __future__ import annotations

import os
import statistics
import subprocess
import tempfile

from .ffmpeg import FFMPEG

SCAN_W = 960          # frames are scanned at this width


def _frames(src: str, duration: float, n: int = 12) -> list[tuple[str, str]]:
    """n pairs of frames, the second of each pair 0.3 s after the first (to see what is moving)."""
    out = []
    tmp = tempfile.mkdtemp()
    for i in range(n):
        t = duration * (i + 1) / (n + 1)
        pair = []
        for j, dt in enumerate((0.0, 0.3)):
            p = os.path.join(tmp, f"f{i}_{j}.png")
            subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", f"{t + dt:.2f}", "-i", src, "-frames:v", "1",
                            "-vf", f"scale={SCAN_W}:-2", p], capture_output=True)
            pair.append(p)
        if all(os.path.exists(p) for p in pair):
            out.append(tuple(pair))
    return out


def find(src: str, duration: float, src_w: int, src_h: int) -> dict | None:
    """Return the facecam box in source pixels {x, y, w, h}, or None if there is no live facecam.
    Never raises: any problem just means the classic layout is used."""
    try:
        return _find(src, duration, src_w, src_h)
    except Exception as e:
        print(f"    [facecam] detection unavailable ({str(e)[:80]}); classic layout")
        return None


LIVE_MOTION = 1.5     # mean pixel change (0-255) in a face box over 0.3 s; below this it's a still picture


def _detect(pairs: list[tuple[str, str]]) -> tuple[list[list[tuple]], int, int]:
    import cv2
    cascade = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_alt2.xml"))
    per_frame, fw, fh = [], SCAN_W, 540
    for p, p2 in pairs:
        img, img2 = cv2.imread(p), cv2.imread(p2)
        if img is None or img2 is None or img.shape != img2.shape:
            continue
        gray, gray2 = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.cvtColor(img2, cv2.COLOR_BGR2GRAY)
        fh, fw = gray.shape
        faces = []
        for (x, y, w, h) in cascade.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=4, minSize=(28, 28)):
            if h > fh * 0.33:              # a full-screen camera (IRL stream), not a facecam overlay
                continue
            motion = float(cv2.absdiff(gray[y:y + h, x:x + w], gray2[y:y + h, x:x + w]).mean())
            if motion < LIVE_MOTION:       # thumbnail / poster / emote: nothing in it moves
                continue
            faces.append((x + w / 2, y + h / 2, float(w)))
        per_frame.append(faces)
    return per_frame, fw, fh


def _find(src: str, duration: float, src_w: int, src_h: int) -> dict | None:
    per_frame, fw, fh = _detect(_frames(src, duration))
    n_frames = len(per_frame)
    hits = [f for faces in per_frame for f in faces]
    if n_frames < 4 or len(hits) < 3:
        return None
    # Group detections that stay within ~1 face width of each other (a person moves around inside the cam).
    groups: list[list[tuple]] = []
    for h in sorted(hits, key=lambda a: -a[2]):
        for g in groups:
            gx = statistics.median(a[0] for a in g)
            gy = statistics.median(a[1] for a in g)
            gw = statistics.median(a[2] for a in g)
            if abs(h[0] - gx) < gw * 1.0 and abs(h[1] - gy) < gw * 1.0:
                g.append(h)
                break
        else:
            groups.append([h])
    # Must be in the same spot for at least half the clip: streams that switch scenes (full-screen cam, browser,
    # game) would otherwise show the wrong thing in the top panel part of the time.
    good = [g for g in groups if len(g) >= max(3, n_frames * 0.5)]
    if not good:
        return None
    best = max(good, key=lambda g: (len(g), statistics.median(a[2] for a in g)))
    fwid = statistics.median(a[2] for a in best)
    cx = statistics.median(a[0] for a in best)
    cy = statistics.median(a[1] for a in best)
    # ~2.8 face widths wide (head + shoulders, like the facecam itself), face slightly above centre,
    # shaped like the reel's top panel (1080x700).
    aspect = 1080 / 700
    w = min(fwid * 2.8, fw * 0.6)
    h = w / aspect
    x = max(0, min(fw - w, cx - w / 2))
    y = max(0, min(fh - h, cy - h * 0.45))
    sx, sy = src_w / fw, src_h / fh
    box = {"x": int(x * sx) // 2 * 2, "y": int(y * sy) // 2 * 2, "w": int(w * sx) // 2 * 2, "h": int(h * sy) // 2 * 2}
    if box["w"] < 200 or box["h"] < 130:
        return None                        # too small to blow up to 1080 px without looking like mush
    return box
