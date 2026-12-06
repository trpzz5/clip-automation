"""Word-by-word captions: transcribe the clip's speech and write a bold, centered ASS subtitle file."""
from __future__ import annotations

import os
import re

_model = None


def transcribe(src: str) -> list[tuple[float, float, str]]:
    """[(start, end, word)] for spoken words (English). Empty if speech-to-text isn't available."""
    global _model
    try:
        from faster_whisper import WhisperModel
    except Exception:
        return []
    if _model is None:
        _model = WhisperModel(os.environ.get("WHISPER_MODEL", "base.en"), device="cpu", compute_type="int8")
    segs, _ = _model.transcribe(src, language="en", word_timestamps=True, vad_filter=True, beam_size=1)
    words = []
    for s in segs:
        for w in (s.words or []):
            t = re.sub(r"[^\w'?!.,-]", "", w.word.strip())
            if t:
                words.append((float(w.start), float(w.end), t))
    return words


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def write_ass(words: list[tuple[float, float, str]], path: str, y: int, banned: list[str] = (),
              font: str = "Arial Black") -> str:
    """Chunks of up to 3 words (short pauses split chunks), big white text with a thick black outline at height y.
    Returns the plain transcript (used by the rule checker)."""
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= 3 or w[0] - cur[-1][1] > 0.35 or w[1] - cur[0][0] > 1.2):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    def mask(text: str) -> str:
        # Star out swear words in any form ("fucking" -> "F***ING"), keeping the first letter readable.
        for b in banned:
            text = re.sub(re.escape(b), lambda m: m.group(0)[0] + "*" * (len(m.group(0)) - 1), text, flags=re.I)
        return text

    lines = []
    for i, ch in enumerate(chunks):
        start = ch[0][0]
        end = max(ch[-1][1], start + 0.25)
        if i + 1 < len(chunks):
            end = min(end + 0.15, chunks[i + 1][0][0])
        text = mask(" ".join(x[2] for x in ch).upper())
        lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,{{\\pos(540,{y})}}{text}")
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,5,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(lines) + "\n")
    return mask(" ".join(w[2] for w in words))


def shift_for_cold_open(words, peak_at: float, length: float = 2.0):
    """Captions for a reel that starts with `length` s from `peak_at`, then plays the whole clip."""
    pre = [(s - peak_at, e - peak_at, t) for s, e, t in words if s >= peak_at and e <= peak_at + length]
    return pre + [(s + length, e + length, t) for s, e, t in words]
