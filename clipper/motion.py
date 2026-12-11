"""Is there live action in the part of the frame that becomes the reel's lower half?

Review of the account's reels (Dec 2026): the clips that got past Instagram's first test batch all had moving
gameplay / IRL action in the lower half. Clips whose lower half was Twitch chat, a browser or second monitor, a
menu or scoreboard, a loading/black screen, or a slow scene got almost no views. This measures that, so those
moments are skipped before a reel is made (the clip still comes from the same approved stream - nothing else
changes).

How: frames are sampled 4x a second at low resolution in grey. For each pair of neighbouring frames we count the
share of pixels that changed noticeably. Gameplay (camera turning, driving, fights) changes a large share of the
picture; chat, menus and browsers change only a few lines of text; black screens are dark. The facecam box is
left out, so a moving face over a static screen doesn't count as action.
"""
from __future__ import annotations

import subprocess

import numpy as np

from .ffmpeg import FFMPEG

FPS = 4
W = 160               # analysis width (px)
CHANGE = 12           # grey-level difference that counts as "changed"
MIN_MOTION = 0.06     # median share of changed pixels needed: menus/scoreboards/mini-golf measured 0.00-0.04, top-down action 0.08+
MAX_STILL = 0.40      # at most this share of the clip may be near-still (menus, loading, paused)
STILL = 0.03          # a frame pair with less change than this is "still"
DARK = 22             # mean grey level below this = black / loading screen
MAX_DARK = 0.25       # at most this share of frames may be dark


def _frames(src: str, crop: str | None, seconds: float | None) -> np.ndarray:
    vf = f"fps={FPS}," + (f"{crop}," if crop else "") + f"scale={W}:-2,format=gray"
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", src]
    if seconds:
        cmd += ["-t", f"{seconds:.2f}"]
    cmd += ["-vf", vf, "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    probe = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", src, "-frames:v", "1"]
    probe += ["-vf", (f"{crop}," if crop else "") + f"scale={W}:-2,format=gray", "-f", "rawvideo", "-"]
    one = len(subprocess.run(probe, capture_output=True, check=True).stdout)
    h = one // W
    n = len(raw) // one if one else 0
    return np.frombuffer(raw[: n * one], dtype=np.uint8).reshape(n, h, W)


def region(layout_mode: str, src_w: int, src_h: int, cam: dict | None) -> tuple[str, dict | None]:
    """ffmpeg crop for the part of the SOURCE frame that fills the reel's lower part in this layout, and the
    facecam box mapped into that crop (fractions), to be masked out."""
    if layout_mode == "cam":       # render_reel: crop='min(iw,ih*1080/1220)':ih, centred
        cw = min(src_w, int(src_h * 1080 / 1220))
    elif layout_mode == "zoom":    # tight 9:16 crop of the centre
        cw = min(src_w, int(src_h * 9 / 16))
    else:                          # whole frame
        cw = src_w
    x0 = (src_w - cw) // 2
    mask = None
    if cam:
        fx0, fx1 = (cam["x"] - x0) / cw, (cam["x"] + cam["w"] - x0) / cw
        fy0, fy1 = cam["y"] / src_h, (cam["y"] + cam["h"]) / src_h
        if fx1 > 0 and fx0 < 1:
            mask = {"x0": max(0.0, fx0), "x1": min(1.0, fx1), "y0": max(0.0, fy0), "y1": min(1.0, fy1)}
    return f"crop={cw}:{src_h}:{x0}:0", mask


def measure(src: str, crop: str | None = None, mask: dict | None = None, seconds: float | None = None) -> dict:
    f = _frames(src, crop, seconds).astype(np.int16)
    if len(f) < 3:
        return {"motion": 0.0, "still": 1.0, "dark": 1.0, "frames": len(f)}
    keep = np.ones(f.shape[1:], dtype=bool)
    if mask:
        h, w = keep.shape
        keep[int(mask["y0"] * h):int(np.ceil(mask["y1"] * h)), int(mask["x0"] * w):int(np.ceil(mask["x1"] * w))] = False
    if keep.mean() < 0.2:          # the cam covers nearly everything: judge the whole picture
        keep[:] = True
    diff = np.abs(f[1:] - f[:-1]) > CHANGE
    changed = np.array([d[keep].mean() for d in diff])
    bright = np.array([fr[keep].mean() for fr in f])
    return {"motion": round(float(np.median(changed)), 4),
            "still": round(float((changed < STILL).mean()), 3),
            "dark": round(float((bright < DARK).mean()), 3),
            "frames": int(len(f))}


def verdict(m: dict) -> str | None:
    """None if the lower half has live action, else a short reason."""
    if m["dark"] > MAX_DARK:
        return f"lower half is a black/loading screen ({m['dark']:.0%} of the clip)"
    if m["motion"] < MIN_MOTION:
        return f"lower half barely moves (chat/menu/static scene; motion {m['motion']:.2f} < {MIN_MOTION})"
    if m["still"] > MAX_STILL:
        return f"lower half is still for {m['still']:.0%} of the clip (menu/paused/static scene)"
    return None
