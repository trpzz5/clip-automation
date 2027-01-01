"""Find new Content Rewards campaigns, tell the owner (GitHub issue), and join + set up approved ones."""
from __future__ import annotations

import datetime as dt
import glob
import json
import os
import re
import subprocess
import urllib.request
from urllib.parse import urlsplit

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
    hrefs = []
    for _ in range(8):
        hrefs.extend(page.eval_on_selector_all("a[href*='/c/campaigns/']", "els => els.map(a => a.href)"))
        page.mouse.wheel(0, 1400)
        page.wait_for_timeout(700)
    if not hrefs:
        raise RuntimeError("No campaign links found. Verify Discover and login.")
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
    accepting = bool(re.search(r"(?im)^(accepting clips|join campaign|submit clip)$", body)) and not re.search(
        r"(?im)^(not accepting|submissions closed|paused|out of budget|campaign ended)", body)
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
    desc = body.partition(title)[2] or body
    desc = re.split(r"\n(?:Accepting clips|Not accepting|Show more|Show less|Joined|Closes |Launched )", desc)[0].strip()
    if pool and "Instagram" not in platforms and re.search(r"\bInstagram(?: Reels)?\b", desc, re.I):
        platforms.append("Instagram")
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
    closes = re.search(r"Closes ([A-Za-z]{3}) (\d{1,2})\b", body)
    if closes:
        today = dt.date.today()
        try:
            end = dt.datetime.strptime(f"{closes[1]} {closes[2]} {today.year}", "%b %d %Y").date()
            if end.month == 1 and today.month == 12:
                end = end.replace(year=end.year + 1)
            ends = end.isoformat()
        except ValueError:
            pass
    twitch = sorted({l for l in links if "twitch.tv" in l})
    youtube = sorted({l for l in links if urlsplit(l).hostname in {"www.youtube.com", "youtube.com", "youtu.be", "m.youtube.com"}})
    rules_links = sorted({l for l in links if any(k in l for k in ("docs.google.com", "reachclipping.com", "reachclipping.whop.site/brief/", "notion", "drive.google.com"))})
    simple = ""
    if (not rules_links and not pool and not youtube and len(twitch) == 1 and "Instagram" in platforms
            and title in body and "Brief" in body and len(brief) < 2000 and len(desc) < 1400
            and not re.search(r"rules|requirements|restrictions|dedicated|only accounts", body, re.I)):
        simple = desc + "\n" + re.sub(r"\n[\d.,KM]+\s*views\s*$", "", brief).strip()
    return {"simple_brief": simple, "id": cid, "url": CAMPAIGN.format(cid), "title": title, "category": cat, "accepting": accepting,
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
        notes.append("⚠️ YouTube sources require configured cloud access")
    else:
        notes.append("⚠️ source links not visible before joining (often in a rules doc)")
    if restrictions(text)["overlay"]:
        notes.append("⚠️ Requires a campaign overlay")
    if restrictions(text)["restricted_source"]:
        notes.append("⚠️ Restricted event or episode. Verify exact source before clipping.")
    if restrictions(text)["account_check"]:
        notes.append("⚠️ Dedicated account, niche or multiple platforms required. Check eligibility.")
    return fits, notes


def issue_body(c: dict, notes: list[str]) -> str:
    rate = c["instagram_rate"]
    pay = (f"{rate[0]} per 1K views (min payout {rate[1]}, max {rate[2]})" if rate else
           (f"${c['pool']:,.0f} prize pool split by views" if c["pool"] else "see page"))
    lines = [
        f"<!-- campaign-id:{c['id']} -->",
        "@" + os.environ.get("GITHUB_REPOSITORY_OWNER", "owner"),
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
              "prepare eligible clips and hold publication whenever a requirement cannot be verified.",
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


def scan(root: str, state_dir: str, storage_state: str | None, max_new: int = 40) -> list[dict]:
    created = []
    seen_path = os.path.join(state_dir, "seen_campaigns.json")
    seen = json.load(open(seen_path)) if os.path.exists(seen_path) else {}
    known = known_campaign_urls(root)
    if not storage_state:
        raise RuntimeError("Content Rewards session missing")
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
        if "/login" in page.url:
            raise RuntimeError("Content Rewards session expired")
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
                    number = r.stdout.strip().rsplit("/", 1)[-1]
                    if number.isdigit():
                        created.append({"number": int(number), "title": "New campaign: " + c["title"][:80]})
                    print(f"    -> notified: {r.stdout.strip()}")
            except Exception as e:
                seen.pop(cid, None)
                print(f"  error on {cid}: {type(e).__name__}")
        ctx.close()
        b.close()
    json.dump(seen, open(seen_path, "w"), indent=1)
    return created


# ---------------- approve: join + set up ----------------

def _doc_text(url: str) -> str:
    """Public text of a rules page / Google Doc (best effort)."""
    if urlsplit(url).scheme != "https" or urlsplit(url).hostname not in {
            "docs.google.com", "reachclipping.com", "www.reachclipping.com", "reachclipping.whop.site",
            "notion.so", "www.notion.so"}:
        return "(could not read unrecognized brief host)"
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
        return raw.strip()[:18000]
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


def restrictions(text):
    low = " ".join(text.lower().split())
    return {
        "draft_required": bool(re.search(r"pre[- ]?post review|submit (?:a |your )?draft|pre[- ]?approval|approval before (?:post|publish)|prior approval|do not post until approved",low)),
        "native_partnership_required": bool(re.search(r"paid partnership (?:label|tool|setting)|platform disclosure tools|branded content tool", low)),
        "single_frame": bool(re.search(r"no split[- ]?screen|must fill the full frame|split[- ]?screen (?:is )?(?:not allowed|prohibited)|no side[- ]by[- ]side", low)),
        "account_check": bool(re.search(
            r"(?:must|require[d]?|only|start a).{0,40}dedicated.{0,30}(?:page|account)|"
            r"post every clip on|(?:roblox|gaming)[ -]only accounts|accounts? only|link in (?:your )?bio|branded around|followers? required|own gameplay|record your own", low)),
        "restricted_source": bool(re.search(
            r"only (?:video|episode) to clip|eligible (?:footage|timestamps)|event stream|streams? beginning|only (?:this|the following) (?:stream|vod)|"
            r"only (?:use|clip) (?:the |these )?(?:provided|listed|linked)|\d+:\d+\s*[-–]", low)),
        "audience_check": bool(re.search(r"audience.{0,100}(?:%|countries)|geo(?:graphical)? requirement|% (?:of |tier |native |us |u.s.)|followers?.{0,30}%", low)),
        "overlay": bool(re.search(r"watermark|mandatory logo|(?:must|require[sd]?|mandatory).{0,35}(?:add|use|include|show) (?:the |a )?(?:logo|watermark|overlay)", low)),
    }


def approve(root: str, cid: str, storage_state: str, issue=None) -> dict:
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
            if re.search(r"submissions closed|no longer accepting|out of budget", text, re.I):
                raise RuntimeError("Campaign no longer accepting clips")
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

    rules_docs = {l: _doc_text(l) for l in c["rules_links"] if l}
    all_text = "\n".join([c["description"], c["brief"], *rules_docs.values()])
    # more source links may be inside the rules docs
    extra_links = re.findall(r"https?://[^\s)\]>\"']+", all_text)
    # channel names written as plain text, e.g. "twitch.tv/skiimasktimmy"
    extra_links += [f"https://www.twitch.tv/{h}" for h in re.findall(r"twitch\.tv/([A-Za-z0-9_]{3,25})\b", all_text)
                    if h.lower() not in ("videos", "directory", "downloads")]
    twitch = sorted({t for t in (_twitch_archive(l) for l in c["twitch"] + extra_links
                                if urlsplit(l).hostname in {"twitch.tv", "www.twitch.tv"}) if t})
    youtube = sorted({l for l in c["youtube"] + extra_links if urlsplit(l).hostname in {"www.youtube.com", "youtube.com", "youtu.be", "m.youtube.com"}})
    sources = twitch or youtube

    from .rules import parse_with_patterns
    r = parse_with_patterns(all_text, 30, 75)
    low = all_text.lower()
    flags = restrictions(all_text)
    needs_overlay = flags["overlay"]
    needs_specific = flags["restricted_source"]
    unreadable = any(len(v) >= 18000 or len(v) < 80 or "(could not read" in v or
                     ("reachclipping.whop.site" in k and "requirements" not in v.lower())
                     for k,v in rules_docs.items())
    if re.search(r"rules & requirements|read (?:the )?(?:full |attached )?(?:guide|brief)|see (?:the )?(?:guide|brief)",low) and not rules_docs:
        unreadable = True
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
        "active": bool(sources) and "Instagram" in c["platforms"] and not (
            needs_overlay or needs_specific or flags["account_check"] or unreadable or not all_text.strip()),
        "youtube_only": bool(youtube and not twitch),
        "brief_urls": list(rules_docs),
        "single_frame": flags["single_frame"],
        "audience_check": flags["audience_check"],
        "draft_required": flags["draft_required"],
        "native_partnership_required": flags["native_partnership_required"],
        "prefer_famous": False,
        "credit_streamer": True,
        "games": [],
        "rules_text": all_text,
        "sources": sources,
        "videos_per_source": 6,
        "clips_per_video": 8,
        "max_video_age_days": 30,
        "rules": {"min_seconds": max(30, r.min_seconds), "max_seconds": min(75, max(r.max_seconds, 35)),
                  "platforms": ["instagram"] + [p.lower() for p in c["platforms"] if p != "Instagram"],
                  "required_hashtags": r.required_hashtags, "required_mentions": r.required_mentions,
                  "captions_required": r.captions_required or "add captions" in low,
                  "banned_words": ["fuck", "shit", "bitch", "cunt", "nigga", "nigger", "porn", "nsfw"],
                  "min_views_for_payout": r.min_views_for_payout or 1000},
        "caption_template": "{title}",
        "added_by": "finder",
        "approval_issue": issue,
        "simple_brief": c["simple_brief"],
    }
    if c["ends"]:
        camp["ends"] = c["ends"]
    if handle_names:
        camp["rules"]["caption_must_include_any"] = handle_names
    path = os.path.join(root, "campaigns", f"{slug}.yaml")
    if os.path.exists(path):
        path = os.path.join(root, "campaigns", f"{slug}-{cid[:8]}.yaml")
    with open(path, "x", encoding="utf-8") as f:
        f.write(f"# Added automatically after you approved it on {dt.date.today()}. Review anytime.\n")
        yaml.safe_dump(camp, f, sort_keys=False, allow_unicode=True, width=120)
    return {"path": path, "camp": camp, "joined_before": joined_before, "rules_docs": list(rules_docs),
            "warnings": ([] if sources else ["No supported sources found"])
                        + (["Check account or cross-platform requirements."] if flags["account_check"] else [])
                        + (["Brief unavailable. Preparation blocked."] if unreadable else [])
                        + (["Single frame required. Split-screen disabled."] if flags["single_frame"] else [])
                        + (["Audience eligibility must be verified before publishing."] if flags["audience_check"] else [])
                        + (["Needs an overlay/logo watermark on every clip — kept OFF until it's added (ask Claude)"]
                           if needs_overlay else [])
                        + (["Rules limit footage to a specific stream/event — check the sources before turning it on"]
                           if needs_specific else [])}


def verify_simple(camp, storage_state):
    """Re-read the current campaign before automatic clearance."""
    from .submitter import Blocked
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(storage_state=storage_state)
        page = ctx.new_page()
        url = camp["campaign_url"]
        text = _page_text(page, url)
        current = parse_campaign(text, _links(page), url.rsplit("/", 1)[-1])
        browser.close()
    if (not current["simple_brief"] or current["simple_brief"] != camp["simple_brief"]
            or current["title"] != camp["name"] or current["twitch"] != camp["sources"]
            or current["ends"] != camp.get("ends") or "Joined" not in text):
        raise Blocked("Campaign changed. Review before publishing.")
