"""Render a 1080x1920 vertical clip with blurred background and burned-in captions."""
from __future__ import annotations

import os
import subprocess

from .ffmpeg import FFMPEG


def _srt_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02}:{int(m):02}:{int(s):02},{int((s % 1) * 1000):03}"


def write_srt(cues, start: float, end: float, path: str) -> str:
    """Write cues inside [start, end] shifted to clip time. Returns the clip's transcript text."""
    out, texts, n = [], [], 0
    for s, e, txt in cues:
        if e <= start or s >= end:
            continue
        n += 1
        out.append(f"{n}\n{_srt_time(s - start)} --> {_srt_time(min(e, end) - start)}\n{txt}\n")
        texts.append(txt)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return " ".join(texts)


def render(src: str, out_path: str, srt_name: str | None, overlay_png: str | None = None,
           hook_text: bool = False) -> None:
    """src is the downloaded segment; srt_name must live in the same folder as out_path.
    overlay_png: optional banner (e.g. a campaign's Twitch-handle overlay) placed just below the gameplay."""
    work = os.path.dirname(os.path.abspath(out_path))
    fg = "[0:v]scale=1080:-2:force_original_aspect_ratio=decrease[fg]"
    bg = "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bg]"
    parts = [fg, bg]
    comp = "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1"
    if overlay_png:
        parts.append("[1:v]scale=960:-1[ov]")
        # 16:9 gameplay fills y=656..1264 in a 1080x1920 frame; banner sits right under it.
        comp = "[bg][fg]overlay=(W-w)/2:(H-h)/2[base];[base][ov]overlay=(W-w)/2:1270,setsar=1"
    if hook_text:  # hook.txt / hook.ttf were written into the clip folder; big text in the top area
        comp += (",drawtext=textfile=hook.txt:fontfile=hook.ttf:fontsize=78:fontcolor=white:borderw=7:"
                 "bordercolor=black:line_spacing=14:x=(w-text_w)/2:y=330-text_h/2")
    if srt_name:
        style = ("FontName=Arial,FontSize=13,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                 "BorderStyle=1,Outline=2,Shadow=0,Alignment=2,MarginV=70")
        comp += f",subtitles={srt_name}:force_style='{style}'"
    comp += "[v]"
    inputs = ["-i", os.path.abspath(src)] + (["-i", os.path.abspath(overlay_png)] if overlay_png else [])
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *inputs,
           "-filter_complex", ";".join(parts + [comp]),
           "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-maxrate", "4500k", "-bufsize", "9000k",
           "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
           "-movflags", "+faststart", os.path.basename(out_path)]
    # Run inside the clip folder so the subtitles filter gets a plain relative path (Windows-safe).
    subprocess.run(cmd, cwd=work, check=True)
