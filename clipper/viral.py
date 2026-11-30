"""Hooks, on-screen text and calls-to-action that help a Reel get watched and shared.

Rules kept on purpose: hooks never promise something the clip doesn't show (campaigns reject misleading
content), on-screen text is plain English without emoji (fonts can't draw them), and campaign-required
caption parts always stay in.
"""
from __future__ import annotations

import glob
import hashlib
import os
import shutil

# Generic hooks that fit any gameplay/streamer moment. Campaigns can add their own under `hooks:`.
DEFAULT_SCREEN_HOOKS = [
    "HIS REACTION THOUGH",
    "THIS GOT INTENSE",
    "HE DID NOT EXPECT THIS",
    "CHAT WENT CRAZY",
    "WATCH HOW THIS PLAYS OUT",
    "THIS IS WHY WE WATCH",
    "NO WAY THIS HAPPENED",
    "PEAK STREAM MOMENT",
]
DEFAULT_CAPTION_HOOKS = [
    "This moment had chat losing it 😳",
    "Watch his reaction 😂",
    "This is why people tune in live 🔥",
    "Nobody was ready for this 😭",
    "Craziest part of the stream 👀",
    "This one got intense 😮‍💨",
]
DEFAULT_CTAS = [
    "Follow for daily gaming clips 🎮",
    "Would you have done better? Comment below 👇",
    "Tag a friend who needs to see this 👀",
    "Save this and send it to your duo 🔁",
    "Rate this play 1-10 in the comments 👇",
]
VIRAL_HASHTAGS = ["#gamingclips", "#reels", "#viral", "#explorepage", "#twitchclips", "#gamer"]


def _pick(options: list[str], key: str, salt: str) -> str:
    if not options:
        return ""
    h = int(hashlib.sha1(f"{key}|{salt}".encode()).hexdigest(), 16)
    return options[h % len(options)]


def choose(campaign: dict | None, clip_key: str) -> dict:
    """Pick a hook set for one clip (same clip -> same choice, different clips -> variety)."""
    c = campaign or {}
    screen = c.get("screen_hooks") or DEFAULT_SCREEN_HOOKS
    capt = c.get("caption_hooks") or DEFAULT_CAPTION_HOOKS
    ctas = c.get("ctas") or DEFAULT_CTAS
    return {
        "screen": _pick(screen, clip_key, "screen"),
        "caption": _pick(capt, clip_key, "caption"),
        "cta": _pick(ctas, clip_key, "cta"),
        "hashtags": c.get("viral_hashtags") or VIRAL_HASHTAGS,
    }


def wrap(text: str, width: int = 18) -> str:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return "\n".join(lines)


def font_path() -> str | None:
    """A bold font for on-screen text (Windows or Linux runner)."""
    cands = [r"C:\Windows\Fonts\impact.ttf", r"C:\Windows\Fonts\arialbd.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
             "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]
    cands += glob.glob("/usr/share/fonts/**/*Bold*.ttf", recursive=True)
    return next((p for p in cands if os.path.exists(p)), None)


def prepare_text_files(folder: str, text: str) -> bool:
    """Write hook.txt + hook.ttf into the clip folder (ffmpeg reads them by relative name). False if no font."""
    font = font_path()
    if not font or not text:
        return False
    with open(os.path.join(folder, "hook.txt"), "w", encoding="utf-8") as f:
        f.write(wrap(text.upper()))
    shutil.copy2(font, os.path.join(folder, "hook.ttf"))
    return True
