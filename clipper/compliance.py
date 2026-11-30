"""Final gate: a clip is only posted if every campaign rule passes."""
from __future__ import annotations

import re
import subprocess

from .ffmpeg import FFMPEG
from .rules import Rules


def media_info(path: str) -> dict:
    out = subprocess.run([FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stderr
    info = {"duration": 0.0, "width": 0, "height": 0, "audio": "Audio:" in out}
    d = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", out)
    if d:
        info["duration"] = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))
    v = re.search(r"Video:.*?(\d{3,5})x(\d{3,5})", out)
    if v:
        info["width"], info["height"] = int(v.group(1)), int(v.group(2))
    return info


def check(clip_path: str, caption: str, transcript: str, rules: Rules, has_captions: bool) -> list[str]:
    """Return a list of problems. Empty list = compliant."""
    problems = []
    info = media_info(clip_path)
    if not rules.allows_instagram():
        problems.append(f"campaign does not allow Instagram (allowed: {rules.platforms})")
    if not (rules.min_seconds - 0.5 <= info["duration"] <= rules.max_seconds + 0.5):
        problems.append(f"duration {info['duration']:.1f}s outside {rules.min_seconds}-{rules.max_seconds}s")
    if info["height"] <= info["width"]:
        problems.append(f"not vertical ({info['width']}x{info['height']})")
    if not info["audio"]:
        problems.append("no audio track")
    low = caption.lower()
    for tag in rules.required_hashtags:
        if tag.lower() not in low:
            problems.append(f"caption missing hashtag {tag}")
    for m in rules.required_mentions:
        if m.lower() not in low:
            problems.append(f"caption missing mention {m}")
    for phrase in rules.caption_must_include:
        if phrase.lower() not in low:
            problems.append(f"caption missing phrase '{phrase}'")
    if rules.caption_must_include_any and not any(x.lower() in low for x in rules.caption_must_include_any):
        problems.append(f"caption must mention one of {rules.caption_must_include_any}")
    for w in rules.banned_words:
        pat = r"\b" + re.escape(w.lower()) + r"\b"
        if re.search(pat, low):
            problems.append(f"caption contains banned word '{w}'")
        if has_captions and re.search(pat, transcript.lower()):
            problems.append(f"burned-in subtitles contain banned word '{w}'")
    if rules.captions_required and not has_captions:
        problems.append("campaign requires subtitles but none were available")
    if len(caption) > 2200:
        problems.append("caption over Instagram's 2200 character limit")
    if len(re.findall(r"#\w+", caption)) > 30:
        problems.append("more than 30 hashtags")
    return problems
