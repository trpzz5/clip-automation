"""Turn a campaign's free-text requirements into machine-checkable rules."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, asdict

PLATFORM_WORDS = {
    "instagram": ["instagram", "reels", "ig "],
    "tiktok": ["tiktok", "tik tok"],
    "youtube": ["youtube shorts", "shorts", "yt shorts"],
    "x": ["twitter", " x "],
    "facebook": ["facebook"],
    "snapchat": ["snapchat"],
}


@dataclass
class Rules:
    min_seconds: int = 30
    max_seconds: int = 90
    required_hashtags: list[str] = field(default_factory=list)
    required_mentions: list[str] = field(default_factory=list)
    caption_must_include: list[str] = field(default_factory=list)
    caption_must_include_any: list[str] = field(default_factory=list)  # at least one of these
    banned_words: list[str] = field(default_factory=list)
    captions_required: bool = False
    platforms: list[str] = field(default_factory=list)  # empty = not stated
    games: list[str] = field(default_factory=list)       # games this campaign pays for (empty = any)
    min_views_for_payout: int = 0                        # views a post needs before it pays

    def allows_instagram(self) -> bool:
        return not self.platforms or "instagram" in self.platforms

    def to_dict(self) -> dict:
        return asdict(self)


def _seconds(num: str, unit: str) -> int:
    n = float(num)
    return int(n * 60) if unit.lower().startswith("m") else int(n)


def parse_with_patterns(text: str, default_min: int, default_max: int) -> Rules:
    t = " " + text.lower().replace("\n", " ") + " "
    r = Rules(min_seconds=default_min, max_seconds=default_max)

    # "30-60 seconds", "30 to 60 sec", "between 30s and 1 minute"
    rng = re.search(
        r"(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds|m|min|mins|minutes)?\s*(?:-|–|to|and)\s*"
        r"(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds|m|min|mins|minutes)\b", t)
    if rng:
        u2 = rng.group(4)
        u1 = rng.group(2) or u2
        r.min_seconds = _seconds(rng.group(1), u1)
        r.max_seconds = _seconds(rng.group(3), u2)
    else:
        mn = re.search(r"(?:at least|minimum|min\.?|longer than)\s*(\d+(?:\.\d+)?)\s*(s|sec\w*|m|min\w*)\b", t)
        mx = re.search(r"(?:at most|maximum|max\.?|under|no longer than|shorter than)\s*(\d+(?:\.\d+)?)\s*(s|sec\w*|m|min\w*)\b", t)
        if mn:
            r.min_seconds = _seconds(mn.group(1), mn.group(2))
        if mx:
            r.max_seconds = _seconds(mx.group(1), mx.group(2))

    # Real hashtags start with a letter: "#39" etc. are leftover web codes (&#39; = apostrophe), not hashtags.
    r.required_hashtags = sorted(set(re.findall(r"(?<![&\w])#[A-Za-z][A-Za-z0-9_]*", text)))
    r.required_mentions = sorted(set(m.rstrip(".") for m in re.findall(r"(?<![\w.])@[A-Za-z0-9_.]+", text)
                                     if len(m.rstrip(".")) > 1))
    # Only burned-in subtitles count here; "caption" on its own means the post text.
    r.captions_required = bool(re.search(
        r"\b(subtitles?|subs|closed captions|burned[- ]in captions|on-screen captions)\b.{0,25}\b(required|must|needed|mandatory)\b|"
        r"\b(must|need to|required to)\b.{0,30}\b(subtitles?|closed captions|on-screen captions)\b", t))
    r.platforms = [p for p, words in PLATFORM_WORDS.items() if any(w in t for w in words)]
    v = re.search(r"(?:minimum|at least|min\.?|qualify\w*|threshold|reach)\D{0,20}(\d[\d,.]*)\s*(k|m)?\s*views", t)
    if v:
        n = float(v.group(1).replace(",", ""))
        r.min_views_for_payout = int(n * {"k": 1e3, "m": 1e6}.get(v.group(2) or "", 1))
    if re.search(r"no (swearing|profanity|cursing)", t):
        r.banned_words = ["fuck", "shit", "bitch", "cunt", "nigga", "nigger"]
    return r


def parse_with_claude(text: str, base: Rules, model: str) -> Rules:
    import anthropic

    client = anthropic.Anthropic()
    prompt = (
        "Extract the posting requirements from this clipping-campaign brief. Reply with only a JSON object "
        "with keys: min_seconds (int), max_seconds (int), required_hashtags (list, with #), "
        "required_mentions (list, with @), caption_must_include (list of exact phrases the caption must contain), "
        "banned_words (list), captions_required (bool: burned-in subtitles required), "
        "platforms (list from: instagram, tiktok, youtube, x, facebook, snapchat; empty if not stated), "
        "games (list of video game names the campaign is about; empty if not a game campaign), "
        "min_views_for_payout (int: views a post must reach before it earns; 0 if not stated). "
        f"Use these if the brief does not say: min_seconds={base.min_seconds}, max_seconds={base.max_seconds}.\n\n"
        f"BRIEF:\n{text}"
    )
    msg = client.messages.create(model=model, max_tokens=1000, messages=[{"role": "user", "content": prompt}])
    raw = msg.content[0].text
    data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    allowed = Rules.__dataclass_fields__.keys()
    out = Rules(**{k: v for k, v in data.items() if k in allowed})
    if not out.games:
        out.games = base.games
    return out


def build_rules(campaign: dict, cfg: dict) -> Rules:
    text = campaign.get("rules_text", "") or ""
    rules = parse_with_patterns(text, cfg["default_min_seconds"], cfg["default_max_seconds"])
    if text and os.environ.get("ANTHROPIC_API_KEY"):
        try:
            rules = parse_with_claude(text, rules, cfg.get("claude_model", "claude-sonnet-5-5"))
        except Exception as e:  # fall back to pattern parse
            print(f"  [rules] Claude parse failed ({e}); using pattern parse")
    if campaign.get("games"):
        rules.games = list(campaign["games"])
    for k, v in (campaign.get("rules") or {}).items():
        if hasattr(rules, k) and v is not None:
            setattr(rules, k, v)
    # Keep inside the user's requested 30s-2min window.
    rules.min_seconds = max(rules.min_seconds, 15)
    rules.max_seconds = min(max(rules.max_seconds, rules.min_seconds + 5), 180)
    return rules
