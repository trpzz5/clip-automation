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
