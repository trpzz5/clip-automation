"""Bind a campaign review to the actual video, source, caption and current YAML."""
import hashlib
import json
import re
import time
from pathlib import Path

from .rules import build_rules
from .submitter import Blocked


def fingerprint(camp, row, path, account):
    data = json.dumps([account, camp, list(row)], default=str, sort_keys=True).encode()
    return hashlib.sha256(data + b"\0" + Path(path).read_bytes()).hexdigest()


def validate(camp, cfg, row, path, review):
    url, start, end, caption = row
    if not camp.get("active") or not camp.get("campaign_url") or not camp.get("sources"):
        raise Blocked("Campaign not configured")
    if camp.get("source_hold"):
        raise Blocked(camp["source_hold"])
    if camp.get("audience_check"):
        audience = cfg.get("verified_audience") or {}
        if (audience.get("account") != cfg["instagram_username"] or
                audience.get("expires", 0) <= time.time() or
                not 50 <= audience.get("eligible_percent", 0) <= 100):
            raise Blocked("Missing current audience evidence for US, CA, AU, UK and NZ")
    if not review or review.get("expires", 0) <= time.time():
        raise Blocked("Missing or expired clip and audience review")
    if review.get("fingerprint") != fingerprint(camp, row, path, cfg["instagram_username"]):
        raise Blocked("Clip, source, campaign or account changed after review")
    if not (0 < review.get("minutes", 0) <= 30):
        raise Blocked("No verified submission window")
    rules = build_rules(camp, cfg)
    if not rules.allows_instagram() or not rules.min_seconds <= end-start <= rules.max_seconds:
        raise Blocked("Platform or duration mismatch")
    tokens = {x.lower() for x in re.findall(r"(?<!\w)[#@]\w+", caption)}
    if any(x.lower() not in tokens for x in rules.required_hashtags + rules.required_mentions):
        raise Blocked("Missing required tag or mention")
    if len(re.findall(r"#\w+", caption)) > 5 or len(caption) > 2200:
        raise Blocked("Caption exceeds limits")
    if any(x.lower() not in caption.lower() for x in rules.caption_must_include):
        raise Blocked("Required caption text missing")
    if rules.caption_must_include_any and not any(
            re.search(r"\b" + re.escape(x) + r"\b", caption, re.I) for x in rules.caption_must_include_any):
        raise Blocked("Required creator missing")
    if review.get("source") != url or not review.get("criteria_verified") is True:
        raise Blocked("Source, content or audience not verified")
    if camp.get("eligible_ranges"):
        creator = review.get("creator", "")
        bounds = camp["eligible_ranges"].get(creator)
        if (not bounds or start < bounds[0] or (bounds[1] is not None and end > bounds[1])
                or not re.search(r"\b" + re.escape(creator) + r"\b", caption, re.I)):
            raise Blocked("Wrong creator or outside eligible event range")
    return review["minutes"] * 60


def automated_window(camp):
    """Accept only a complete, simple brief tied to a specific approved Twitch VOD.
    Anything outside this grammar requires review. Never infer consent from an empty brief.
    """
    if (camp.get("added_by") != "finder" or not camp.get("active") or camp.get("brief_urls")
            or camp.get("source_hold") or camp.get("audience_check") or camp.get("single_frame")
            or not camp.get("approval_issue") or not camp.get("simple_brief")):
        return 0
    sources = camp.get("sources", [])
    if len(sources) != 1 or not re.fullmatch(r"https://www\.twitch\.tv/videos/\d+", sources[0]):
        return 0
    source = False
    deadline = 0
    for line in camp["simple_brief"].splitlines():
        line = line.strip().rstrip(".")
        if not line:
            continue
        if re.fullmatch(r"(?:clip|source|clip from|use only)[: ]+https://(?:www\.)?twitch\.tv/videos/\d+", line, re.I):
            if line.split("/")[-1] != sources[0].split("/")[-1]:
                return 0
            source = True
        elif re.fullmatch(r"caption must include [#@]\w+(?:[, ]+[#@]\w+)*", line, re.I):
            continue
        elif re.fullmatch(r"(?:post (?:to|on) )?instagram(?: reels)?", line, re.I):
            continue
        elif re.fullmatch(r"submit (?:your clip )?within 30 minutes of posting", line, re.I):
            deadline = 30
        else:
            return 0
    return deadline if source else 0


def auto_review(camp, cfg, row, path):
    from .compliance import check
    minutes = automated_window(camp)
    url, start, end, caption = row
    if not minutes or url not in camp["sources"] or start < 0 or end <= start:
        raise Blocked("Requires campaign review")
    required = re.findall(r"[#@]\w+", camp["simple_brief"])
    if not set(map(str.lower, required)).issubset(set(re.findall(r"(?<!\w)[#@]\w+", caption.lower()))):
        raise Blocked("Missing campaign tag")
    if check(path, caption, "", build_rules(camp, cfg), False):
        raise Blocked("Rendered video did not pass final validation")
    return dict(minutes=minutes, expires=time.time()+120, source=url, criteria_verified=True,
                fingerprint=fingerprint(camp, row, path, cfg["instagram_username"]))
