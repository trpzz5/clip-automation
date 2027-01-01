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
    return [tag, "#gaming", "#gamingclips", "#gameplay"]


# Instagram allows at most 5 hashtags per post (since Dec 2025), and a few precise topic tags reach the right
# viewers better than catch-all ones, which only signal "spam" (they're dropped even if a campaign lists them).
MAX_HASHTAGS = 5
GENERIC_TAGS = {"#reels", "#viral", "#explorepage", "#explore", "#fyp", "#foryou", "#foryoupage", "#trending",
                "#reelsinstagram", "#instagood", "#reelitfeelit", "#viralreels", "#instareels"}
_SMALL = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "vs", "with"}
_JUNK_TITLE = re.compile(r"^\s*(offline|live|stream|streaming|untitled|highlight|vod|chill|just chatting|"
                         r"live stream|stream \d+|day \d+)?\s*$", re.I)
_SPAM = re.compile(r"\b(come now|live now|now live|join now|drops? (are )?on|giveaway|24/7|day \d+ of \d+)\b", re.I)


def tidy_title(title: str, limit: int = 70) -> str:
    """Stream titles are made for Twitch ("🎄 (GOLD SKIN DROPS) FORTNITE LIVE EVENT 🎄 COME NOW !discord"); turn
    them into one short readable line: no emoji walls, brackets, !commands, tags or shouting."""
    t = re.sub(r"[\(\[\{][^\)\]\}]*[\)\]\}]", " ", title or "")          # (GOLD SKIN DROPS), [EN]
    t = re.sub(r"[#@!][\w.]+", " ", t)                                     # #tags @handles !commands
    segs = [s.strip(" -:,.") for s in re.split(r"[^\w\s'&:,.?$%+-]+|\s[|/]\s|\s-\s", t) if s.strip(" -:,.")]
    segs = [s for s in (_SPAM.sub(" ", s).strip(" -:,.") for s in segs) if len(s) > 3]
    out = ""
    for s in segs:
        nxt = f"{out} · {s}" if out else s
        if len(nxt) > limit:
            break
        out = nxt
    if not out and segs:
        out = segs[0][:limit].rsplit(" ", 1)[0]
    out = re.sub(r"\s+", " ", out).strip()
    letters = [c for c in out if c.isalpha()]
    if letters and sum(c.isupper() for c in letters) / len(letters) > 0.7:   # ALL CAPS -> Title Case
        words = []
        for i, w in enumerate(out.split(" ")):
            lw = w.lower()
            words.append(lw if i and lw in _SMALL else (w if len(w) <= 3 and w.isalpha() else w.capitalize()))
        out = " ".join(words)
    return out


def _claude_caption(game, about, title, transcript, model) -> str:
    import anthropic

    prompt = (
        f"Write an Instagram Reel caption for a {game} gameplay clip.\n"
        f"Game info: {about}\nSource video title: {title}\n"
        f"What is said in the clip: {transcript[:3000] or '(no speech)'}\n\n"
        "Format: one punchy line about what happens in this moment, then at most one short sentence of context. "
        "Do NOT describe the game itself, do not add a question or any call to action. "
        "Under 200 characters. No hashtags, no @mentions, no swearing. Reply with only the caption."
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
        about = prof.get("description") or (wiki_summary(game) if os.environ.get("ANTHROPIC_API_KEY") else "")
        body = ""
        if os.environ.get("ANTHROPIC_API_KEY"):
            try:
                body = _claude_caption(game, about, title, transcript, model)
            except Exception as e:
                print(f"  [caption] Claude failed ({e}); using template")
        if not body:
            # No encyclopedia line about the game ("Fortnite is a 2017 online video game...") and no second generic
            # hook - both read as bot-written (reel review, Dec 2026). The caption hook above is the opener.
            body = prof.get("hook") or ""
            clean_title = tidy_title(title)
            if clean_title and not (campaign or {}).get("credit_streamer"):  # streamer credit replaces the VOD title
                body = f"{body}\n\n📺 {clean_title}".strip()
        tags += prof.get("hashtags") or default_hashtags(game)
    else:
        clean_title = tidy_title(title)
        tpl = (campaign or {}).get("caption_template") or "{title}"
        if _JUNK_TITLE.match(clean_title or ""):
            # "Offline !sub !socials" -> "Offline": a meaningless title is filler; use the template without it
            body = re.sub(r"[\s:\-–|]*\{title\}[\s:\-–|]*", " ", tpl).strip()
        else:
            body = tpl.format(title=clean_title)

    if (campaign or {}).get("eligible_ranges"):
        uploader = (info.get("uploader") or info.get("channel") or "").lower()
        if uploader not in {x.lower() for x in campaign["eligible_ranges"]}:
            raise ValueError("No matching campaign creator")
        campaign = dict(campaign, caption_mention=uploader)
    any_of = (campaign or {}).get("caption_mention") or (rules.caption_must_include_any[:1])
    if any_of and isinstance(any_of, str):
        any_of = [any_of]
    v = (campaign or {}).get("_viral") or {}
    parts = [v["caption"]] if v.get("caption") else []   # hook first: the only line shown before "...more"
    parts.append(body)
    if (campaign or {}).get("credit_streamer") and (info.get("uploader") or info.get("channel")):
        parts.append(f"🎙️ {info.get('uploader') or info.get('channel')}")
    if any_of and not (campaign or {}).get("eligible_ranges") and not any(x.lower() in body.lower() for x in rules.caption_must_include_any):
        parts.append("🎙️ " + " & ".join(any_of))
    parts += rules.caption_must_include
    if credit:
        parts.append(credit)
    if v.get("cta"):
        parts.append(v["cta"])
    # Required campaign tags always go in first; then the campaign's own topic tags, then game tags - no
    # duplicates, no catch-all tags, at most MAX_HASHTAGS hashtags in total.
    paid = bool((campaign or {}).get("campaign_url"))
    req = []
    for tag in rules.required_mentions + rules.required_hashtags:
        if tag.lower() not in {x.lower() for x in req} and not (paid and tag.lower() == "#ad"):
            req.append(tag)
    if paid:
        prefix = (campaign or {}).get("disclosure_prefix", "#Ad")
        if not re.fullmatch(r"#ad(?: @[a-z0-9_.]+)?", prefix, re.I):
            raise ValueError("Check paid campaign disclosure")
        parts.insert(0, prefix)
    seen = {r.lower() for r in req}
    if paid:
        seen.add("#ad")
    extra = []
    for t in list(v.get("hashtags") or []) + tags:
        if t.lower() not in seen and t.lower() not in GENERIC_TAGS:
            seen.add(t.lower())
            extra.append(t)
    n_hash = sum(1 for t in req if t.startswith("#")) + sum(len(re.findall(r"#\w+", p)) for p in parts)
    if paid and n_hash > MAX_HASHTAGS:
        raise ValueError("Required tags conflict with disclosure and hashtag limit")
    extra = extra[: max(0, MAX_HASHTAGS - n_hash)]
    tag_line = " ".join(req + extra)
    if tag_line:
        parts.append(tag_line)
    cap = "\n\n".join(p for p in parts if p)
    for w in rules.banned_words:
        cap = re.sub(r"\b" + re.escape(w) + r"\b", "*" * len(w), cap, flags=re.I)
    if paid and (len(cap) > 2200 or not cap.lower().startswith("#ad")):
        raise ValueError("Disclosure or required caption cannot be preserved")
    return cap[:2200]
