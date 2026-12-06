"""Find new Content Rewards campaigns, tell the owner (GitHub issue), and join + set up approved ones."""
from __future__ import annotations

import datetime as dt
import glob
import json
import os
import re
import subprocess
import urllib.request

import yaml
from playwright.sync_api import sync_playwright

DISCOVER = "https://contentrewards.com/c/discover"
CAMPAIGN = "https://contentrewards.com/c/campaigns/{}"
FIT_CATEGORIES = {"gaming", "streamer", "minecraft", "roblox", "fortnite", "esports", "gta", "valorant",
                  "call of duty", "league of legends", "twitch"}
NOT_CLIPPING = ["ugc", "slideshow", "make original", "original short-form", "original videos", "create original", "sound campaign", "audio campaign", "use the sound", "song",
                "original content", "film yourself", "on camera", "green screen", "voiceover", "voice over",
                "unique content", "split-screen gameplay", "play it live", "live on screen", "your own gameplay",
                "record yourself", "screen record", "logo campaign", "your own video"]
MIN_BUDGET_LEFT = 300


def _gh(*args, check=True, input_text=None):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=check, input=input_text)


# ---------------- reading pages ----------------

def _page_text(page, url: str, wait_ms: int = 4500) -> str:
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(wait_ms)
    try:
        page.get_by_text("Show more", exact=True).first.click(timeout=1500)
        page.wait_for_timeout(500)
    except Exception:
        pass
    # Put the real campaign name (from the browser tab title) first so the parser can't confuse it with the agency.
    tab = (page.title() or "").split(" | ")[0].strip()
    return (f"__TITLE__:{tab}\n" if tab else "") + page.inner_text("body")


def _links(page) -> list[str]:
    hrefs = page.eval_on_selector_all("a", "els => els.map(a => a.href)")
    return sorted({h for h in hrefs if h and "contentrewards.com" not in h and h.startswith("http")})


def list_campaign_ids(page) -> list[str]:
    page.goto(DISCOVER, wait_until="domcontentloaded")
    page.wait_for_timeout(5000)
    for _ in range(6):
        page.mouse.wheel(0, 4000)
        page.wait_for_timeout(800)
    hrefs = page.eval_on_selector_all("a[href*='/c/campaigns/']", "els => els.map(a => a.href)")
    ids = []
    for h in hrefs:
        m = re.search(r"/c/campaigns/([0-9a-f-]{36})", h)
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    return ids


def parse_campaign(text: str, links: list[str], cid: str) -> dict:
    t = re.sub("[⁦⁧⁨⁩​]", "", text)
    t = re.sub(r"[ \t]*\n\s*\n+", "\n", t)  # pages put blank lines between fields
    links = sorted(set(links) | set(re.findall(r"https?://[^\s)\]>\"'|]+", t)))
    start = t.find("All campaigns")
    body = t[start + len("All campaigns"):] if start >= 0 else t
    body = body.split("More from")[0]
    lines = [l.strip() for l in body.splitlines() if l.strip() and l.strip() not in ("Join Campaign", "Submit clip")]
    tm = re.match(r"__TITLE__:(.+)", t)
    title = tm.group(1).strip() if tm else next((l for l in lines[1:6] if len(l) > 8), lines[0] if lines else "Campaign")
    title = re.sub(r":\s*Earn .* per 1K Views$", "", title)
    cat = ""
    m = re.search(r"Launched [^\n]+\n([^\n]+)\n", body)
    if m:
        cat = m.group(1).strip()
    accepting = "Accepting clips" in body and "Not accepting clips" not in body
    platforms = [p for p in ("TikTok", "Instagram", "YouTube", "X") if re.search(rf"\n{p}\nPer 1K views", body)]
    rates = re.findall(r"Instagram\nPer 1K views\n([^\n]+)\nMin payout\n([^\n]+)\nMax payout\n([^\n]+)", body)
    left = None
    m = re.search(r"\$([\d,]+(?:\.\d+)?) still up for grabs", body) or re.search(r"\$([\d,]+(?:\.\d+)?) remaining", body)
    if m:
        left = float(m.group(1).replace(",", ""))
    pool = None
    m = re.search(r"\$([\d.,]+)(K?) pool", body)
    if m:
        pool = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
    desc_end = body.find("Accepting clips") if "Accepting clips" in body else body.find("Not accepting")
    desc = body[body.find(title) + len(title): desc_end].strip() if desc_end > 0 else ""
    brief = ""
    if "Brief" in body:
        brief = body.split("Brief", 1)[1].split("Top clippers")[0].split("Views across")[0].strip()
    ends = None
    m = re.search(r"end(?:ing|s)?\s+(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([A-Z][a-z]+)", body)
    if m:
        try:
            year = dt.date.today().year
            d = dt.datetime.strptime(f"{m.group(1)} {m.group(2)[:3]} {year}", "%d %b %Y").date()
            if d < dt.date.today():
                d = d.replace(year=year + 1)
            ends = d.isoformat()
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})/(\d{1,2})\s*(?:cutoff|cut-off|end)", body, re.I)
    if not ends and m:
        try:
            ends = dt.date(dt.date.today().year, int(m.group(1)), int(m.group(2))).isoformat()
        except ValueError:
            pass
    twitch = sorted({l for l in links if "twitch.tv" in l})
    youtube = sorted({l for l in links if "youtube.com" in l or "youtu.be" in l})
    rules_links = sorted({l for l in links if any(k in l for k in ("docs.google.com", "reachclipping.com", "notion", "drive.google.com"))})
    return {"id": cid, "url": CAMPAIGN.format(cid), "title": title, "category": cat, "accepting": accepting,
            "platforms": platforms, "instagram_rate": rates[0] if rates else None, "budget_left": left,
            "pool": pool, "description": desc[:1500], "brief": brief[:2500], "ends": ends,
            "twitch": twitch, "youtube": youtube, "rules_links": rules_links}


def assess(c: dict) -> tuple[bool, list[str]]:
    """Is this a clipping campaign the system can do? Returns (fits, notes)."""
    notes, text = [], (c["title"] + " " + c["description"] + " " + c["brief"]).lower()
    fits = True
    if not c["accepting"]:
        fits, _ = False, notes.append("❌ not accepting clips right now")
    if "Instagram" not in c["platforms"] and not re.search(r"\b(ig|instagram|reels)\b", text):
        fits, _ = False, notes.append("❌ does not pay for Instagram")
    cat_ok = c["category"].lower() in FIT_CATEGORIES or "twitch.tv" in text or any(k in text for k in ("stream", "vod", "gameplay"))
    if not cat_ok:
        fits, _ = False, notes.append(f"❌ category '{c['category']}' is not gaming/streamer")
    bad = [k for k in NOT_CLIPPING if k in text]
    if bad:
        fits, _ = False, notes.append(f"❌ needs non-clip content ({', '.join(bad[:3])})")
    money = c["budget_left"] if c["budget_left"] is not None else c["pool"]
    if money is not None and money < MIN_BUDGET_LEFT:
        fits, _ = False, notes.append(f"❌ only ${money:,.0f} left")
    if c["twitch"]:
        notes.append("✅ Twitch sources found (works in the cloud)")
    elif c["youtube"]:
        notes.append("⚠️ only YouTube sources (YouTube blocks the cloud; clips would need your PC)")
    else:
        notes.append("⚠️ source links not visible before joining (often in a rules doc)")
    if "overlay" in text:
        notes.append("⚠️ needs an overlay image (I'll fetch it if the rules link it)")
    return fits, notes


def issue_body(c: dict, notes: list[str]) -> str:
    rate = c["instagram_rate"]
    pay = (f"{rate[0]} per 1K views (min payout {rate[1]}, max {rate[2]})" if rate else
           (f"${c['pool']:,.0f} prize pool split by views" if c["pool"] else "see page"))
    lines = [
        f"<!-- campaign-id:{c['id']} -->",
        f"## {c['title']}",
        f"**Link:** {c['url']}",
        "",
        "| | |", "|---|---|",
        f"| Category | {c['category'] or '?'} |",
        f"| Pays on Instagram | {pay} |",
        f"| Budget left | {('$' + format(c['budget_left'], ',.0f')) if c['budget_left'] is not None else '—'} |",
        f"| Platforms | {', '.join(c['platforms']) or '?'} |",
        f"| Ends | {c['ends'] or 'not stated (runs until budget is used)'} |",
        "",
        "### My check", *[f"- {n}" for n in notes], "",
        "### What the campaign says", c["description"] or "_(no description)_", "",
    ]
    if c["brief"]:
        lines += ["### Brief (public part)", c["brief"], ""]
    if c["twitch"] or c["youtube"] or c["rules_links"]:
        lines += ["### Links", *[f"- {l}" for l in c["twitch"] + c["youtube"] + c["rules_links"]], ""]
    lines += ["---",
              "**Reply `approve`** to join this campaign: I'll join it on Content Rewards, read the full rules, "
              "set it up and start clip → post → submit automatically.",
              "**Reply `skip`** to ignore it."]
    return "\n".join(lines)


# ---------------- daily scan ----------------

def known_campaign_urls(root: str) -> set[str]:
    out = set()
    for p in glob.glob(os.path.join(root, "campaigns", "*.yaml")):
        c = yaml.safe_load(open(p, encoding="utf-8")) or {}
        if c.get("campaign_url"):
            out.add(c["campaign_url"].rstrip("/").split("/")[-1])
    return out


def scan(root: str, state_dir: str, storage_state: str | None, max_new: int = 40) -> None:
    seen_path = os.path.join(state_dir, "seen_campaigns.json")
    seen = json.load(open(seen_path)) if os.path.exists(seen_path) else {}
    known = known_campaign_urls(root)
    _gh("label", "create", "campaign", "--color", "7E3AF2", "--description", "New campaign found", check=False)
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = b.new_context(storage_state=storage_state) if storage_state else b.new_context()
        page = ctx.new_page()
        ids = list_campaign_ids(page)
        if not seen:  # first run: remember what already exists, only announce campaigns that appear later
            for i in ids:
                seen[i] = {"baseline": True, "checked": dt.date.today().isoformat()}
            print(f"[finder] first run: recorded {len(ids)} existing campaigns; new ones will be announced from now on")
            ids = []
        new = [i for i in ids if i not in seen and i not in known][:max_new]
        print(f"[finder] {len(ids)} campaigns listed, {len(new)} new to check")
        for cid in new:
            try:
                text = _page_text(page, CAMPAIGN.format(cid))
                c = parse_campaign(text, _links(page), cid)
                fits, notes = assess(c)
                seen[cid] = {"title": c["title"], "fits": fits, "checked": dt.date.today().isoformat()}
                print(f"  {'FIT ' if fits else 'skip'} {c['title'][:60]} | {c['category']} | {'; '.join(notes)[:120]}")
                if fits:
                    r = _gh("issue", "create", "--title", f"New campaign: {c['title'][:80]}", "--label", "campaign",
                            "--body-file", "-", input_text=issue_body(c, notes))
                    seen[cid]["issue"] = r.stdout.strip()
                    print(f"    -> notified: {r.stdout.strip()}")
            except Exception as e:
                print(f"  error on {cid}: {e}")
        ctx.close()
        b.close()
    json.dump(seen, open(seen_path, "w"), indent=1)


# ---------------- approve: join + set up ----------------

def _doc_text(url: str) -> str:
    """Public text of a rules page / Google Doc (best effort)."""
    try:
        m = re.search(r"docs\.google\.com/document/d/([\w-]+)", url)
        if m:
            url = f"https://docs.google.com/document/d/{m.group(1)}/export?format=txt"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        raw = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
        if "<html" in raw[:500].lower():
            raw = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw, flags=re.S | re.I)
            raw = re.sub(r"<[^>]+>", "\n", raw)
        import html
        raw = html.unescape(re.sub(r"\n\s*\n+", "\n", raw))
        return raw.strip()[:6000]
    except Exception as e:
        return f"(could not read {url}: {e})"


def _twitch_archive(url: str) -> str | None:
    m = re.search(r"twitch\.tv/(videos/\d+)", url)
    if m:
        return f"https://www.twitch.tv/{m.group(1)}"
    m = re.search(r"twitch\.tv/([A-Za-z0-9_]+)", url)
    if m and m.group(1).lower() not in ("videos", "directory", "p", "downloads"):
        return f"https://www.twitch.tv/{m.group(1)}/videos?filter=archives&sort=time"
    return None


def approve(root: str, cid: str, storage_state: str) -> dict:
    """Join the campaign on Content Rewards, read its full rules, write campaigns/<slug>.yaml. Returns a summary."""
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = b.new_context(storage_state=storage_state)
        page = ctx.new_page()
        text = _page_text(page, CAMPAIGN.format(cid))
        if "/login" in page.url:
            raise RuntimeError("Content Rewards session expired")
        joined_before = bool(re.search(r"\nJoined\n", text))
        if not joined_before:
            page.get_by_role("button", name="Join Campaign").last.click()
            page.wait_for_timeout(5000)
            text = _page_text(page, CAMPAIGN.format(cid))
        joined = bool(re.search(r"\nJoined\n", text)) or "Submit clip" in text
        c = parse_campaign(text, _links(page), cid)
        ctx.storage_state(path=storage_state)
        ctx.close()
        b.close()
    if not joined:
        raise RuntimeError("could not join (the page may need a step only you can do)")

    rules_docs = {l: _doc_text(l) for l in c["rules_links"] if "drive.google.com" not in l}
    all_text = "\n".join([c["description"], c["brief"], *rules_docs.values()])
    # more source links may be inside the rules docs
    extra_links = re.findall(r"https?://[^\s)\]>\"']+", all_text)
    # channel names written as plain text, e.g. "twitch.tv/skiimasktimmy"
    extra_links += [f"https://www.twitch.tv/{h}" for h in re.findall(r"twitch\.tv/([A-Za-z0-9_]{3,25})\b", all_text)
                    if h.lower() not in ("videos", "directory", "downloads")]
    twitch = sorted({t for t in (_twitch_archive(l) for l in c["twitch"] + extra_links if "twitch.tv" in l) if t})
    youtube = sorted({l for l in c["youtube"] + extra_links if "youtube.com" in l or "youtu.be" in l})
    sources = twitch or youtube

    from .rules import parse_with_patterns
    r = parse_with_patterns(all_text, 30, 75)
    low = all_text.lower()
    needs_overlay = any(k in low for k in ("overlay", "watermark"))
    needs_specific = bool(re.search(r"(must|only) be sourced from|from when the stream starts|event stream", low))
    name = c["title"]
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or cid[:8]
    handle_names = sorted({re.sub(r".*twitch\.tv/([A-Za-z0-9_]+).*", r"\1", l) for l in c["twitch"] + extra_links
                           if re.search(r"twitch\.tv/[A-Za-z0-9_]+$|twitch\.tv/[A-Za-z0-9_]+/?$", l)})
    camp = {
        "name": name,
        "platform": "Content Rewards",
        "campaign_url": CAMPAIGN.format(cid),
        # Only Twitch sources can be clipped in the cloud (YouTube blocks GitHub's servers).
        # Stays off if the rules need an overlay/watermark image (it must be added first) — otherwise every clip
        # would be rejected.
        "active": bool(twitch) and "Instagram" in (c["platforms"] or ["Instagram"]) and not needs_overlay,
        "games": [],
        "rules_text": all_text[:5000],
        "sources": sources,
        "videos_per_source": 6,
        "clips_per_video": 8,
        "max_video_age_days": 30,
        "rules": {"min_seconds": max(30, r.min_seconds), "max_seconds": min(75, max(r.max_seconds, 35)),
                  "platforms": ["instagram"] + [p.lower() for p in c["platforms"] if p != "Instagram"],
                  "required_hashtags": r.required_hashtags, "required_mentions": r.required_mentions,
                  "captions_required": False,
                  "banned_words": ["fuck", "shit", "bitch", "cunt", "nigga", "nigger", "porn", "nsfw"],
                  "min_views_for_payout": r.min_views_for_payout or 1000},
        "caption_template": "🎮 " + (handle_names[0] if handle_names else name[:40]) + " on stream: {title}",
        "added_by": "finder",
    }
    if c["ends"]:
        camp["ends"] = c["ends"]
    if handle_names:
        camp["rules"]["caption_must_include_any"] = handle_names
    path = os.path.join(root, "campaigns", f"{slug}.yaml")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# Added automatically after you approved it on {dt.date.today()}. Review anytime.\n")
        yaml.safe_dump(camp, f, sort_keys=False, allow_unicode=True, width=120)
    return {"path": path, "camp": camp, "joined_before": joined_before, "rules_docs": list(rules_docs),
            "warnings": ([] if twitch else ["No Twitch sources found" + (" (only YouTube, which needs your PC)" if youtube else "")])
                        + (["Needs an overlay/logo watermark on every clip — kept OFF until it's added (ask Claude)"]
                           if needs_overlay else [])
                        + (["Rules limit footage to a specific stream/event — check the sources before turning it on"]
                           if needs_specific else [])}
