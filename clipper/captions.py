"""Write a reel caption that describes the game shown in the clip."""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request

import yaml

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_wiki_cache: dict[str, str] = {}


def game_profile(game: str) -> dict:
    """Your own notes for a game in games.yaml (description, hashtags) take priority."""
    path = os.path.join(_ROOT, "games.yaml")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        for name, prof in data.items():
            if name.lower() == game.lower():
                return prof or {}
    return {}


def wiki_summary(game: str) -> str:
    """First two sentences of the game's Wikipedia summary (public API, game name only)."""
    if game in _wiki_cache:
        return _wiki_cache[game]
    text = ""
    for title in (f"{game} (video game)", game):
        try:
            url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_"))
            req = urllib.request.Request(url, headers={"User-Agent": "clip-captioner/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.loads(r.read().decode())
            if d.get("type") == "standard" and d.get("extract"):
                sents = re.split(r"(?<=[.!?])\s+", d["extract"])
                text = sents[0]
                if len(sents) > 1 and len(text) + len(sents[1]) < 280:
                    text += " " + sents[1]
                if len(text) > 300:
                    text = text[:297].rsplit(" ", 1)[0] + "…"
                break
        except Exception:
            continue
    _wiki_cache[game] = text
    return text


def default_hashtags(game: str) -> list[str]:
    tag = "#" + re.sub(r"[^A-Za-z0-9]", "", game)
    return [tag, "#gaming", "#gamingclips", "#gameplay", "#reels"]


def _claude_caption(game, about, title, transcript, model) -> str:
    import anthropic

    prompt = (
        f"Write an Instagram Reel caption for a {game} gameplay clip.\n"
        f"Game info: {about}\nSource video title: {title}\n"
        f"What is said in the clip: {transcript[:3000] or '(no speech)'}\n\n"
        "Format: a punchy one-line hook about this moment, then 1-2 sentences describing the game "
        "(what kind of game it is and what makes it fun), then a short question to drive comments. "
        "Under 400 characters. No hashtags, no @mentions, no swearing. Reply with only the caption."
    )
    msg = anthropic.Anthropic().messages.create(model=model, max_tokens=400,
                                                messages=[{"role": "user", "content": prompt}])
    return msg.content[0].text.strip()


def build(game: str | None, info: dict, transcript: str, rules, campaign: dict | None,
          credit: str | None, model: str) -> str:
    title = re.sub(r"\s+", " ", info.get("title", "")).strip()
    tags: list[str] = []
    if game:
        prof = game_profile(game)
        about = prof.get("description") or wiki_summary(game)
        body = ""
        if os.environ.get("ANTHROPIC_API_KEY"):
            try:
                body = _claude_caption(game, about, title, transcript, model)
            except Exception as e:
                print(f"  [caption] Claude failed ({e}); using template")
        if not body:
            hook = prof.get("hook") or f"🎮 {game} moment you have to see"
            body = f"{hook}\n\n{about}".strip() if about else hook
            clean_title = re.sub(r"\s+", " ", re.sub(r"[#@][\w.]+|!", "", title)).strip(" |-")
            if not (campaign or {}).get("credit_streamer"):  # streamer credit replaces the (often cluttered) VOD title
                body += f"\n\n📺 From: {clean_title}"
        tags += prof.get("hashtags") or default_hashtags(game)
    else:
        clean_title = re.sub(r"\s+", " ", re.sub(r"[#@][\w.]+|!\w*", "", title)).strip(" |-") or "highlight"
        body = ((campaign or {}).get("caption_template") or "{title}").format(title=clean_title)

    any_of = (campaign or {}).get("caption_mention") or (rules.caption_must_include_any[:1])
    if any_of and isinstance(any_of, str):
        any_of = [any_of]
    v = (campaign or {}).get("_viral") or {}
    parts = [v["caption"]] if v.get("caption") else []   # hook first: the only line shown before "...more"
    parts.append(body)
    if (campaign or {}).get("credit_streamer") and (info.get("uploader") or info.get("channel")):
        parts.append(f"🎙️ {info.get('uploader') or info.get('channel')}")
    if any_of and not any(x.lower() in body.lower() for x in rules.caption_must_include_any):
        parts.append("🎙️ " + " & ".join(any_of))
    parts += rules.caption_must_include
    if credit:
        parts.append(credit)
    if v.get("cta"):
        parts.append(v["cta"])
    # Required campaign tags always go in; then game + reach hashtags, no duplicates, ~15 total (IG allows 30,
    # but a focused set performs better).
    req = rules.required_mentions + rules.required_hashtags
    seen = {r.lower() for r in req}
    extra = []
    for t in tags + list(v.get("hashtags") or []):
        if t.lower() not in seen:
            seen.add(t.lower())
            extra.append(t)
    n_hash = sum(1 for t in req if t.startswith("#"))
    extra = extra[: max(0, min(30, max(15, n_hash + 4)) - n_hash)]
    tag_line = " ".join(req + extra)
    if tag_line:
        parts.append(tag_line)
    cap = "\n\n".join(p for p in parts if p)
    for w in rules.banned_words:
        cap = re.sub(r"\b" + re.escape(w) + r"\b", "*" * len(w), cap, flags=re.I)
    return cap[:2200]
