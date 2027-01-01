"""Clip pipeline: authorized YouTube sources -> compliant vertical clips with game captions -> Instagram Reels.

Usage:
  python run.py game "Minecraft" [count]   find clippable videos of a game, clip them, (auto mode) post
  python run.py run                        process every active campaign in campaigns/
  python run.py post                       post clips already made and waiting
  python run.py views                      update Instagram view counts and payout status
  python run.py report                     list everything + write submissions.csv
  python run.py rules                      show rules read from each active campaign
  python run.py login                      one-time Instagram login in the automation browser
  python run.py login-rewards              one-time Content Rewards login (for auto-submitting reels)

What counts as "clippable" (anything else is skipped):
  1. a video from a channel/link listed in an active campaign you joined (that campaign's rules apply), or
  2. a video YouTube marks as Creative Commons (reuse allowed, credit added to the caption).
"""
from __future__ import annotations

import csv
import glob
import json
import os
import re
import sys
import time
import traceback

import yaml
from clipper import clearance

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
for _s in (sys.stdout, sys.stderr):  # emoji in titles/captions must not crash Windows consoles/log files
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from clipper import captions, cloud, compliance, facecam, finder, highlights, igapi, creators, motion, picker, poster, render, sources, submitter, subtitles, viral  # noqa: E402
from clipper.db import DB
from clipper import review  # noqa: E402
from clipper.rules import Rules, build_rules  # noqa: E402


class StopMaking(Exception):
    """Raised when this run has made its share of new clips."""


# ---------------- config ----------------

def load_cfg() -> dict:
    with open(os.path.join(ROOT, "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    local = os.path.join(ROOT, "config.local.yaml")  # private, not committed (e.g. rewards_email)
    if os.path.exists(local):
        with open(local, encoding="utf-8") as f:
            cfg.update(yaml.safe_load(f) or {})
    if cloud.IS_CLOUD:  # GitHub Actions: no screen, official Instagram API, saved Content Rewards session
        cfg.update(cfg.get("cloud") or {})
        cfg["headless"] = True
        cfg["poster"] = "api"
    if os.environ.get("CLIP_MODE") in ("auto", "dry_run"):
        cfg["mode"] = os.environ["CLIP_MODE"]
    cfg["_made"] = 0
    cfg["_t0"] = time.time()
    picker.TARGET_SECONDS = cfg.get("target_seconds", 30)
    return cfg


def campaign_ended(camp: dict | None) -> bool:
    ends = (camp or {}).get("ends")
    return bool(ends) and time.strftime("%Y-%m-%d") > str(ends)


def load_campaigns(cfg: dict) -> list[dict]:
    out = []
    for path in sorted(glob.glob(os.path.join(ROOT, "campaigns", "*.yaml"))):
        if os.path.basename(path).startswith("_"):
            continue
        with open(path, encoding="utf-8") as f:
            c = yaml.safe_load(f) or {}
        if c.get("active"):
            c["_file"] = path
            c.setdefault("name", os.path.splitext(os.path.basename(path))[0])
            c["_rules"] = build_rules(c, cfg)
            out.append(c)
    return out


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "x"


def mentions_game(info: dict, game: str) -> bool:
    g = re.sub(r"[^a-z0-9]", "", game.lower())
    hay = " ".join([info.get("title") or "", info.get("description") or "", " ".join(info.get("tags") or [])])
    return g in re.sub(r"[^a-z0-9]", "", hay.lower())


# ---------------- clip one moment ----------------

def process_clip(cfg, db, *, label, rules: Rules, info, cues, start, end, game=None, campaign=None,
                 credit=None, peak_at: float | None = None) -> str:
    url = info["webpage_url"]
    folder = os.path.join(ROOT, "output", slug(label), f"{info['id']}_{int(start)}")
    os.makedirs(folder, exist_ok=True)
    print(f"  clip {info.get('title','')[:60]!r} {start:.0f}-{end:.0f}s")
    try:
        seg = sources.download_segment(url, start, end, folder)
        srt, transcript = None, ""
        out = os.path.join(folder, "clip.mp4")
        paid = bool((campaign or {}).get("campaign_url"))
        watermark = (campaign or {}).get("watermark")
        if paid and cfg.get("reel_style", "standout") != "standout":
            raise ValueError("Paid clips require the disclosure renderer")
        overlay = (campaign or {}).get("overlay_image")
        overlay_path = os.path.join(ROOT, overlay) if overlay else None
        if watermark:
            clearance.check_watermark(campaign, overlay_path)
        if paid and overlay and not watermark:
            raise ValueError("Specify the approved watermark asset and placement")
        hook = viral.choose(campaign, str(info["id"])+"_"+str(int(start))) if not paid else {}
        if paid:
            # Never invent a reaction or CTA for a paid draft.
            hook = {"screen": "", "caption": "", "hashtags": []}
        if cfg.get("reel_style", "standout") == "standout":
            # Stand-out format: cold open on the peak, facecam on top (or zoomed gameplay), word-by-word captions.
            info_m = compliance.media_info(seg)
            src_w, src_h = info_m.get("width") or 1920, info_m.get("height") or 1080
            cam = facecam.find(seg, end - start, src_w, src_h) if cfg.get("facecam_layout", True) else None
            # A campaign that requires the facecam on screen never gets the zoomed crop (it could cut the cam off).
            full_frame = bool(re.search(r"face ?cam", (campaign or {}).get("rules_text") or "", re.I))
            lay = render.layout(bool(cam), full_frame)
            if (campaign or {}).get("single_frame"):
                # Use only the creator camera. Never stack gameplay beneath it.
                lay = render.layout(False, False)
                if not cam:
                    raise ValueError("Creator camera missing. Single-frame cut needs review")
                lay["mode"] = "portrait"
            if cfg.get("motion_check", True):
                # The reel's lower half must show live gameplay / IRL action - not chat, a menu, a scoreboard,
                # a black/loading screen or a still scene (those reels got almost no views).
                crop, mask = motion.region(lay["mode"], src_w, src_h, cam)
                if lay["mode"] == "portrait":
                    crop, mask = render.portrait_crop(cam), None
                m = motion.measure(seg, crop, mask)
                why = motion.verdict(m)
                if why:
                    print(f"    -> skipped: {why}")
                    os.remove(seg)
                    db.add(campaign=label, video_url=url, video_title=info.get("title"), start=start, end=end,
                           path="", caption="", status="skipped", problems=why[:300])
                    return "skipped"
            cold = peak_at if (cfg.get("cold_open", True) and peak_at is not None and peak_at + 2 <= end - start) \
                else None
            words = subtitles.transcribe(seg) if cfg.get("word_captions", True) else []
            if words and cold is not None:
                words = subtitles.shift_for_cold_open(words, cold)
            hook_txt = viral.wrap(hook["screen"].upper()) if cfg.get("hook_text", True) and hook["screen"] else None
            ass = None
            if words or hook_txt:
                font = "Arial Black" if os.name == "nt" else "DejaVu Sans"
                transcript = subtitles.write_ass(words, os.path.join(folder, "caps.ass"), y=lay["cap_y"],
                                                 banned=rules.banned_words, font=font, hook=hook_txt,
                                                 hook_y=lay["hook_y"])
                ass = "caps.ass"
            print(f"    style: layout {lay['mode']} ({'facecam on top' if cam else 'no facecam found'}), "
                  f"cold open {'yes' if cold is not None else 'no'}, captions {'yes' if words else 'no speech'}")
            render.render_reel(seg, out, facecam=cam, cold_open_at=cold, ass_name=ass,
                               overlay_png=overlay_path, lay=lay, paid=paid, watermark=watermark)
            srt = ass if words else None
        else:
            has_hook = cfg.get("hook_text", True) and viral.prepare_text_files(folder, hook["screen"])
            if cues and (cfg.get("burn_captions") or rules.captions_required):
                transcript = render.write_srt(cues, start, end, os.path.join(folder, "subs.srt"))
                srt = "subs.srt" if transcript else None
            render.render(seg, out, srt, overlay_path, hook_text=has_hook)
        os.remove(seg)
        caption = captions.build(game, info, transcript, rules, dict(campaign or {}, _viral=hook), credit,
                                 cfg.get("claude_model"))
        with open(os.path.join(folder, "caption.txt"), "w", encoding="utf-8") as f:
            f.write(caption)
        famous = creators.found(info.get("title", ""), transcript) if creators.enabled(campaign) else []
        if famous:
            print(f"    well-known creator named: {', '.join(famous)} -> posted first")
        problems = compliance.check(out, caption, transcript, rules, has_captions=bool(srt))
        status = "rejected" if problems else "ready"
        print(f"    -> {status}" + (f": {'; '.join(problems)}" if problems else ""))
        path = out
        if cloud.IS_CLOUD and status == "ready":  # keep the clip in the repo's release storage until posted
            asset = re.sub(r"[^A-Za-z0-9_.-]", "-", f"{slug(label)}_{info['id']}_{int(start)}.mp4")
            path = "release:" + cloud.store_clip(out, asset)
        db.add(campaign=label, video_url=url, video_title=info.get("title"), start=start, end=end, path=path,
               caption=caption, status=status, problems="; ".join(problems), min_views=rules.min_views_for_payout,
               style=cfg.get("style_label") or cfg.get("reel_style", "standout"), priority=1 if famous else 0)
        cfg["_made"] += 1
        return status
    except Exception as e:
        print(f"    -> error: {e}")
        db.add(campaign=label, video_url=url, video_title=info.get("title"), start=start, end=end,
               path="", caption="", status="error", problems=str(e)[:500])
        return "error"


def game_windows(info: dict, games: list[str]):
    """For Twitch VODs, the time ranges whose chapter is the campaign's game. None = no restriction."""
    if not games or not str(info.get("extractor_key", "")).lower().startswith("twitch"):
        return None
    chapters = info.get("chapters") or []
    if not chapters:
        return None if mentions_game(info, games[0]) else []
    return [(c["start_time"], c["end_time"]) for c in chapters
            if any(g.lower() in (c.get("title") or "").lower() for g in games)]


def _hms(v, default: float) -> float:
    if v is None or str(v).strip().lower() in ("start", "end", ""):
        return default
    parts = [float(x) for x in str(v).split(":")]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def clip_video(cfg, db, info, *, label, rules, game=None, campaign=None, credit=None, per_video=2,
               window=None) -> int:
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        print(f"  skip (still live, clipped once the VOD is finished): {info.get('title','')[:60]}")
        return 0
    if window:  # exact approved range given by the campaign
        dur = float(info.get("duration") or 0)
        windows = [(_hms(window.get("from"), 0.0), _hms(window.get("to"), dur))]
    else:
        windows = game_windows(info, rules.games)
    if windows == []:
        print(f"  skip (no {rules.games[0]} segment): {info.get('title','')[:60]}")
        return 0
    cues = sources.fetch_subtitles(info) if (cfg.get("burn_captions") or rules.captions_required) else []
    made = 0
    picks = None
    if cfg.get("smart_picking", True):  # any source: Twitch and YouTube VODs alike
        # Best moments from the stream's audio (loud reactions / fights / hype), analysed once per stream.
        try:
            wins = windows or [(0.0, float(info.get("duration") or 0))]
            url = info["webpage_url"]
            rows = db.con.execute("SELECT start, status FROM clips WHERE campaign=? AND video_url=? "
                                                   "AND status NOT IN ('error','replaced')", (label, url)).fetchall()
            taken = [r[0] for r in rows]   # skipped moments stay "taken" (never re-picked) but use no quota
            want = max(0, per_video - sum(1 for r in rows if r[1] != "skipped"))
            print(f"  {info.get('title','')[:50]!r}: {len(rows)} moment(s) used before, {want} more wanted")
            if want:
                a = highlights.analyze(url, info["id"], wins, os.path.join(cloud.STATE_DIR or ROOT, "analysis"))
                picks = highlights.best_moments(a, wins, picker.target_length(rules), want, taken)
                print(f"  [highlights] picked {len(picks)} loudest moment(s)")
            else:
                picks = []
        except Exception as e:
            print(f"  [highlights] analysis failed ({e}); using evenly spaced moments")
            picks = None
    smart = picks is not None
    if picks is None:
        picks = picker.pick(info, rules, cues, count=per_video, model=cfg.get("claude_model"), windows=windows)
    for start, end in picks:
        peak_at = highlights.HOOK_AT if smart else None   # smart picks put the loudest moment ~HOOK_AT s in
        if db.seen(label, info["webpage_url"], start):
            continue
        if cfg.get("max_new_clips_per_run") and cfg["_made"] >= cfg["max_new_clips_per_run"]:
            raise StopMaking
        if time.time() - cfg.get("_t0", time.time()) > cfg.get("max_minutes_making", 45) * 60:
            raise StopMaking  # keep each run well inside GitHub's time limit; the rest continues next run
        if cfg.get("ready_stock") and active_stock(db, cfg) >= cfg["ready_stock"]:
            raise StopMaking
        if process_clip(cfg, db, label=label, rules=rules, info=info, cues=cues, start=start, end=end,
                        game=game, campaign=campaign, credit=credit, peak_at=peak_at) == "ready":
            made += 1
            if "_camp_quota" in cfg:
                cfg["_camp_made"] += 1
                if cfg["_camp_made"] >= cfg["_camp_quota"]:
                    raise CampaignStocked
    return made


# ---------------- game mode ----------------

def game_mode(cfg, db, game: str, want: int) -> None:
    gcfg = cfg.get("game_mode") or {}
    camps = [c for c in load_campaigns(cfg)
             if any(game.lower() in g.lower() or g.lower() in game.lower() for g in c["_rules"].games)]
    camps = [c for c in camps if c["_rules"].allows_instagram()]
    print(f"Game: {game}")
    print(f"  paying campaigns for this game: {[c['name'] for c in camps] or 'none'}")

    # Candidate videos: (url, campaign-or-None)
    cands: list[tuple[str, dict | None]] = []
    for c in camps:
        for src in c.get("sources") or []:
            src = src["url"] if isinstance(src, dict) else src
            try:
                cands += [(u, c) for u in sources.list_videos(src, cfg["videos_per_source"])]
            except Exception as e:
                print(f"  source failed {src}: {e}")
    if camps:  # general search, kept only if uploaded by a campaign's approved channel
        try:
            cands += [(u, None) for u in sources.search_videos(f"{game} gameplay", gcfg.get("search_results", 15), False)]
        except Exception as e:
            print(f"  search failed: {e}")
    if gcfg.get("allow_creative_commons", True):
        try:
            cands += [(u, None) for u in sources.search_videos(f"{game} gameplay", gcfg.get("search_results", 15), True)]
        except Exception as e:
            print(f"  CC search failed: {e}")

    seen_urls, made = set(), 0
    cc_rules = Rules(min_seconds=gcfg.get("min_seconds", cfg["default_min_seconds"]),
                     max_seconds=gcfg.get("max_seconds", cfg["default_max_seconds"]),
                     banned_words=gcfg.get("banned_words", []), games=[game], platforms=["instagram"])
    for url, camp in cands:
        if made >= want:
            break
        if url in seen_urls:
            continue
        seen_urls.add(url)
        try:
            info = sources.video_info(url)
        except Exception as e:
            print(f"  skip {url}: {e}")
            continue
        if sources.is_too_old(info, gcfg.get("max_video_age_days", 0)):
            continue
        if not mentions_game(info, game):
            continue
        if camp is None:  # find a campaign whose approved channel uploaded it
            camp = next((c for c in camps if any(sources.channel_matches(info, s["url"] if isinstance(s, dict) else s)
                                               for s in c.get("sources") or [])), None)
        if camp is not None:
            label, rules, credit = camp["name"], camp["_rules"], None
            why = f"approved source of campaign '{camp['name']}'"
        elif sources.is_creative_commons(info):
            label, rules = f"CC - {game}", cc_rules
            credit = f"🎥 Credit: {info.get('uploader') or info.get('channel')} on YouTube (CC BY) {info['webpage_url']}"
            why = "Creative Commons licence"
        else:
            continue  # not licensed for clipping
        print(f"\n- {info.get('title','')[:70]!r} [{why}]")
        made += clip_video(cfg, db, info, label=label, rules=rules, game=game, campaign=camp, credit=credit,
                           per_video=min(2, want - made))
    print(f"\n{made} compliant clip(s) ready for {game}.")
    if not camps:
        print("  Note: no joined campaign lists this game, so these clips come from Creative Commons videos.\n"
              "  They can be posted, but no campaign pays for them. Add the campaign under campaigns/ to get paid.")


# ---------------- campaign mode ----------------

def active_stock(db, cfg=None):
    if not cloud.IS_CLOUD:
        return len(db.ready())
    states = _status()
    eligible = None
    if cfg and cfg.get("mode") == "auto":
        eligible = {c["name"] for c in load_campaigns(cfg) if review.automated_window(c)
                    and not campaign_ended(c) and c["_rules"].allows_instagram()}
    return sum(states.get(row[1], {}).get("live") is True and
               (eligible is None or row[1] in eligible or
                str(row[0]) in (cfg.get("reviewed_clips") or {})) for row in db.ready())


def campaign_mode(cfg, db) -> None:
    stock = active_stock(db, cfg)
    if cfg.get("ready_stock") and stock >= cfg["ready_stock"]:
        print(f"\n{stock} clips already stored and ready (target {cfg['ready_stock']}); not making more this run")
        return
    try:
        _campaign_mode(cfg, db)
    except StopMaking:
        print(f"\nmade {cfg['_made']} new clip(s) this run (limit reached); the rest continue next run")


class CampaignStocked(Exception):
    """This campaign has enough clips for its remaining posting slots."""


def can_make_here(cfg, camp: dict) -> bool:
    """YouTube refuses GitHub's servers ("confirm you're not a bot") unless yt-dlp has a YouTube login (the
    optional YT_COOKIES secret). Campaigns marked youtube_only can only be clipped in the cloud with it."""
    if camp.get("source_hold"):
        return False
    if not camp.get("youtube_only") or not cloud.IS_CLOUD or cfg.get("_pc_clip"):
        return True
    return bool(os.environ.get("YT_COOKIES"))


# ---------------- campaign live/paused status (read from Content Rewards) ----------------

def _status_path() -> str:
    return os.path.join(cloud.STATE_DIR or ROOT, "campaign_status.json")


def _status() -> dict:
    try:
        with open(_status_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def campaign_paused(name: str) -> bool:
    """Block unconfirmed campaigns in the cloud."""
    return cloud.IS_CLOUD and _status().get(name, {}).get("live") is not True


def refresh_campaign_status(cfg, camps: list[dict]) -> None:
    """Every few hours, open each active campaign's page and note whether it can take submissions. A paused
    (e.g. out-of-budget) campaign gets no posts and no new clips until it is live again - posting there earns
    nothing. Its stored clips are kept for when it resumes."""
    if not cloud.IS_CLOUD:
        return
    st = _status()
    if (all(c["name"] in st for c in camps) and not cfg.get("_force_status") and
            time.time() - st.get("_checked", 0) < cfg.get("status_check_hours", 3) * 3600):
        return
    sf = cloud.rewards_storage_state_path()
    if not sf:
        return
    by_url = {c["campaign_url"]: c["name"] for c in camps if c.get("campaign_url")}
    try:
        res = submitter.campaign_states(list(by_url), sf)
        cloud.save_rewards_storage_state(sf)
    except Exception as e:
        print(f"campaign status check failed: {e}")
        return
    finally:
        if os.path.exists(sf):
            os.remove(sf)
    print("\n== campaign status on Content Rewards ==")
    for url, name in by_url.items():
        r = res.get(url) or {"live": None, "note": "not checked"}
        before = st.get(name, {}).get("live")
        st[name] = {"live": r["live"], "note": r["note"], "checked": time.time()}
        word = {True: "live", False: "PAUSED", None: "unknown (blocked)"}[r["live"]]
        changed = "  <- changed" if before is not None and before != r["live"] else ""
        print(f"  {name[:45]}: {word}{(' - ' + r['note']) if r['note'] else ''}{changed}")
    st["_checked"] = time.time()
    with open(_status_path(), "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)


def stock_targets(cfg, db, camps) -> dict:
    """How many ready clips each campaign should have: its share of the daily posts x days it still runs
    (capped at `stock_days`), so clips are never made for slots after a campaign's deadline."""
    import datetime as _dt
    import math
    live = [c for c in camps if not campaign_ended(c) and c["_rules"].allows_instagram()
            and not campaign_paused(c["name"]) and can_make_here(cfg, c)]
    per_day = cfg["max_posts_per_day"] / max(1, len(live))
    horizon = cfg.get("stock_days", 10)
    today = _dt.date.today()
    out = {}
    for c in live:
        days = horizon
        if c.get("ends"):
            ends = c["ends"] if isinstance(c["ends"], _dt.date) else _dt.date.fromisoformat(str(c["ends"]))
            days = min(horizon, (ends - today).days + 1)
        waiting = sum(1 for r in db.ready() if r[1] == c["name"])
        target = math.ceil(per_day * max(0, days))
        out[c["name"]] = {"target": target, "waiting": waiting, "need": max(0, target - waiting), "days": days}
    return out


def _campaign_mode(cfg, db) -> None:
    camps = load_campaigns(cfg)
    if cloud.IS_CLOUD and cfg.get("mode") == "auto" and not cfg.get("_pc_clip"):
        camps = [c for c in camps if review.automated_window(c)]
        if not camps:
            print("No campaigns cleared for unattended clipping. Stored clips retained for review.")
            return
    targets = stock_targets(cfg, db, camps)
    for name, t in targets.items():
        print(f"  stock plan: {name[:40]}: {t['waiting']} ready / target {t['target']} "
              f"({t['days']} day(s) of posting left in the plan) -> make {t['need']}")
    # The per-run clip limit is SHARED between campaigns: the campaign with the fewest ready clips (then the
    # soonest deadline) goes first, and each gets an equal slice in the first pass. Before this, the first
    # campaign used the whole limit every run and the others starved (YourRAGE sat at 0 clips).
    order = sorted(camps, key=lambda c: (targets.get(c["name"], {}).get("waiting", 0),
                                         targets.get(c["name"], {}).get("days", 99)))
    needy = [c for c in order if targets.get(c["name"], {}).get("need", 0) > 0
             and (not cfg.get("_only_camp") or c["name"] == cfg["_only_camp"])]
    budget = cfg.get("max_new_clips_per_run") or 0
    share = -(-budget // len(needy)) if budget and needy else None   # ceil
    made_for = {}
    _stock_pass(cfg, db, order, targets, made_for, share)
    if share is not None and cfg.get("_made", 0) < budget:
        _stock_pass(cfg, db, needy, targets, made_for, None, quiet=True)   # leftover budget, same order


def _stock_pass(cfg, db, camps, targets, made_for, share, quiet=False) -> None:
    for camp in camps:
        rules = camp["_rules"]
        if quiet:
            left = targets.get(camp["name"], {}).get("need", 0) - made_for.get(camp["name"], 0)
            if left <= 0 or campaign_ended(camp) or campaign_paused(camp["name"]) or not can_make_here(cfg, camp) \
                    or not rules.allows_instagram():
                continue
            print(f"\n== {camp['name']} (leftover budget) ==")
        else:
            print(f"\n== {camp['name']} ==")
        if not rules.allows_instagram():
            print("  skipped: campaign does not pay for Instagram posts")
            continue
        if campaign_ended(camp):
            print(f"  skipped: campaign ended {camp.get('ends')}")
            continue
        if campaign_paused(camp["name"]):
            print(f"  skipped: paused on Content Rewards ({_status().get(camp['name'], {}).get('note', '')})")
            continue
        if not can_make_here(cfg, camp):
            print("  skipped:", camp.get("source_hold") or "Missing YouTube access")
            continue
        if cfg.get("_only_camp") and camp["name"] != cfg["_only_camp"]:
            continue
        need = targets.get(camp["name"], {}).get("need", 0) - made_for.get(camp["name"], 0)
        if need <= 0:
            if not quiet:
                print("  enough clips stored for its remaining slots")
            continue
        quota = min(need, share) if share else need
        cfg["_camp_quota"], cfg["_camp_made"] = quota, 0
        try:
            _stock_campaign(cfg, db, camp, rules)
        except CampaignStocked:
            print(f"  stocked {cfg['_camp_made']} new clip(s)")
        finally:
            made_for[camp["name"]] = made_for.get(camp["name"], 0) + cfg["_camp_made"]


def _stock_campaign(cfg, db, camp, rules) -> None:
    if True:
        game = rules.games[0] if rules.games else None
        for src in camp.get("sources") or []:
            window = src if isinstance(src, dict) else None
            if window:
                src = window["url"]
            try:
                urls = [src] if window else sources.list_videos(src, camp.get("videos_per_source", cfg["videos_per_source"]))
            except Exception as e:
                print(f"  source failed {src}: {e}")
                continue
            if not window:
                print(f"  {len(urls)} stream(s) listed from {src}")
            infos = []
            for url in urls:
                if db.video_done(camp["name"], url, camp.get("clips_per_video", 2)):
                    print(f"  skip (already has {camp.get('clips_per_video', 2)} clips): {url}")
                    continue
                try:
                    infos.append(sources.video_info(url))
                except Exception as e:
                    print(f"  video info failed {url}: {e}")
            if creators.enabled(camp):
                # Rule 3: streams whose title names a well-known creator are clipped first (stable: newest first).
                infos.sort(key=lambda i: not creators.found(i.get("title", ""),
                                                            " ".join(c.get("title", "") for c in i.get("chapters") or [])))
            for info in infos:
                if sources.is_too_old(info, camp.get("max_video_age_days", cfg.get("max_video_age_days", 0))):
                    print(f"  skip (too old): {info.get('title','')[:60]}")
                    continue
                if camp.get("require_game_in_title") and game and not mentions_game(info, game):
                    continue
                camp_for_clip = dict(camp, caption_mention=window["mention"]) if window and window.get("mention") else camp
                clip_video(cfg, db, info, label=camp["name"], rules=rules, game=game, campaign=camp_for_clip,
                           per_video=camp.get("clips_per_video", 2), window=window)


# ---------------- posting & tracking ----------------

def post_ready(cfg, db: DB) -> None:
    if (cfg.get("publishing_paused") is not False or cfg.get("_publication_attempted")
            or (cloud.IS_CLOUD and os.environ.get("PUBLISHING_PAUSED") != "false")):
        print("Posting paused or already attempted")
        return
    if cfg.get("mode") != "auto":
        print("Dry run. No posting.")
        return
    if cloud.IS_CLOUD and not cfg.get("post_in_cloud", True) and not cfg.get("_local_submit"):
        marker = os.path.join(cloud.STATE_DIR, "cloud_posting.on")
        if not os.path.exists(marker):
            # Is Meta's API block over? If so, take posting back from the PC automatically.
            try:
                token = cloud.instagram_token()
                igapi.me(token)
                open(marker, "w").write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
                print("\nInstagram API works again -> cloud posting resumed (the PC will stop posting by itself)")
            except Exception as e:
                print(f"\nInstagram API still blocked ({str(e)[:90]}); the PC keeps posting for now")
                return
    # Only new publication attempts set this flag. Historical posts are never replayed.
    pending = db.con.execute("SELECT id FROM clips WHERE submission_pending=1 LIMIT 1").fetchone()
    if pending:
        cfg.setdefault("_alerts", []).append(f"Unresolved submission for clip {pending[0]}. Posting suspended.")
        return
    reviews = cfg.get("reviewed_clips") or {}
    if cloud.IS_CLOUD:
        # Never take authorization evidence from public repo config or comments.
        private = json.loads(os.environ.get("CLIP_REVIEW_JSON") or "{}")
        reviews = private.get("reviewed_clips") or {}
        cfg["verified_audience"] = private.get("verified_audience")
        if not reviews:
            print("Private clip approval missing. No publication.")
            return
    posted = 0
    all_camps = {}
    for path in glob.glob(os.path.join(ROOT, "campaigns", "*.yaml")):  # include inactive/ended ones for lookup
        with open(path, encoding="utf-8") as f:
            c = yaml.safe_load(f) or {}
        if c.get("name"):
            all_camps[c["name"]] = c
    while posted < cfg["max_posts_per_run"]:
        queue = []
        for clip_id, campaign, path, caption in db.ready():
            if campaign not in all_camps or not all_camps[campaign].get("active"):
                continue
            if campaign_ended(all_camps[campaign]):
                db.mark(clip_id, "expired")  # campaign over or switched off: posting would earn nothing
                if path.startswith("release:") and cloud.IS_CLOUD:
                    cloud.delete_clip(path[8:])
                continue
            if campaign_paused(campaign):
                continue  # paused on Content Rewards (e.g. out of budget): keep the clip for when it resumes
            if all_camps[campaign].get("source_hold"):
                continue
            if str(clip_id) in reviews and reviews[str(clip_id)].get("expires",0)>time.time():
                queue.append((clip_id, campaign, path, caption))
        if not queue:
            print("No reviewed reels in the live queue.")
            break
        # Rotate: the campaign that posted least recently goes next; Creative Commons (unpaid) clips last.
        last = db.last_post_by_campaign()
        queue.sort(key=lambda r: (r[1].startswith("CC - "), last.get(r[1], 0)))
        force = os.environ.get("POST_NOW", "").strip().lower()
        if force:
            forced = [r for r in queue if force in r[1].lower()]
            if not forced:
                print(f"no ready clip for '{force}' yet")
                break
            queue = forced
        clip_id, campaign, path, caption = queue[0]
        window = cfg.get("posting_hours_ist")  # e.g. [18, 8] = 6 PM to 8 AM India time (US daytime)
        if window and not force:
            h = time.gmtime(time.time() + cfg.get("utc_offset_hours", 5.5) * 3600).tm_hour
            a, b = window
            inside = (a <= h < b) if a < b else (h >= a or h < b)
            if not inside:
                print(f"outside the posting hours ({a}:00-{b}:00 India time, US daytime); clips wait")
                break
        if db.posts_today(cfg.get("utc_offset_hours", 5.5)) >= cfg["max_posts_per_day"]:
            print(f"daily post limit reached ({cfg['max_posts_per_day']} today; resets at midnight India time)")
            break
        wait = cfg["min_minutes_between_posts"] * 60 - (time.time() - db.last_post_time())
        if force:
            wait = 0  # one-off "post now" request
            os.environ["POST_NOW"] = ""  # only once per run
        if wait > 0:
            print(f"next post allowed in {wait/60:.0f} min ({len(queue)} clip(s) waiting)")
            break
        if path.startswith("release:"):
            path = cloud.fetch_clip(path[8:], os.path.join(ROOT, "output", "_posting"))
        if not os.path.exists(path):
            db.mark(clip_id, "error")
            continue
        camp = all_camps[campaign]
        cfg["_publication_attempted"] = True
        if not cfg.get("auto_submit") or cfg.get("poster") != "api" or not cloud.IS_CLOUD or cfg.get("_local_submit"):
            raise submitter.Blocked("Verified submission requires cloud mode with auto_submit")
        row = db.con.execute('SELECT video_url,start,"end",caption FROM clips WHERE id=?', (clip_id,)).fetchone()
        proof = reviews.get(str(clip_id))
        window_seconds = review.validate(camp, cfg, row, path, proof)
        clearance.editorial(camp, cfg, row, path, proof)
        conflict = db.con.execute("""SELECT 1 FROM clips WHERE id<>? AND
            (posted IS NOT NULL OR status='publishing') AND
            ((video_url=? AND start<? AND "end">?) OR caption=?) LIMIT 1""",
            (clip_id,row[0],row[2],row[1],row[3])).fetchone()
        if conflict:
            raise submitter.Blocked("Overlapping footage or duplicate caption")
        sf = cloud.rewards_storage_state_path()
        if not sf:
            raise submitter.Blocked("Missing Content Rewards session")
        try:
            target = camp["campaign_url"]
            if clearance.snapshot(camp, sf) != proof["live_brief_sha256"]:
                raise submitter.Blocked("Brief changed. Review again before publishing")
            state = submitter.campaign_states([target], sf)[target]
            if state["live"] is not True:
                raise submitter.Blocked(state["note"])
            cloud.save_rewards_storage_state(sf)
        finally:
            if os.path.exists(sf):
                os.remove(sf)
        print(f"posting clip {clip_id} ({campaign})")
        try:
            token = cloud.instagram_token() if cloud.IS_CLOUD else os.environ.get("IG_TOKEN")
            if not token:
                raise RuntimeError("No Instagram API token (IG_TOKEN secret) available")
            stored = db.con.execute("SELECT path FROM clips WHERE id=?", (clip_id,)).fetchone()[0]
            account = igapi.me(token).get("username", "")
            if account.lower() != cfg["instagram_username"].lower():
                raise submitter.Blocked("Instagram account mismatch")
            if proof["expires"] <= time.time():
                raise submitter.Blocked("Expired review")
            db.begin_publication(clip_id)
            deadline = time.time() + window_seconds
            url = igapi.post_reel(path, caption, token)
            db.mark(clip_id, "posted", url)
            posted += 1
            print(f"  posted {url or '(set instagram_username in config.yaml to capture links)'}")
            state_file = None
            try:
                state_file = cloud.rewards_storage_state_path()
                if not state_file:
                    raise submitter.Blocked("Missing Content Rewards session")
                submitter.submit(os.path.join(ROOT, cfg["browser_profile_dir"]), True,
                                 target, url, storage_state=state_file, deadline=deadline)
            except Exception as e:
                reason = str(e) if isinstance(e, submitter.Blocked) else type(e).__name__
                db.mark_submitted(clip_id, reason)
                cfg.setdefault("_alerts", []).append(f"Submission unconfirmed for {url}: {reason}")
                return
            finally:
                if state_file and os.path.exists(state_file):
                    os.remove(state_file)
            db.mark_submitted(clip_id)
            print("  Content Rewards confirmed submission")
            stored = db.con.execute("SELECT path FROM clips WHERE id=?", (clip_id,)).fetchone()[0]
            if stored.startswith("release:"):
                cloud.delete_clip(stored[8:])
            return
        except Exception as e:
            print(f"  post failed: {e}")
            cfg.setdefault("_alerts", []).append(f"post failed: {e}")
            traceback.print_exc()
            break  # stop on failure; don't hammer Instagram


def update_views(cfg, db: DB) -> None:
    if cfg.get("poster") == "api":
        token = cloud.instagram_token() if cloud.IS_CLOUD else os.environ.get("IG_TOKEN")
        try:
            counts = igapi.recent_media_views(token) if token else {}
        except Exception as e:
            print(f"  [views] Instagram insights failed: {e}")
            counts = {}
        # Content Rewards' own counts are what campaigns pay on (and need no extra Instagram permission).
        sf = cloud.rewards_storage_state_path() if cloud.IS_CLOUD else None
        if sf:
            try:
                cr = submitter.submission_views(sf)
                cloud.save_rewards_storage_state(sf)
                print(f"  [views] Content Rewards: view counts for {len(cr)} submitted reel(s)")
                counts.update(cr)
            except Exception as e:
                print(f"  [views] Content Rewards view counts failed: {e}")
            finally:
                if os.path.exists(sf):
                    os.remove(sf)
    else:
        user = cfg.get("instagram_username")
        if not user:
            print("Set instagram_username in config.yaml first.")
            return
        counts = poster.fetch_reel_views(os.path.join(ROOT, cfg["browser_profile_dir"]), cfg.get("headless", False), user)

    def key(u: str) -> str:  # match /noirplayxd/reel/ID and /reel/ID forms
        m = re.search(r"/reel/([^/?]+)", u or "")
        return m.group(1) if m else (u or "").rstrip("/")
    counts = {key(u): v for u, v in counts.items()}
    for clip_id, campaign, url, min_views in db.posted_with_urls():
        v = counts.get(key(url))
        if v is not None:
            db.set_views(clip_id, v)
    payout_status(db)


def payout_status(db: DB) -> None:
    print("\nPosted reels vs. campaign payout thresholds:")
    for camp, title, url, views, min_views in db.payout_table():
        if camp.startswith("CC - "):
            state = "no campaign (Creative Commons)"
        elif views is None:
            state = "views not checked yet"
        elif views >= (min_views or 0):
            state = "THRESHOLD MET - submit/claim on the campaign platform"
        else:
            state = f"{(min_views or 0) - views} more views needed"
        print(f"  {camp} | {str(title)[:40]} | {views if views is not None else '?'} / {min_views or 0} views | {state} | {url}")


def report(db: DB) -> None:
    rows = db.all()
    for cid, camp, title, s, e, status, probs, url, path, views, min_views in rows:
        print(f"#{cid} [{status}] {camp} | {str(title)[:50]} {s:.0f}-{e:.0f}s"
              + (f" | {url}" if url else "") + (f" | views {views}/{min_views or 0}" if views is not None else "")
              + (f" | {probs}" if probs else ""))
    with open(os.path.join(ROOT, "submissions.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["campaign", "source_title", "start", "end", "instagram_url", "views", "views_needed", "threshold_met"])
        for cid, camp, title, s, e, status, probs, url, path, views, min_views in rows:
            if status == "posted":
                met = views is not None and views >= (min_views or 0)
                w.writerow([camp, title, round(s), round(e), url or "", views if views is not None else "",
                            min_views or 0, "yes" if met else "no"])
    print("\nsubmissions.csv written.")


def apply_pc_posts(db: DB, state_dir: str) -> int:
    """Merge reels posted from the PC (pc_posts.jsonl, written by `run.py pc-post`) into the database."""
    path = os.path.join(state_dir, "pc_posts.jsonl")
    if not os.path.exists(path):
        return 0
    n = 0
    for line in open(path, encoding="utf-8"):
        try:
            r = json.loads(line)
        except Exception:
            continue
        row = db.con.execute("SELECT status FROM clips WHERE id=?", (r["clip_id"],)).fetchone()
        if row and row[0] != "posted":
            db.con.execute("UPDATE clips SET status='posted', post_url=?, posted=?, submitted=?, submit_error=? "
                           "WHERE id=?", (r.get("post_url"), r["posted"], r.get("submitted"), r.get("submit_error"),
                                          r["clip_id"]))
            n += 1
    db.con.commit()
    if n:
        print(f"merged {n} reel(s) posted from the PC")
    return n


PC_CLIP_FIELDS = ("campaign", "video_url", "video_title", "start", "end", "path", "caption", "status", "problems",
                  "min_views", "style", "created")


def apply_pc_clips(db: DB, state_dir: str) -> int:
    """Add clips made on the PC (pc_clips.jsonl, written by `run.py pc-clip`) to the database. Rows already
    known (same campaign + video + start) are left alone, so a posted clip is never reset to ready."""
    path = os.path.join(state_dir, "pc_clips.jsonl")
    if not os.path.exists(path):
        return 0
    n = 0
    for line in open(path, encoding="utf-8"):
        try:
            r = json.loads(line)
        except Exception:
            continue
        if db.con.execute("SELECT 1 FROM clips WHERE campaign=? AND video_url=? AND start=?",
                          (r.get("campaign"), r.get("video_url"), r.get("start"))).fetchone():
            continue
        db.add(**{k: r[k] for k in PC_CLIP_FIELDS if k in r})
        n += 1
    if n:
        print(f"added {n} clip(s) made on the PC")
    return n


def _state_clone(st: str):
    """Fresh copy of the cloud's state branch in `st`; returns a git helper for it."""
    import subprocess
    os.environ["PATH"] = r"C:\Program Files\GitHub CLI" + os.pathsep + os.environ.get("PATH", "")
    repo = "https://github.com/trpzz5/clip-automation.git"
    git = lambda *a: subprocess.run(["git", "-C", st, *a], capture_output=True, text=True)
    if not os.path.exists(os.path.join(st, ".git")):
        subprocess.run(["git", "clone", "-q", "--branch", "state", repo, st], check=True)
    git("fetch", "-q", "origin", "state")
    git("reset", "-q", "--hard", "origin/state")
    return git


def pc_clip(cfg, max_new: int = 8) -> None:
    """Make clips on this PC for campaigns marked `youtube_only` (manual fallback when the cloud has no YT_COOKIES),
    upload them to the cloud's clip storage and record them in the state branch. The cloud posts them."""
    import shutil
    import tempfile
    st = os.path.join(ROOT, "state_pc")
    git = _state_clone(st)
    tmpdb = os.path.join(tempfile.mkdtemp(), "state.db")
    shutil.copy2(os.path.join(st, "state.db"), tmpdb)
    db = DB(tmpdb)
    apply_pc_posts(db, st)
    apply_pc_clips(db, st)
    known = {r[0] for r in db.con.execute("SELECT id FROM clips")}
    camps = [c for c in load_campaigns(cfg) if c.get("youtube_only")]
    if not camps:
        print("no active campaign is marked youtube_only; nothing to do")
        return
    cloud.STATE_DIR = ""
    pcfg = dict(cfg, max_new_clips_per_run=max_new, max_minutes_making=cfg.get("pc_clip_minutes", 90),
                ready_stock=None, _pc_clip=True, _made=0, _t0=time.time())
    cloud.IS_CLOUD = True   # store finished clips in the release, exactly like a cloud run
    try:
        for c in camps:
            print(f"\n== making clips on the PC for {c['name']} ==")
            pcfg["_only_camp"] = c["name"]
            try:
                _campaign_mode(pcfg, db)
            except StopMaking:
                print("  limit for this run reached; the rest next run")
    finally:
        cloud.IS_CLOUD = False
    cols = ", ".join(f'"{k}"' for k in PC_CLIP_FIELDS)
    new = []
    for r in db.con.execute(f"SELECT id, {cols} FROM clips").fetchall():
        row = dict(zip(PC_CLIP_FIELDS, r[1:]))
        if r[0] not in known and row["status"] in ("ready", "rejected"):
            new.append(row)
    if not new:
        print("\nno new clips this run")
        return
    for _ in range(5):
        with open(os.path.join(st, "pc_clips.jsonl"), "a", encoding="utf-8") as f:
            for r in new:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        git("add", "pc_clips.jsonl")
        git("-c", "user.name=clip-bot-pc", "-c", "user.email=clip-bot@users.noreply.github.com",
            "commit", "-q", "-m", f"clips made on PC: {len(new)}")
        if git("pull", "-q", "--rebase", "origin", "state").returncode == 0 and \
           git("push", "-q", "origin", "HEAD:state").returncode == 0:
            ready = sum(1 for r in new if r["status"] == "ready")
            print(f"\nrecorded {len(new)} PC clip(s) ({ready} ready to post) in the cloud state")
            return
        git("rebase", "--abort")
        _state_clone(st)
        time.sleep(10)
    raise RuntimeError("could not save the PC clips to the cloud state after several tries")


def pc_post(cfg, catchup_gap_min: float | None = None, max_posts: int = 1) -> None:
    """Post stored cloud clips from this PC (browser upload) when the cloud can't post, and record them in the
    state branch so the cloud knows. Never changes state.db itself, so it can't clash with cloud runs."""
    import shutil
    import subprocess
    import tempfile
    os.environ["PATH"] = r"C:\Program Files\GitHub CLI" + os.pathsep + os.environ.get("PATH", "")
    st = os.path.join(ROOT, "state_pc")
    repo = "https://github.com/trpzz5/clip-automation.git"
    git = lambda *a: subprocess.run(["git", "-C", st, *a], capture_output=True, text=True)
    if not os.path.exists(os.path.join(st, ".git")):
        subprocess.run(["git", "clone", "-q", "--branch", "state", repo, st], check=True)
    git("fetch", "-q", "origin", "state")
    git("reset", "-q", "--hard", "origin/state")
    if os.path.exists(os.path.join(st, "cloud_posting.on")):
        print("The cloud can post again (Meta's block is over). Turning off PC posting.")
        subprocess.run(["schtasks", "/Change", "/TN", "ClipAutomation-PCPost", "/DISABLE"], capture_output=True)
        return
    tmpdb = os.path.join(tempfile.mkdtemp(), "state.db")
    shutil.copy2(os.path.join(st, "state.db"), tmpdb)
    db = DB(tmpdb)
    apply_pc_posts(db, st)
    pcfg = dict(cfg, mode="auto", poster="browser", headless=False, max_posts_per_run=1, _local_submit=True)
    if catchup_gap_min is not None:
        pcfg["min_minutes_between_posts"] = catchup_gap_min
    import time as _t
    for i in range(max_posts):
        before = {r[0] for r in db.con.execute("SELECT id FROM clips WHERE status='posted'")}
        os.environ["GITHUB_REPOSITORY"] = ""  # browser upload uses the local file, not a public URL
        cloud.IS_CLOUD = True                 # fetch clips from release storage, delete after posting
        try:
            post_ready(pcfg, db)
        finally:
            cloud.IS_CLOUD = False
        new = db.con.execute("SELECT id, post_url, posted, submitted, submit_error FROM clips WHERE status='posted'"
                             ).fetchall()
        new = [r for r in new if r[0] not in before]
        if not new:
            break
        with open(os.path.join(st, "pc_posts.jsonl"), "a", encoding="utf-8") as f:
            for cid, url, posted, sub, err in new:
                f.write(json.dumps({"clip_id": cid, "post_url": url, "posted": posted, "submitted": sub,
                                    "submit_error": err}) + "\n")
        git("add", "pc_posts.jsonl")
        git("-c", "user.name=clip-bot-pc", "-c", "user.email=clip-bot@users.noreply.github.com",
            "commit", "-q", "-m", f"posted from PC: clip {', '.join(str(r[0]) for r in new)}")
        for _ in range(5):
            if git("pull", "-q", "--rebase", "origin", "state").returncode == 0 and \
               git("push", "-q", "origin", "HEAD:state").returncode == 0:
                break
            _t.sleep(10)
        print(f"recorded {len(new)} PC post(s) in the cloud state")
        if i + 1 < max_posts:
            wait = (catchup_gap_min or cfg["min_minutes_between_posts"]) * 60
            print(f"waiting {wait/60:.0f} min before the next catch-up post")
            _t.sleep(wait)


def replace_old_stock(cfg, db: DB) -> None:
    """One-time cleanup: drop stored clips made before `replace_stock_before` (picked the old, evenly spaced way)
    so the smart picker refills the stock with best moments. Safe to run repeatedly."""
    style = cfg.get("style_label") or cfg.get("reel_style", "standout")
    if cfg.get("replace_other_styles", True):
        # Any stored clip not made in the current reel style is replaced (labelled per clip, so it's exact).
        old = db.con.execute("SELECT id, path FROM clips WHERE status='ready' AND coalesce(style,'') != ?",
                             (style,)).fetchall()
    else:
        cutoff = cfg.get("replace_stock_before")
        if not cutoff:
            return
        import datetime as _dt
        ts = _dt.datetime.fromisoformat(str(cutoff).replace("Z", "+00:00")).timestamp()
        old = db.con.execute("SELECT id, path FROM clips WHERE status='ready' AND created < ?", (ts,)).fetchall()
    if not old:
        return
    print(f"\nreplacing {len(old)} stored clip(s) made in an older style with '{style}' reels")
    for cid, path in old:
        if path.startswith("release:") and cloud.IS_CLOUD:
            cloud.delete_clip(path[8:])
        db.con.execute("UPDATE clips SET status='replaced' WHERE id=?", (cid,))
    db.con.commit()


def daily_report(cfg, db: DB) -> None:
    """Once a day (first cloud run after 9 AM India time) post a plain-language report as a comment on the
    "📊 Daily clip report" GitHub issue, so the owner sees it in the GitHub app."""
    import subprocess
    if not cloud.IS_CLOUD or (time.gmtime().tm_hour * 60 + time.gmtime().tm_min < 210 and not cfg.get("_digest")):
        return
    marker = os.path.join(cloud.STATE_DIR, "last_report.txt")
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if not cfg.get("_digest") and os.path.exists(marker) and open(marker).read().strip() == today:
        return
    since = time.time() - 86400
    rows = db.con.execute("SELECT campaign, post_url, views, submitted, submit_error FROM clips "
                          "WHERE status='posted' AND posted>=?", (since,)).fetchall()
    st = _status()
    lines = [f"## 📊 Last 24 hours ({time.strftime('%d %b', time.gmtime())})", ""]
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER")
    if owner:
        lines.append(f"@{owner} · Daily campaign update")
    issues = subprocess.run(["gh", "issue", "list", "--state", "open", "--label", "campaign",
                             "--limit", "100", "--json", "number,title"], capture_output=True, text=True, check=True)
    # A newly created issue may not be indexed by GitHub search yet.
    by_number = {i["number"]: i for i in json.loads(issues.stdout) + cfg.get("_created_issues", [])}
    waiting = sorted(by_number.values(), key=lambda i: i["number"], reverse=True)
    paused = cfg.get("publishing_paused",True) or os.environ.get("PUBLISHING_PAUSED")!="false"
    lines.append("**Publishing paused.** Monitoring continues." if paused else "**Private per-reel clearance required.**")
    lines.append("Stored files are drafts. Check disclosure, rights, originality, audience and draft approval before use.")
    lines += ["", "### Awaiting your decision", "Reply `approve` or `skip` on the individual campaign issue."]
    lines.extend(f"- #{i['number']} {i['title'].replace('@','')}" for i in waiting)
    if not waiting:
        lines.append("No open campaign invitations.")
    lines += ["", "### Publishing"]
    if not os.environ.get("CLIP_REVIEW_JSON"):
        lines.append("No clips cleared for publishing. Stored clips still require eligibility checks.")
    if not cfg.get("verified_audience") and not os.environ.get("CLIP_REVIEW_JSON"):
        lines.append("Country distribution unverified. Campaigns requiring audience evidence are blocked.")
    lines.append(f"**Reels posted:** {len(rows)} (limit {cfg['max_posts_per_day']} a day)")
    per: dict[str, list] = {}
    for r in rows:
        per.setdefault(r[0], []).append(r)
    for camp, rs in sorted(per.items()):
        sub = sum(1 for r in rs if r[3] and not r[4])
        lines.append(f"- {camp}: {len(rs)} posted, {sub} submitted to the campaign"
                     + (f" ⚠️ {len(rs) - sub} not submitted" if sub < len(rs) else ""))
    lines += ["", "**Views so far (all reels):**"]
    vrows = db.con.execute("SELECT campaign, count(*), sum(views), max(views), sum(views IS NOT NULL) FROM clips "
                           "WHERE status='posted' GROUP BY campaign").fetchall()
    if not any(v[4] for v in vrows):
        lines.append("- no view counts yet (read from Content Rewards 4x a day)")
    for camp, n, total, best, known in vrows:
        if known:
            lines.append(f"- {camp}: {total or 0:,} recorded views ({known}/{n} reels measured) (best reel {best or 0:,})")
    lines += ["", "**Campaigns:**"]
    for c in load_campaigns(cfg):
        s = st.get(c["name"], {})
        if campaign_ended(c):
            word = f"ended {c.get('ends')}"
        elif s.get("live") is None:
            word = "⚠️ unknown — posting blocked"
        elif s.get("live") is False:
            word = f"⏸️ paused on Content Rewards ({s.get('note', '')}) - not posting it until it's live again"
        elif c.get("source_hold"):
            word = "Held — " + c["source_hold"]
        elif not can_make_here(cfg, c):
            word = "⏸️ needs YouTube access (YT_COOKIES secret) to make clips"
        else:
            word = ("Form open — preparation only, editorial approval required" if review.automated_window(c)
                    else "Form available — clip review required")
        ready = sum(1 for r in db.ready() if r[1] == c["name"])
        lines.append(f"- {c['name']}: {word} · {ready} stored")
    lines += ["", "_Joining a campaign never authorizes publication. Review held clips privately._"]
    body = "\n".join(lines)
    gh = lambda *a: subprocess.run(["gh", *a], capture_output=True, text=True)
    num = gh("issue", "list", "--label", "report", "--state", "open", "--json", "number", "--jq", ".[0].number"
             ).stdout.strip()
    path = os.path.join(cloud.STATE_DIR, "report.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    if not num:
        gh("label", "create", "report", "--color", "0E8A16", "--description", "Daily clip report", "--force")
        r = gh("issue", "create", "--title", "📊 Daily clip report", "--label", "report", "--body-file", path)
    else:
        gh("issue", "edit", num, "--body-file", path)
        r = gh("issue", "comment", num, "--body-file", path)
    if r.returncode == 0:
        open(marker, "w").write(today)
        print("daily report posted")
    else:
        raise RuntimeError("GitHub daily report failed")


def catch_missed_replies() -> None:
    """Safety net: if the owner's approve/skip reply on a campaign issue never got handled (GitHub cancelled the
    campaign-reply run - this happened to #7-#9 on 2026-12-02), handle it here. Only replies older than 30 min
    with no later answer, so it never races the normal campaign-reply workflow."""
    import datetime as _dt
    import subprocess
    if not cloud.IS_CLOUD:
        return
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
    r = subprocess.run(["gh", "issue", "list", "--label", "campaign", "--state", "open", "--limit", "50",
                        "--json", "number,comments"], capture_output=True, text=True)
    try:
        issues = json.loads(r.stdout or "[]")
    except Exception:
        return
    for iss in issues:
        reply, answered = None, False
        for c in iss.get("comments") or []:
            who = (c.get("author") or {}).get("login", "")
            if who == owner and re.match(r"\s*(approve|skip)", c.get("body") or "", re.I):
                reply, answered = c, False
            elif reply is not None and who != owner:
                answered = True
        if reply is None or answered:
            continue
        ts = _dt.datetime.fromisoformat(reply["createdAt"].replace("Z", "+00:00")).timestamp()
        if time.time() - ts < 1800:
            continue
        print(f"\nhandling a reply that was never processed: issue #{iss['number']} ({reply['body'].strip()[:20]})")
        try:
            campaign_reply(iss["number"], reply["body"])
        except Exception as e:
            print(f"  could not handle it: {e}")


def daily_find(cfg) -> None:
    """Once a day (first cloud run after 03:30 UTC / 9 AM India), check Content Rewards for new campaigns."""
    if not cloud.IS_CLOUD or (time.gmtime().tm_hour * 60 + time.gmtime().tm_min < 210 and not cfg.get("_digest")):
        return
    marker = os.path.join(cloud.STATE_DIR, "last_find.txt")
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if not cfg.get("_digest") and os.path.exists(marker) and open(marker).read().strip() == today:
        return
    print("\n== daily campaign finder ==")
    try:
        sf = cloud.rewards_storage_state_path()
        cfg["_created_issues"] = finder.scan(ROOT, cloud.STATE_DIR, sf)
        if sf:
            cloud.save_rewards_storage_state(sf)
            os.remove(sf)
        open(marker, "w").write(today)
    except Exception as e:
        cfg.setdefault("_alerts", []).append(f"Campaign discovery failed: {type(e).__name__}")


def campaign_reply(issue: int, body: str) -> None:
    """Handle 'approve' / 'skip' on a campaign issue (runs in the approve workflow)."""
    import subprocess
    gh = lambda *a, **k: subprocess.run(["gh", *a], capture_output=True, text=True, **k)
    words = body.strip().lower()
    if words not in {"approve", "skip"}:
        return
    issue_text = gh("issue", "view", str(issue), "--json", "body", "--jq", ".body").stdout
    if "test-notification" in issue_text:
        if words.startswith("approve") or words.startswith("skip"):
            what = "approve" if words.startswith("approve") else "skip"
            gh("issue", "close", str(issue), "--comment",
               f"✅ Test worked! I received your `{what}` reply. On a real campaign, `approve` would now join it and "
               "start clip → post → submit; `skip` would ignore it. Nothing was joined — this was only a test.")
        return
    m = re.search(r"campaign-id:([0-9a-f-]{36})", issue_text)
    if not m:
        print("not a campaign issue")
        return
    cid = m.group(1)
    if cid in finder.known_campaign_urls(ROOT):
        print("Campaign already configured")
        return
    if words.startswith("skip"):
        gh("issue", "close", str(issue), "--comment", "Skipped 👍 I won't join this one.")
        return
    if not words.startswith("approve"):
        return
    gh("issue", "comment", str(issue), "--body", "On it ⏳ joining the campaign and reading its full rules…")
    sf = cloud.rewards_storage_state_path()
    try:
        if not sf:
            raise RuntimeError("no Content Rewards login available (CR_STATE)")
        res = finder.approve(ROOT, cid, sf, issue=issue)
    except Exception as e:
        gh("issue", "comment", str(issue), "--body", f"❌ Couldn't set it up: {e}\n\nReply `approve` to try again.")
        raise
    camp = res["camp"]
    rel = os.path.relpath(res["path"], ROOT).replace("\\", "/")
    subprocess.run(["git", "add", rel], cwd=ROOT, check=True)
    subprocess.run(["git", "-c", "user.name=clip-bot", "-c", "user.email=clip-bot@users.noreply.github.com",
                    "commit", "-q", "-m", f"Add campaign: {camp['name']} (approved in #{issue})"], cwd=ROOT, check=True)
    # Several approvals can finish at the same moment: retry the merge + push a few times.
    for attempt in range(6):
        pulled = subprocess.run(["git", "pull", "-q", "--rebase", "origin", "main"], cwd=ROOT).returncode == 0
        if pulled and subprocess.run(["git", "push", "-q", "origin", "HEAD:main"], cwd=ROOT).returncode == 0:
            break
        subprocess.run(["git", "rebase", "--abort"], cwd=ROOT, capture_output=True)
        time.sleep(5 + attempt * 5)
    else:
        raise RuntimeError("could not save the campaign file to GitHub after several tries")
    started = False
    if camp["active"]:
        # Start clip-making for it now instead of waiting for the next hourly run (makes clips, posts nothing).
        started = gh("workflow", "run", "clip.yml", "-f", "mode=dry_run").returncode == 0
    r = camp["rules"]
    when = "preparation requested; publishing requires verified campaign and clip criteria" if started else \
        "preparation pending eligibility checks. No publication authorized"
    msg = [
        f"✅ {'Already joined' if res['joined_before'] else 'Joined'} **{camp['name']}** and set it up (`{rel}`).", "",
        f"- **Status:** {('ACTIVE — ' + when) if camp['active'] else 'saved but NOT active (see warnings)'}",
        f"- **Sources:** {len(camp['sources'])} ({', '.join(camp['sources'][:3])}{'…' if len(camp['sources']) > 3 else ''})",
        f"- **Clip length:** {r['min_seconds']}–{r['max_seconds']} s",
        f"- **Required hashtags:** {' '.join(r['required_hashtags']) or 'none found'}",
        f"- **Must mention:** {', '.join(r.get('caption_must_include_any', []) + r['required_mentions']) or 'none found'}",
        f"- **Ends:** {camp.get('ends', 'not stated')}",
        f"- **Rules documents read:** {len(res['rules_docs'])}",
    ]
    if res["warnings"]:
        msg += ["", "⚠️ **Please check:**", *[f"- {w}" for w in res["warnings"]]]
    msg += ["", "Reply here if something needs changing, or edit the file on GitHub."]
    gh("issue", "close", str(issue), "--comment", "\n".join(msg))


def main():
    args = sys.argv[1:]
    cmd = args[0] if args else "help"
    cfg = load_cfg()
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    db = DB(os.path.join(cloud.STATE_DIR or ROOT, "state.db"))
    if cmd == "review" and len(args) == 4:
        # Print a review template only. Never authorize publication here.
        cid, path = args[2:]
        row = db.con.execute('SELECT video_url,start,"end",caption FROM clips WHERE id=? AND status=\'ready\'',
                             (int(cid),)).fetchone()
        if not row:
            raise SystemExit("Ready clip not found")
        camp = next(c for c in load_campaigns(cfg) if c["name"] == args[1])
        camp.pop("_file")
        camp.pop("_rules")
        if not db.con.execute("SELECT 1 FROM clips WHERE id=? AND campaign=?", (cid, camp["name"])).fetchone():
            raise SystemExit("Wrong campaign")
        record = clearance.required_evidence(camp)
        record.update(source=row[0], source_start=row[1], source_end=row[2], creator="", expires=0,
                      minutes=0, criteria_verified=False,
                      fingerprint=review.fingerprint(camp, row, path, cfg["instagram_username"]))
        print(json.dumps({"reviewed_clips":{cid:record}}, indent=2))
        return
    if cmd == "brief-hash" and len(args)==2:
        camp = next(c for c in load_campaigns(cfg) if c["name"] == args[1])
        sf = cloud.rewards_storage_state_path() if cloud.IS_CLOUD else os.path.join(ROOT,"cr_state.json")
        if not sf or not os.path.isfile(sf):
            raise SystemExit("Private Content Rewards session required")
        print(clearance.snapshot(camp,sf))
        return
    if cmd == "forms":
        if cloud.IS_CLOUD:
            cloud._private_storage("probe.mp4")
            print("Draft storage verified")
            if cfg.get("publishing_paused") and os.environ.get("PUBLISHING_PAUSED")=="true":
                print("Both publishing pauses verified")
            elif cfg.get("publishing_paused") is False and os.environ.get("PUBLISHING_PAUSED") == "false":
                print("Both publishing switches enabled. Form inspection is read-only.")
                if not (json.loads(os.environ.get("CLIP_REVIEW_JSON") or "{}").get("reviewed_clips")):
                    print("No private reel approvals configured.")
            else:
                print("Publishing held by at least one pause control.")
            token = cloud.instagram_token()
            if not token or igapi.me(token)["username"].lower() != cfg["instagram_username"].lower():
                raise SystemExit("Instagram account not verified")
            print("Instagram account verified")
            try:
                metrics = igapi._call("GET", f"{igapi._graph(token)}/{igapi.API_VERSION}/{igapi.me(token)['user_id']}/insights",
                    {"metric": "reached_audience_demographics", "period": "lifetime",
                     "timeframe": "last_30_days", "breakdown": "country", "metric_type": "total_value",
                     "access_token": token})
                rows = metrics["data"][0]["total_value"]["breakdowns"][0]["results"]
                print("Audience country breakdown available for review" if rows else "No audience breakdown available")
            except Exception:
                print("Audience breakdown unavailable. Audience-gated campaigns remain blocked.")
        sf = cloud.rewards_storage_state_path()
        if not sf:
            raise SystemExit("Missing Content Rewards session")
        try:
            camps = [c for c in load_campaigns(cfg) if not campaign_ended(c) and c.get("campaign_url")]
            states = submitter.campaign_states([c["campaign_url"] for c in camps], sf)
            for c in camps:
                state = states[c["campaign_url"]]
                print(c["name"], state["live"], state["note"])
            if not any(r["live"] for r in states.values()):
                raise SystemExit("No usable submission forms")
        finally:
            os.remove(sf)
        return
    if cmd == "login":
        poster.login(os.path.join(ROOT, cfg["browser_profile_dir"]))
    elif cmd == "login-rewards":
        submitter.login(os.path.join(ROOT, cfg["browser_profile_dir"]), cfg.get("rewards_email"))
    elif cmd == "rules":
        for c in load_campaigns(cfg):
            print(c["name"], json.dumps(c["_rules"].to_dict(), indent=2))
    elif cmd == "game" and len(args) >= 2:
        want = int(args[2]) if len(args) > 2 else (cfg.get("game_mode") or {}).get("clips_per_request", 3)
        game_mode(cfg, db, args[1], want)
        post_ready(cfg, db)
    elif cmd == "run" and os.environ.get("CLIP_MODE") == "digest":
        cfg.update(_digest=True, _force_status=True, mode="dry_run")
        refresh_campaign_status(cfg, load_campaigns(cfg))
        daily_find(cfg)
        daily_report(cfg, db)
    elif cmd == "run" and os.environ.get("CLIP_MODE") == "find":
        sf = cloud.rewards_storage_state_path()
        finder.scan(ROOT, cloud.STATE_DIR, sf)
        if sf:
            cloud.save_rewards_storage_state(sf)
            os.remove(sf)
    elif cmd == "run" and os.environ.get("CLIP_MODE") == "check":
        # Cloud self-test: Instagram token + Content Rewards login, posts nothing.
        token = cloud.instagram_token()
        print("instagram:", igapi.me(token) if token else "NO TOKEN")
        if token:
            try:
                v = igapi.recent_media_views(token, limit=10)
                print("view counts from Instagram:", {k.rstrip('/').split('/')[-1]: n for k, n in v.items()})
            except Exception as e:
                print("view tracking failed:", e)
        sf = cloud.rewards_storage_state_path()
        print("content rewards session file:", bool(sf))
        if sf:
            submitter.check_session(sf)
            print("content rewards: signed in OK")
            try:
                v = submitter.submission_views(sf)
                print(f"content rewards view counts: {len(v)} reels, {sum(v.values()):,} views in total")
            except Exception as e:
                print(f"content rewards view counts failed: {e}")
            cloud.save_rewards_storage_state(sf)
            os.remove(sf)
    elif cmd == "pc-clip":  # manual fallback: make clips for youtube_only campaigns here, upload them for the cloud: pc-clip [max]
        pc_clip(cfg, int(args[1]) if len(args) > 1 else 8)
    elif cmd == "pc-post":  # post stored cloud clips from this PC: pc-post [count] [gap-minutes]
        n = int(args[1]) if len(args) > 1 else 1
        gap = float(args[2]) if len(args) > 2 else None
        pc_post(dict(cfg, _local_submit=True), catchup_gap_min=gap, max_posts=n)
    elif cmd == "run":
        if cloud.IS_CLOUD:
            apply_pc_posts(db, cloud.STATE_DIR)
            apply_pc_clips(db, cloud.STATE_DIR)
        if not cfg.get("publishing_paused", True):
            replace_old_stock(cfg, db)
        refresh_campaign_status(cfg, load_campaigns(cfg))   # skip campaigns that are paused / out of budget
        daily_find(cfg)
        try:
            daily_report(cfg, db)
        except Exception as e:
            cfg.setdefault("_alerts", []).append(f"Daily report failed: {type(e).__name__}")
        post_ready(cfg, db)      # post what's already waiting first (keeps the posting rhythm)
        if not cfg.get("publishing_paused", True) or cfg["mode"] == "dry_run":
            campaign_mode(cfg, db)
        post_ready(cfg, db)
        try:
            catch_missed_replies()
        except Exception as e:
            print(f"missed-reply check failed: {e}")
        if cloud.IS_CLOUD and time.gmtime().tm_hour % 6 == 0:  # refresh view counts 4x a day
            try:
                update_views(cfg, db)
            except Exception as e:
                print(f"views update failed: {e}")

    elif cmd == "find":  # look for new campaigns and open a GitHub issue for each good one
        sf = cloud.rewards_storage_state_path() if cloud.IS_CLOUD else None
        finder.scan(ROOT, cloud.STATE_DIR or ROOT, sf)
        if sf:
            cloud.save_rewards_storage_state(sf)
            os.remove(sf)
    elif cmd == "campaign-reply" and len(args) >= 2:  # owner replied on a campaign issue
        campaign_reply(int(args[1]), os.environ.get("COMMENT_BODY", ""))
    elif cmd == "export-session":  # save local Content Rewards login for the cloud (CR_STATE secret)
        out = args[1] if len(args) > 1 else os.path.join(ROOT, "cr_state.json")
        submitter.export_session(os.path.join(ROOT, cfg["browser_profile_dir"]), out)
        print(f"saved session to {out}")
    elif cmd == "post":
        post_ready(cfg, db)
    elif cmd == "views":
        update_views(cfg, db)
    elif cmd == "report":
        report(db)
    else:
        print(__doc__)
    if cfg.get("_alerts"):
        print("\nALERTS:\n  " + "\n  ".join(cfg["_alerts"]))
        sys.exit(2)  # makes the GitHub run fail -> GitHub emails you


if __name__ == "__main__":
    main()
