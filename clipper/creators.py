"""Rule 3 of the reel review: give priority to moments where a well-known creator appears or is being reacted to.

It works from words, not faces: a creator counts when their name is in the stream's title / chapter or is spoken
in the clip (Whisper transcript). Clips that mention one are posted before other ready clips of the same campaign,
and streams whose title names one are clipped first.

Each campaign can switch this off with `prefer_famous: false` in its yaml. Note: CORE, SkiiMaskTimmy and Nogla
only pay for clips of their own named creators ("no other streamers"), so a clip featuring someone else can be
rejected there - the owner chose to keep this rule on for every campaign (2026-12-11).
"""
from __future__ import annotations

import re

# Names as people write/say them. Ambiguous everyday words (e.g. "Speed", "Ninja", "Kai") are only matched in
# their full or unmistakable forms.
FAMOUS = {
    "IShowSpeed": [r"i ?show ?speed", r"\bspeed ?(?:is|was)? ?(?:here|on stream|in the)"],
    "Kai Cenat": [r"kai ?cenat"],
    "MrBeast": [r"mr\.? ?beast"],
    "xQc": [r"\bxqc\b"],
    "Ninja": [r"\bninja ?(?:blevins|tyler)\b", r"\btyler blevins\b"],
    "Pokimane": [r"\bpokimane\b"],
    "Adin Ross": [r"adin ?ross"],
    "Jynxzi": [r"\bjynxzi\b"],
    "CaseOh": [r"\bcase ?oh\b"],
    "Duke Dennis": [r"duke ?dennis"],
    "Fanum": [r"\bfanum\b"],
    "Sketch": [r"\bsketch\b(?= (?:is|was|said|just))", r"\bthesketchreal\b"],
    "Clix": [r"\bclix\b"],
    "Bugha": [r"\bbugha\b"],
    "Tfue": [r"\btfue\b"],
    "Jasontheween": [r"jason ?the ?ween"],
    "Valkyrae": [r"\bvalkyrae\b"],
    "Ludwig": [r"\bludwig\b"],
    "Shroud": [r"\bshroud\b"],
    "TimTheTatman": [r"tim ?the ?tat ?man"],
    "DrDisrespect": [r"dr\.? ?disrespect"],
    "Asmongold": [r"\basmongold\b"],
    "HasanAbi": [r"\bhasan ?abi\b", r"\bhasan piker\b"],
    "Sidemen": [r"\bsidemen\b", r"\bksi\b"],
    "Agent 00": [r"\bagent ?00\b"],
    "Lacy": [r"\blacy\b(?= (?:is|was|said|just))"],
    "Marlon": [r"\blil ?marlon\b"],
}
_PATTERNS = {name: [re.compile(p, re.I) for p in pats] for name, pats in FAMOUS.items()}


def found(*texts: str) -> list[str]:
    """Well-known creators named in any of the texts."""
    blob = " ".join(t for t in texts if t)
    return [name for name, pats in _PATTERNS.items() if any(p.search(blob) for p in pats)]


def enabled(campaign: dict | None) -> bool:
    return bool((campaign or {}).get("prefer_famous", True))
