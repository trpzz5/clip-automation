"""Submit a posted reel to its Content Rewards campaign (campaigns may require it within 30 min of posting)."""
from __future__ import annotations

import os
import re
import time

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from .poster import _ctx

LOGIN_URL = "https://contentrewards.com/login"


def login(profile_dir: str, email: str | None) -> None:
    """One-time Content Rewards sign-in in the automation browser. You type the emailed code yourself."""
    with sync_playwright() as p:
        ctx = _ctx(p, profile_dir, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(LOGIN_URL)
        page.wait_for_timeout(3000)
        if email:
            try:
                page.locator("input[type=email], input[name=email], input[placeholder*='mail' i]").first.fill(email)
                page.get_by_role("button", name=re.compile("send code", re.I)).click()
                print(f"A 6-digit code was sent to {email}.")
            except Exception:
                print("Could not prefill the email; type it in the window.")
        print("Type the code in the browser window and click Verify.")
        print("When you see your Content Rewards home page, come back here and press Enter.")
        input()
        ctx.close()


def submit(profile_dir: str, headless: bool, campaign_url: str, reel_url: str, caption: str,
           debug_dir: str, storage_state: str | None = None) -> None:
    """Open the campaign, put the reel in the Submit form, tick the requirements box, submit. Raises on failure.
    storage_state: a saved login (cloud runs) instead of the local browser profile."""
    with sync_playwright() as p:
        if storage_state:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(storage_state=storage_state, viewport={"width": 1280, "height": 900})
        else:
            ctx = _ctx(p, profile_dir, headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(campaign_url, wait_until="domcontentloaded")
            page.wait_for_timeout(5000)
            if "/login" in page.url or page.get_by_role("button", name="Sign in").count():
                raise RuntimeError("Not signed in to Content Rewards. Run: python run.py login-rewards")
            page.get_by_role("button", name="Submit clip", exact=True).first.click()
            dlg = page.get_by_role("dialog", name="Submit clip")
            dlg.wait_for(timeout=15000)
            page.wait_for_timeout(2000)
            if dlg.get_by_text(re.compile("not linked", re.I)).count():
                raise RuntimeError("Instagram account not linked on Content Rewards (Settings > Accounts).")

            # Prefer the tile for this exact reel (matched by caption start); never pick other tiles.
            cb = dlg.locator("input[type=checkbox]").first
            if not cb.is_checked():
                cb.check(force=True)
            submit_btn = dlg.get_by_role("button", name="Submit clip", exact=True)

            def ready() -> bool:
                page.wait_for_timeout(800)
                return submit_btn.is_enabled()

            # The form usually pre-selects the newest reel. Only touch the tiles if nothing is selected yet,
            # and only ever this reel's tile (matched by caption start).
            if not ready():
                key = re.sub(r"\W+", "", caption.strip().splitlines()[0])[:25].lower()
                for tile in dlg.locator("button.clip-picker-tile").all():
                    if tile.get_attribute("aria-disabled") == "true":
                        continue
                    label = re.sub(r"\W+", "", tile.get_attribute("aria-label") or "").lower()
                    if key and label.startswith(key):
                        tile.click()
                        break
            if not ready() and reel_url:
                dlg.get_by_role("textbox", name="Clip link").fill(reel_url)
            if not ready():
                raise RuntimeError("Submit button stayed disabled (reel not selectable yet?)")
            submit_btn.click()
            # Success = a "Clip submitted" confirmation, or the dialog closing.
            page.wait_for_timeout(5000)
            if page.get_by_text(re.compile(r"clip (is )?submitted", re.I)).count():
                try:
                    page.get_by_role("button", name="Done").first.click(timeout=3000)
                except Exception:
                    pass
                return
            if dlg.count() and dlg.is_visible():
                err = dlg.inner_text()[:300].replace("\n", " ")
                raise RuntimeError(f"submission did not complete: {err}")
        except Exception:
            os.makedirs(debug_dir, exist_ok=True)
            shot = os.path.join(debug_dir, f"submit_fail_{int(time.time())}.png")
            try:
                page.screenshot(path=shot)
                print(f"  [submit] failure screenshot: {shot}")
            except Exception:
                pass
            raise
        finally:
            if storage_state:
                try:
                    ctx.storage_state(path=storage_state)  # keep the refreshed session
                except Exception:
                    pass
            ctx.close()


def export_session(profile_dir: str, out_path: str) -> None:
    """Save the local Content Rewards login so the cloud runner can reuse it."""
    with sync_playwright() as p:
        ctx = _ctx(p, profile_dir, headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://contentrewards.com/c/home", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        if "/login" in page.url:
            ctx.close()
            raise RuntimeError("Not signed in to Content Rewards locally. Run: python run.py login-rewards")
        ctx.storage_state(path=out_path)
        ctx.close()


_NOT_LIVE = re.compile(r"[^.\n]*\b(out of budget|paused|campaign (has )?ended|ended on|no longer accepting)\b[^.\n]*",
                       re.I)


def campaign_states(urls: list[str], storage_state: str) -> dict[str, dict]:
    """Read each campaign page: {url: {"live": True | False | None, "note": str}}.
    live=True: its Submit button works. live=False: the page says it is paused / out of budget / ended.
    None: couldn't tell (treated as live, so a page change never stops posting by mistake)."""
    out = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(storage_state=storage_state, viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        for url in urls:
            try:
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_timeout(5000)
                if "/login" in page.url:
                    out[url] = {"live": None, "note": "not signed in"}
                    continue
                btn = page.get_by_role("button", name="Submit clip", exact=True)
                if btn.count() and btn.first.is_enabled():
                    out[url] = {"live": True, "note": ""}
                    continue
                body = page.inner_text("body")
                # The most useful sentence first ("Out of budget since Dec 2.") over a bare "Paused" badge.
                m = (re.search(r"[^.\n]*\b(out of budget|ended on|no longer accepting)\b[^.\n]*", body, re.I)
                     or _NOT_LIVE.search(body))
                out[url] = {"live": False, "note": m.group(0).strip(" ·")[:160]} if m else \
                    {"live": None, "note": "submit button unavailable, reason not shown"}
            except Exception as e:
                out[url] = {"live": None, "note": f"check failed: {str(e)[:100]}"}
        try:
            ctx.storage_state(path=storage_state)
        except Exception:
            pass
        browser.close()
    return out


_CARD_JS = """els => els.map(a => {
  const card = a.closest('div.glass') || a.parentElement;
  const m = ((card && card.innerText) || '').match(/([\\d,]+)\\s+views/);
  return [a.href, m ? parseInt(m[1].replace(/,/g, ''), 10) : null];
})"""


def submission_views(storage_state: str, max_scrolls: int = 60) -> dict[str, int]:
    """{reel url: views} from Content Rewards' Submissions page - the view counts campaigns pay on.
    The list is virtualised (only visible cards exist), so it scrolls and collects as it goes."""
    out: dict[str, int] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(storage_state=storage_state, viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.goto("https://contentrewards.com/c/submissions", wait_until="domcontentloaded")
        page.wait_for_timeout(6000)
        if "/login" in page.url:
            browser.close()
            raise RuntimeError("Content Rewards session expired")
        still = 0
        page.mouse.move(760, 600)          # over the list, so the wheel scrolls it (not the side menu)
        for _ in range(max_scrolls):
            before = len(out)
            for href, views in page.eval_on_selector_all('a[href*="instagram.com/reel/"]', _CARD_JS):
                if views is not None:
                    out[href.rstrip("/")] = views
            still = still + 1 if len(out) == before else 0
            if still >= 4:
                break
            page.mouse.wheel(0, 1500)
            page.wait_for_timeout(700)
        try:
            ctx.storage_state(path=storage_state)
        except Exception:
            pass
        browser.close()
    return out


def check_session(storage_state: str) -> None:
    """Raise unless the saved Content Rewards login still works (cloud self-test)."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(storage_state=storage_state)
        page = ctx.new_page()
        page.goto("https://contentrewards.com/c/submissions", wait_until="domcontentloaded")
        page.wait_for_timeout(5000)
        ok = "/login" not in page.url
        ctx.storage_state(path=storage_state)
        browser.close()
        if not ok:
            raise RuntimeError("Content Rewards session expired - sign in again and re-save CR_STATE")
