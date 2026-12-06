"""Find and download authorized source videos with yt-dlp."""
from __future__ import annotations

import os
import re
import time
import urllib.request

import yt_dlp
from yt_dlp.utils import download_range_func

from .ffmpeg import FFMPEG

BASE_OPTS = {"quiet": True, "no_warnings": True, "noprogress": True, "ffmpeg_location": FFMPEG}


def _cookie_file() -> str | None:
    """Optional YouTube login for yt-dlp (repo secret YT_COOKIES = a Netscape cookies.txt). YouTube refuses
    GitHub's servers without one ("Sign in to confirm you're not a bot")."""
    text = os.environ.get("YT_COOKIES", "").strip()
    if not text:
        return None
    import tempfile
    path = os.path.join(tempfile.gettempdir(), "yt_cookies.txt")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return path


if _cookie_file():
    BASE_OPTS["cookiefile"] = _cookie_file()


def list_videos(source_url: str, limit: int) -> list[str]:
    """Return video URLs for a channel/playlist/video link (newest first for channels)."""
    opts = dict(BASE_OPTS, extract_flat="in_playlist", playlistend=limit)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(source_url, download=False)
    if info.get("_type") == "playlist":
        urls = []
        for e in info.get("entries") or []:
            if e.get("_type") == "playlist":  # channel root with tabs
                continue
            u = e.get("url") or e.get("webpage_url")
            if u and not u.startswith("http"):
                u = f"https://www.youtube.com/watch?v={e['id']}"
            if u:
                urls.append(u)
        return urls[:limit]
    return [info.get("webpage_url") or source_url]


def video_info(url: str) -> dict:
    with yt_dlp.YoutubeDL(dict(BASE_OPTS)) as ydl:
        return ydl.extract_info(url, download=False)


def is_too_old(info: dict, max_age_days: int) -> bool:
    if not max_age_days or not info.get("upload_date"):
        return False
    ts = time.mktime(time.strptime(info["upload_date"], "%Y%m%d"))
    return (time.time() - ts) > max_age_days * 86400


def fetch_subtitles(info: dict) -> list[tuple[float, float, str]]:
    """Return [(start, end, text)] cues from manual or auto English subtitles (VTT)."""
    for key in ("subtitles", "automatic_captions"):
        tracks = info.get(key) or {}
        lang = next((l for l in tracks if l == "en" or l.startswith("en-")), None) or (
            next((l for l in tracks if l.startswith("en")), None))
        if not lang:
            continue
        vtt = next((f for f in tracks[lang] if f.get("ext") == "vtt"), None)
        if not vtt:
            continue
        try:
            with urllib.request.urlopen(vtt["url"], timeout=30) as r:
                return parse_vtt(r.read().decode("utf-8", "replace"))
        except Exception as e:
            print(f"  [subs] download failed: {e}")
    return []


def _ts(s: str) -> float:
    parts = s.replace(",", ".").split(":")
    parts = [float(p) for p in parts]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def parse_vtt(text: str) -> list[tuple[float, float, str]]:
    cues, seen = [], set()
    blocks = re.split(r"\n\s*\n", text)
    for b in blocks:
        m = re.search(r"(\d[\d:.,]+)\s+-->\s+(\d[\d:.,]+)", b)
        if not m:
            continue
        lines = b[m.end():].strip().splitlines()
        # YouTube auto-captions repeat the previous line; keep only new lines.
        clean = []
        for ln in lines:
            ln = re.sub(r"<[^>]+>", "", ln).strip()
            if ln and ln not in seen:
                clean.append(ln)
                seen.add(ln)
        if clean:
            cues.append((_ts(m.group(1)), _ts(m.group(2)), " ".join(clean)))
    return cues


def download_segment(url: str, start: float, end: float, out_dir: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    opts = dict(
        BASE_OPTS,
        format="bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/bv*[height<=1080]+ba/b",
        merge_output_format="mp4",
        outtmpl=os.path.join(out_dir, "source.%(ext)s"),
        download_ranges=download_range_func(None, [(start, end)]),
        force_keyframes_at_cuts=True,
        overwrites=True,
    )
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    for f in os.listdir(out_dir):
        if f.startswith("source."):
            return os.path.join(out_dir, f)
    raise RuntimeError("segment download produced no file")


# ---------- game mode ----------

CC_FILTER = "EgIwAQ%3D%3D"  # YouTube search filter: Creative Commons only


def search_videos(query: str, limit: int, creative_commons_only: bool) -> list[str]:
    """Search YouTube. With creative_commons_only, uses YouTube's own CC licence filter."""
    from urllib.parse import quote_plus
    if creative_commons_only:
        url = f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp={CC_FILTER}"
    else:
        url = f"ytsearch{limit}:{query}"
    opts = dict(BASE_OPTS, extract_flat="in_playlist", playlistend=limit)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    urls = []
    for e in info.get("entries") or []:
        if e.get("id") and e.get("ie_key", "Youtube") == "Youtube":
            urls.append(f"https://www.youtube.com/watch?v={e['id']}")
    return urls[:limit]


def is_creative_commons(info: dict) -> bool:
    return "creative commons" in (info.get("license") or "").lower()


def _channel_keys(info: dict) -> set[str]:
    keys = set()
    for k in ("channel_id", "uploader_id", "channel_url", "uploader_url"):
        v = info.get(k)
        if v:
            keys.add(v.lower().rstrip("/").split("/")[-1])
    return keys


def channel_matches(info: dict, source_url: str) -> bool:
    """True if the video was uploaded by the channel in a campaign source link."""
    s = source_url.lower().rstrip("/")
    for suffix in ("/videos", "/shorts", "/streams", "/featured"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    if "watch?v=" in s or "youtu.be/" in s:
        return info.get("id", "").lower() in s
    return s.split("/")[-1] in _channel_keys(info)
