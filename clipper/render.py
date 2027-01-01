"""Render a 1080x1920 vertical clip with burned-in captions (the old render() still uses a blurred background)."""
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


def layout(has_facecam: bool, full_frame: bool) -> dict:
    """Where things go on the 1080x1920 reel. Everything important stays out of Instagram's own UI:
    the top ~200 px (Reels header) and the bottom ~320 px (name, caption, audio) plus the right-hand buttons.
    - "cam":  streamer's face large on top (0-700), gameplay below (700-1920)
    - "zoom": no facecam found -> a tight 9:16 crop of the action fills the whole reel (no blurred filler)
    - "full": the whole frame letterboxed on black (656-1264) - used when a campaign requires something that might sit at
              the edge of the screen (e.g. "facecam must be visible") and we couldn't find it to put it on top."""
    if has_facecam:
        return {"mode": "cam", "hook_y": 700, "cap_y": 1290, "overlay_y": 1420}
    if full_frame:
        return {"mode": "full", "hook_y": 420, "cap_y": 1150, "overlay_y": 1272}
    return {"mode": "zoom", "hook_y": 290, "cap_y": 1320, "overlay_y": 1445}


def portrait_crop(cam):
    w = min(cam["w"], int(cam["h"] * 9 / 16)) // 2 * 2
    x = cam["x"] + (cam["w"] - w) // 2
    return f"crop={w}:{cam['h']}:{x}:{cam['y']}"


def paid_overlay(work):
    """Readable first-frame disclosure, independent of caption/transcription settings."""
    from pathlib import Path
    Path(work, "sponsorship.ass").write_text("""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Ad,DejaVu Sans,54,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,3,10,0,8,45,45,186,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 10,0:00:00.00,0:00:06.00,Ad,,0,0,0,,ADVERTISEMENT
""", encoding="utf8")
    return "subtitles=sponsorship.ass"


def brand_filter(style):
    corner = style["corner"]
    width, alpha = style["width"], style["opacity"]
    if corner not in {"top-left", "top-right"} or type(width) is not int or not 80 <= width <= 420:
        raise ValueError("Invalid watermark placement")
    if type(alpha) not in (float, int) or not 0 < alpha <= 1:
        raise ValueError("Invalid watermark opacity")
    x = "W-w-45" if corner == "top-right" else "45"
    return (f"scale={width}:122:force_original_aspect_ratio=decrease,format=rgba,"
            f"colorchannelmixer=aa={alpha}", f"{x}:38")


def render_reel(src: str, out_path: str, *, facecam: dict | None, cold_open_at: float | None,
                ass_name: str | None, overlay_png: str | None, lay: dict, paid=False, watermark=None) -> None:
    """The stand-out reel format:
    - cold open: 2 s of the peak moment first, then the whole clip (cold_open_at = peak time in the segment)
    - layout from layout(): facecam on top, zoomed gameplay, or full frame
    - hook + word-by-word captions come from one ASS file; campaign overlay where the layout puts it
    - audio normalised to -14 LUFS (Instagram's loudness), so quiet streams aren't skipped and loud ones don't clip."""
    work = os.path.dirname(os.path.abspath(out_path))
    loud = "loudnorm=I=-14:TP=-1.5:LRA=11"
    parts = []
    if cold_open_at is not None:
        p0, p1 = max(0.0, cold_open_at), max(0.0, cold_open_at) + 2.0
        parts += [f"[0:v]split=2[va][vb]",
                  f"[va]trim=start={p0:.2f}:end={p1:.2f},setpts=PTS-STARTPTS[v1]",
                  "[vb]setpts=PTS-STARTPTS[v2]",
                  "[v1][v2]concat=n=2:v=1:a=0,fps=30[vin]",
                  "[0:a]asplit=2[aa][ab]",
                  f"[aa]atrim=start={p0:.2f}:end={p1:.2f},asetpts=PTS-STARTPTS[a1]",
                  "[ab]asetpts=PTS-STARTPTS[a2]",
                  f"[a1][a2]concat=n=2:v=0:a=1,{loud}[aout]"]
    else:
        parts += ["[0:v]fps=30[vin]", f"[0:a]{loud}[aout]"]
    vin = "[vin]"
    mode = lay["mode"]
    if mode == "cam":
        f = facecam
        parts += [f"{vin}split=2[s1][s2]",
                  f"[s1]crop={f['w']}:{f['h']}:{f['x']}:{f['y']},scale=1080:700:force_original_aspect_ratio=increase,"
                  "crop=1080:700[top]",
                  "[s2]crop='min(iw,ih*1080/1220)':ih,scale=1080:1220[bot]",
                  "[top][bot]vstack=inputs=2,setsar=1[base]"]
    elif mode == "portrait":
        parts += [f"{vin}{portrait_crop(facecam)},scale=1080:1920,setsar=1[base]"]
    elif mode == "zoom":
        # No facecam: crop tight to the action and fill the whole reel with it (no blurred copy on top).
        parts += [f"{vin}crop='min(iw,ih*9/16)':ih,scale=1080:1920,setsar=1[base]"]
    else:
        # Whole frame (the campaign needs its facecam visible and we couldn't find it): plain black around it.
        parts += [f"{vin}scale=1080:-2:force_original_aspect_ratio=decrease,"
                  "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[base]"]
    cur = "[base]"
    if overlay_png:
        image, xy = brand_filter(watermark) if watermark else ("scale=960:-1", f"(W-w)/2:{lay['overlay_y']}")
        parts += [f"[1:v]{image}[ov]", f"{cur}[ov]overlay={xy}[wov]"]
        cur = "[wov]"
    finish = [f"subtitles={ass_name}"] if ass_name else []
    if paid:
        finish.append(paid_overlay(work))
    parts.append(cur + (",".join(finish) or "null") + "[v]")
    inputs = ["-i", os.path.abspath(src)] + (["-i", os.path.abspath(overlay_png)] if overlay_png else [])
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *inputs,
           "-filter_complex", ";".join(parts),
           "-map", "[v]", "-map", "[aout]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-maxrate", "6000k", "-bufsize", "12000k", "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-movflags", "+faststart", os.path.basename(out_path)]
    subprocess.run(cmd, cwd=work, check=True)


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
