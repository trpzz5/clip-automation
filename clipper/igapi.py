"""Post Reels with Meta's official Instagram API (Instagram Login flavour) - safe for servers.

Needs a long-lived Instagram user access token for a Creator/Business account with the
instagram_business_basic and instagram_business_content_publish permissions.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request

GRAPH_IG = "https://graph.instagram.com"     # tokens from Instagram Login (start with IG...)
GRAPH_FB = "https://graph.facebook.com"      # system-user / Facebook-login tokens (start with EAA...)
API_VERSION = os.environ.get("IG_API_VERSION", "v23.0")
IG_USER_ID = os.environ.get("IG_USER_ID", "17841458855107323")  # @noirplayxd


def _graph(token: str) -> str:
    return GRAPH_IG if token.startswith("IG") else GRAPH_FB


class IGError(RuntimeError):
    api_code = None


def _call(method: str, url: str, params: dict | None = None, data: bytes | None = None,
          headers: dict | None = None, timeout: int = 120) -> dict:
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode()
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        error = IGError(f"{method} {url.split('?')[0]} -> {e.code}: {body[:400]}")
        try:
            code = json.loads(body)["error"]["code"]
            if type(code) is int:
                error.api_code = code
        except (ValueError, KeyError, TypeError):
            pass
        raise error from None
    return json.loads(body) if body else {}


def check_insights_access(token, profile):
    """Keep the publishing credential unchanged when a separate Insights grant is used."""
    alternate = os.environ.get("IG_INSIGHTS_TOKEN")
    if alternate:
        try:
            target = me(alternate)
            if (str(target["user_id"]) != str(profile["user_id"]) or
                    target["username"].casefold() != profile["username"].casefold()):
                return "Separate Insights account mismatch. Audience verification blocked."
        except Exception:
            return "Separate Insights credential could not be verified."
        token = alternate
    result = audience_diagnostic(token, profile["user_id"])
    if result.startswith("Audience country data returned"):
        return result
    # Reach is not subject to the 100-follower demographics minimum. Never
    # derive country percentages from this check or write private figures to logs.
    try:
        reach = _call("GET", f"{_graph(token)}/{API_VERSION}/{profile['user_id']}/insights",
                      {"metric": "reach", "period": "day", "metric_type": "total_value",
                       "access_token": token})
        if any(m.get("name") == "reach" for m in reach.get("data", [])):
            return result + " Basic Insights access verified. Country data has separate eligibility limits."
    except IGError as exc:
        if exc.api_code == 10:
            scope = "instagram_business_manage_insights" if token.startswith("IG") else "instagram_manage_insights"
            return result + f" Reach also denied. Check {scope} and linked account permissions."
    except Exception:
        pass
    return result + " Basic Insights access unconfirmed."


def audience_diagnostic(token: str, user_id: str) -> str:
    """Report availability only. Public workflow logs must never contain audience data."""
    try:
        metrics = _call("GET", f"{_graph(token)}/{API_VERSION}/{user_id}/insights",
                        {"metric": "reached_audience_demographics", "period": "lifetime",
                         "timeframe": "this_month", "breakdown": "country",
                         "metric_type": "total_value", "access_token": token})
        for metric in metrics.get("data", []):
            for group in metric.get("total_value", {}).get("breakdowns", []):
                if group.get("dimension_keys") == ["country"] and group.get("results"):
                    return "Audience country data returned. Private review required."
        return "No country breakdown returned. Audience verification still required."
    except IGError as error:
        return f"Audience request rejected (Meta code {error.api_code or 'unknown'})."
    except Exception:
        return "Audience request failed or returned an unexpected format."


def me(token: str) -> dict:
    if token.startswith("IG"):
        return _call("GET", f"{GRAPH_IG}/{API_VERSION}/me", {"fields": "user_id,username", "access_token": token})
    d = _call("GET", f"{GRAPH_FB}/{API_VERSION}/{IG_USER_ID}", {"fields": "id,username", "access_token": token})
    return {"user_id": d["id"], "username": d.get("username")}


def refresh_token(token: str) -> str:
    """Extend a long-lived token by another 60 days (token must be at least 24h old)."""
    if not token.startswith("IG"):
        return token  # system-user tokens never expire
    d = _call("GET", f"{GRAPH_IG}/refresh_access_token", {"grant_type": "ig_refresh_token", "access_token": token})
    return d["access_token"]


def _wait_ready(container_id: str, token: str, timeout_s: int = 900) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        d = _call("GET", f"{_graph(token)}/{API_VERSION}/{container_id}",
                  {"fields": "status_code,status", "access_token": token})
        code = d.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise IGError(f"Instagram could not process the video: {d}")
        time.sleep(10)
    raise IGError("Instagram took too long to process the video")


def post_reel(video_path: str, caption: str, token: str, video_url: str | None = None,
              thumb_offset_ms: int | None = 1000) -> str:
    """Upload a vertical video as a Reel and publish it. Returns the reel permalink.
    thumb_offset_ms: the frame used as the cover - 1 s in = the peak moment (cold open) with the hook text on it,
    which is what shows on the profile grid and in shares."""
    user_id = me(token)["user_id"]
    base = {"media_type": "REELS", "caption": caption, "share_to_feed": "true", "access_token": token}
    if thumb_offset_ms is not None:
        base["thumb_offset"] = str(int(thumb_offset_ms))
    media_url = f"{_graph(token)}/{API_VERSION}/{user_id}/media"
    c = None
    if video_url:  # 1) Instagram downloads the clip from public storage itself (works reliably)
        try:
            c = _call("POST", media_url, {**base, "video_url": video_url})
            _wait_ready(c["id"], token)
        except IGError as e:
            print(f"  [ig] fetch-from-URL failed ({str(e)[:120]}); trying direct upload")
            c = None
    if c is None:  # 2) resumable upload: we send the bytes ourselves
        c = _call("POST", media_url, {**base, "upload_type": "resumable"})
        size = os.path.getsize(video_path)
        upload_uri = c.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{API_VERSION}/{c['id']}"
        with open(video_path, "rb") as f:
            data = f.read()
        _call("POST", upload_uri, data=data, timeout=600,
              headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size),
                       "Content-Type": "application/octet-stream"})
        _wait_ready(c["id"], token)
    pub = _call("POST", f"{_graph(token)}/{API_VERSION}/{user_id}/media_publish",
                {"creation_id": c["id"], "access_token": token})
    info = _call("GET", f"{_graph(token)}/{API_VERSION}/{pub['id']}", {"fields": "permalink", "access_token": token})
    if not info.get("permalink"):
        raise IGError(f"Published media {pub['id']} needs permalink reconciliation")
    return info["permalink"]


def recent_media_views(token: str, limit: int = 50) -> dict[str, int]:
    """{permalink: views} for recent posts, from Instagram's own insights."""
    user_id = me(token)["user_id"]
    d = _call("GET", f"{_graph(token)}/{API_VERSION}/{user_id}/media",
              {"fields": "id,permalink,media_product_type", "limit": limit, "access_token": token})
    out, errors = {}, []
    items = d.get("data", [])
    for m in items:
        for metric in ("views", "plays", "ig_reels_aggregated_all_plays_count"):
            try:
                ins = _call("GET", f"{_graph(token)}/{API_VERSION}/{m['id']}/insights", {"metric": metric, "access_token": token})
                val = ins["data"][0]["values"][0]["value"] if ins.get("data") else None
                if val is not None:
                    out[m["permalink"].rstrip("/")] = int(val)
                    break
            except Exception as e:
                errors.append(f"{metric}: {str(e)[:220]}")
                continue
    print(f"  [views] {len(items)} recent posts listed, views read for {len(out)}")
    if items and not out and errors:
        print(f"  [views] Instagram refused the view counts, first error: {errors[0]}")
    return out
