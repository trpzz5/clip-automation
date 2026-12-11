"""Find a stream's best moments from its audio: loud spikes (shouting, laughing, fights, hype) relative to
that stream's normal level. Analysis is cached per video so each stream is downloaded/scanned only once."""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import tempfile

import yt_dlp
from yt_dlp.utils import download_range_func

from .ffmpeg import FFMPEG

HOOK_AT = 1           # the clip starts 1 s before its biggest spike: the payoff is on screen in the first 1-2 s
                      # (reel review Dec 2026: lead-up loses viewers before the moment happens)
MIN_GAP = 45          # seconds between picked moments (no overlapping/duplicate clips)


def _download_audio(url: str, start: float, end: float, out_dir: str) -> str:
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "ffmpeg_location": FFMPEG,
            "format": "audio_only/bestaudio/worst", "outtmpl": os.path.join(out_dir, "audio.%(ext)s"),
            "download_ranges": download_range_func(None, [(start, end)]), "overwrites": True}
    from .sources import BASE_OPTS
    if BASE_OPTS.get("cookiefile"):
        opts["cookiefile"] = BASE_OPTS["cookiefile"]
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([url])
    return next(os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.startswith("audio."))


def _loudness_per_second(path: str) -> list[float]:
    """Momentary loudness (LUFS) for every second of the file, via ffmpeg's ebur128 meter."""
    p = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-i", path, "-vn", "-ac", "1", "-ar", "16000",
                        "-af", "ebur128=peak=none", "-f", "null", "-"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    per_sec: dict[int, float] = {}
    for m in re.finditer(r"t:\s*([\d.]+)\s+.*?M:\s*(-?[\d.]+|-inf)", p.stderr):
        t, v = float(m.group(1)), m.group(2)
        val = -70.0 if v == "-inf" else max(-70.0, float(v))
        s = int(t)
        per_sec[s] = max(per_sec.get(s, -70.0), val)
    if not per_sec:
        return []
    return [per_sec.get(i, -70.0) for i in range(max(per_sec) + 1)]


def analyze(url: str, video_id: str, windows: list[tuple[float, float]], cache_dir: str) -> dict:
    """{"offset": first second, "loud": [lufs per second]} for the allowed part of the video (cached)."""
    os.makedirs(cache_dir, exist_ok=True)
    cache = os.path.join(cache_dir, f"{video_id}.json")
    lo, hi = min(a for a, _ in windows), max(b for _, b in windows)
    if os.path.exists(cache):
        d = json.load(open(cache))
        if d.get("offset", 0) <= lo + 1 and d["offset"] + len(d["loud"]) >= hi - 60:
            return d
    with tempfile.TemporaryDirectory() as tmp:
        print(f"  [highlights] scanning audio {int(lo)}-{int(hi)}s of {video_id}…", flush=True)
        audio = _download_audio(url, lo, hi, tmp)
        loud = _loudness_per_second(audio)
    d = {"offset": int(lo), "loud": [round(x, 1) for x in loud]}
    json.dump(d, open(cache, "w"))
    return d


def best_moments(analysis: dict, windows: list[tuple[float, float]], length: float, count: int,
                 taken: list[float]) -> list[tuple[float, float]]:
    """Top `count` non-overlapping clips of `length` s, ranked by loud spikes above the stream's normal level."""
    loud, off = analysis["loud"], analysis["offset"]
    if len(loud) < length:
        return []
    spread = statistics.pstdev(loud) or 1.0
    # Spikes are measured against the surrounding ~5 minutes, so steady music / constant game noise doesn't count
    # but a sudden shout, laugh or explosion of action does.
    n = len(loud)
    base = []
    for i in range(n):
        sample = loud[max(0, i - 150):min(n, i + 150):5]
        base.append(statistics.median(sample))
    exc = [max(0.0, (loud[i] - base[i]) / spread - 0.5) for i in range(n)]
    # Ignore stream intros ("starting soon" music) and outros when the whole stream is used.
    full_start = any(a <= off + 1 for a, _ in windows)
    full_end = any(b >= off + n - 1 for _, b in windows)
    if full_start:
        exc[:600] = [0.0] * min(600, n)
    if full_end:
        exc[max(0, n - 300):] = [0.0] * min(300, n)
    L = int(length)
    pre = [0.0]
    for e in exc:
        pre.append(pre[-1] + e)
    # Every second is tried as the clip's peak; the clip starts HOOK_AT s before it and runs L s. Score: the peak
    # itself counts most (it is what the viewer sees first), plus how much else happens in the clip.
    lead = int(HOOK_AT)                 # whole seconds: the loudest second starts 1 s into the clip
    cands = []
    for p in range(lead, n - L + lead):
        if exc[p] <= 0:
            continue
        i = p - lead
        s = off + i
        if not any(a <= s and s + L <= b for a, b in windows):
            continue
        window = exc[i:i + L]
        if max(window) > exc[p]:            # a bigger moment later (or before) in the clip = it doesn't open on it
            continue
        top = sorted(window, reverse=True)[:8]
        score = exc[p] * 4 + sum(top) + (pre[i + L] - pre[i]) * 0.3
        cands.append((score, s))
    cands.sort(reverse=True)
    picks: list[tuple[float, float]] = []
    used = list(taken)
    for score, start in cands:
        if len(picks) >= count:
            break
        if any(abs(start - u) < MIN_GAP for u in used):
            continue
        picks.append((float(start), float(start + L)))
        used.append(start)
    return picks
