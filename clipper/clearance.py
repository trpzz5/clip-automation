"""Final campaign clearance. No rendering heuristic can certify rights or originality."""
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from .submitter import Blocked


def check_watermark(camp, path):
    brand = camp.get("watermark")
    if not brand or not path or not Path(path).is_file():
        raise Blocked("Missing approved watermark")
    if hashlib.sha256(Path(path).read_bytes()).hexdigest() != brand.get("sha256"):
        raise Blocked("Watermark does not match the approved PNG")
    from .render import brand_filter
    brand_filter(brand)
    if "moorhouse" in camp["name"].lower() and not 0.10 <= brand["opacity"] <= 0.30:
        raise Blocked("MoorHouse requires 10 to 30 percent opacity")


def required_evidence(camp):
    return dict(
        source_rights_reference="", music_rights_reference="", third_party_rights_reference="",
        original_contribution="", editorial_review=False, disclosure_overlay_verified=False,
        native_partnership="unknown", native_tool_evidence="", oral_disclosure="unknown",
        draft_status="unknown", draft_receipt="", live_brief_sha256="", source_time_verified=False,
        source_creator_verified=False, visual_rules_verified=False, watermark_verified=False,
        account_eligible=False, instagram_restrictions_resolved=False, transcript_checked=False,
        captions_present=False, transcript="", source_start=None, source_end=None,
        exact_event_vod="", single_frame_verified=False, account_rules_reference="",
        source_is_official=False, reviewed_at=0)


def audience(camp, cfg, now):
    text = str(camp.get("rules_text",""))
    needed = camp.get("audience_check") or re.search(
        r"(?:audience|followers?|views?).{0,80}\d+\s*%|\d+\s*%.{0,50}(?:audience|countries|Tier 1)", text,re.I|re.S)
    if not needed:
        return
    a = cfg.get("verified_audience") or {}
    if (a.get("account") != cfg["instagram_username"] or a.get("expires",0) <= now or
            not 0 < a.get("observed_at",0) <= now or not a.get("evidence_reference") or
            a.get("metric") != camp.get("audience_metric","audience") or
            a.get("countries") != ["AU","CA","GB","NZ","US"] or
            not 50 <= a.get("eligible_percent",0) <= 100):
        raise Blocked("Missing current audience evidence for US, CA, AU, UK and NZ")
    if re.search(r"\b(?!50\b)\d+\s*%.{0,45}(?:tier|audience|countries|u\.s\.|views|native)",text,re.S|re.I):
        raise Blocked("Nonstandard audience conditions require a campaign-specific check")


def _seconds(v):
    if isinstance(v, (float,int)):
        return v
    return sum(int(s)*60**i for i,s in enumerate(v.split(":")[::-1]))


def verify_source(camp,row,proof):
    url, start, end, caption = row
    if not (url == proof.get("source") and urlsplit(url).scheme == "https" and
            start >= 0 and end > start and proof.get("source_start") == start and proof.get("source_end") == end):
        raise Blocked("Unreviewed source or cut")
    if camp.get("eligible_ranges") and url != proof.get("exact_event_vod"):
        raise Blocked("Wrong event VOD")
    # Channel archives do not grant blanket approval to all their videos.
    listed = False
    for src in camp["sources"]:
        src = src if isinstance(src,dict) else {"url":src}
        if src.get("url") != url:
            continue
        listed = True
        if camp.get("eligible_ranges") and proof.get("creator") not in (src.get("mention") or []):
            raise Blocked("Event creator does not match the listed VOD")
        if start < _seconds(src.get("from",0)) or (src.get("to") not in (None,"end","END") and end > _seconds(src["to"])):
            continue
        if src.get("mention") and not any(re.search(r"\b"+re.escape(n)+r"\b",caption,re.I) for n in src["mention"]):
            continue
        return
    if listed:
        raise Blocked("Cut or creator does not match the reviewed source constraints")
    if camp.get("eligible_ranges") or url not in camp.get("approved_vods",[]):
        raise Blocked("Exact VOD not in the reviewed source list")


def editorial(camp,cfg,row,path,proof):
    from . import compliance
    from .rules import build_rules
    now = time.time()
    if not proof or not 0 < proof.get("reviewed_at",0) <= now < proof.get("expires",0):
        raise Blocked("A current editorial review is required")
    for field in ("source_rights_reference","music_rights_reference","third_party_rights_reference",
                  "original_contribution","account_rules_reference","native_tool_evidence"):
        if not isinstance(proof.get(field),str) or proof[field].strip().lower() in ("","unknown","pending","n/a","yes","no"):
            raise Blocked("Review evidence missing for "+field)
    for field in ("source_time_verified","source_creator_verified","editorial_review","account_eligible",
                  "source_is_official","visual_rules_verified","instagram_restrictions_resolved",
                  "disclosure_overlay_verified","transcript_checked"):
        if proof.get(field) is not True:
            raise Blocked("Review missing for "+field)
    if not re.match(r"^#ad(?:\s|$)",row[3],re.I):
        raise Blocked("Missing opening caption disclosure")
    if proof.get("native_partnership") != "unavailable" or camp.get("native_partnership_required") or re.search(
            r"(?:platform disclosure tools|paid partnership (?:tool|label)|branded content tool)",camp.get("rules_text",""),re.I):
        raise Blocked("Use Instagram's native partnership workflow. API publishing held")
    if proof.get("oral_disclosure") not in ("verified_first_10s","not_on_camera_or_voiceover"):
        raise Blocked("Oral disclosure review missing")
    draft = proof.get("draft_status")
    if draft == "approved":
        if not (proof.get("draft_receipt") or "").strip():
            raise Blocked("Draft approval receipt missing")
    elif draft != "not_required" or camp.get("draft_required") or re.search(
            r"pre[- ]?post review|submit (?:a |your )?draft|prior approval|approval before post",camp.get("rules_text",""),re.I):
        raise Blocked("Draft approval is unresolved")
    from .finder import restrictions
    flags = restrictions(camp.get("rules_text",""))
    if flags["draft_required"] and draft != "approved":
        raise Blocked("Draft receipt required")
    if flags["native_partnership_required"]:
        raise Blocked("Native label requires manual publication")
    if (camp.get("single_frame") or flags["single_frame"]) and proof.get("single_frame_verified") is not True:
        raise Blocked("Verify creator-only full frame")
    if flags["overlay"] or camp.get("watermark") or camp.get("overlay_image") or "moorhouse" in camp["name"].lower():
        check_watermark(camp,Path(__file__).resolve().parents[1]/camp.get("overlay_image",""))
        if proof.get("watermark_verified") is not True:
            raise Blocked("Confirm brand placement throughout the final cut")
    verify_source(camp,row,proof)
    audience(camp,cfg,now)
    if not re.fullmatch(r"[0-9a-f]{64}",proof.get("live_brief_sha256","")):
        raise Blocked("Missing live campaign snapshot")
    rules = build_rules(camp,cfg)
    info = compliance.media_info(path)
    if not rules.min_seconds <= info["duration"] <= rules.max_seconds:
        raise Blocked("Rendered duration outside campaign limits")
    if compliance.check(path,row[3],proof.get("transcript",""),rules,proof.get("captions_present") is True):
        raise Blocked("Final media or caption checks failed")


def snapshot(camp, storage_state):
    from . import finder
    from playwright.sync_api import sync_playwright
    url = camp["campaign_url"]
    if not re.fullmatch(r"https://contentrewards\.com/c/campaigns/[a-f0-9-]{36}",url):
        raise Blocked("Invalid campaign endpoint")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(storage_state=storage_state)
        finder._page_text(page,url)
        main = page.locator("main")
        title = main.get_by_role("heading",level=1).inner_text().strip()
        text = main.inner_text()
        links = sorted({h for h in main.locator("a[href]").evaluate_all("els=>els.map(a=>a.href)")
                        if h.startswith("https://") and urlsplit(h).hostname != "contentrewards.com"})
        if page.url.rstrip("/") != url or title != camp["name"].strip() or "Joined" not in text.splitlines():
            raise Blocked("Campaign identity or enrollment changed")
        browser.close()
    if "\nBrief\n" not in text or "Show more" in text.splitlines():
        raise Blocked("Incomplete live brief")
    parsed = finder.parse_campaign("__TITLE__:"+title+"\n"+text,links,url.rsplit("/",1)[-1])
    if not parsed["accepting"] or "Instagram" not in parsed["platforms"]:
        raise Blocked("Instagram eligibility or campaign status unclear")
    docs = {}
    refs = set(parsed["rules_links"]) | set(camp.get("brief_urls") or [])
    for field in ("brief_url","rules_url"):
        if camp.get(field):
            refs.add(camp[field])
    for ref in sorted(refs):
        doc = finder._doc_text(ref)
        if len(doc)<80 or len(doc)>=18000 or "(could not read" in doc:
            raise Blocked("External brief unavailable or truncated")
        docs[ref]=doc
    brief = text.split("\nBrief\n",1)[1].split("Top clippers")[0].split("Views across")[0].strip()
    if not brief:
        raise Blocked("Empty live brief")
    material = [url,title,text.split("\nJoined\n")[0],brief,links,docs,parsed["ends"],parsed["platforms"],parsed["instagram_rate"]]
    return hashlib.sha256(json.dumps(material,ensure_ascii=False).encode()).hexdigest()
