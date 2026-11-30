"""Post a Reel through instagram.com using a saved, logged-in browser profile."""
from __future__ import annotations

import os
import re
import time

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout


def _ctx(p, profile_dir: str, headless: bool):
    kw = dict(headless=headless, viewport={"width": 1280, "height": 900},
              args=["--disable-blink-features=AutomationControlled"])
    try:  # the installed Google Chrome (separate profile from your everyday one)
        return p.chromium.launch_persistent_context(profile_dir, channel="chrome", **kw)
    except Exception:
        return p.chromium.launch_persistent_context(profile_dir, **kw)


def login(profile_dir: str) -> None:
    """Open Instagram so the user can log in once; the session is kept in profile_dir."""
    with sync_playwright() as p:
        ctx = _ctx(p, profile_dir, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.instagram.com/accounts/login/")
        print("Log in to Instagram in the opened window (including any 2FA).")
        print("When your feed is showing, come back here and press Enter.")
        input()
        ctx.close()


def _click_text(page, *names, timeout=15000):
    """Click the first visible button/link whose accessible name matches one of names."""
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        for n in names:
            for loc in (page.get_by_role("button", name=n, exact=True),
                        page.get_by_role("link", name=n, exact=True),
                        page.locator(f"div[role=button]:text-is('{n}')")):
                try:
                    if loc.count() and loc.first.is_visible():
                        loc.first.click()
                        return n
                except Exception:
                    pass
        page.wait_for_timeout(500)
    raise PWTimeout(f"none of {names} appeared")


def _dismiss_popups(page):
    for n in ("Not Now", "Not now", "OK"):
        try:
            b = page.get_by_role("button", name=n, exact=True)
            if b.count() and b.first.is_visible():
                b.first.click()
                page.wait_for_timeout(500)
        except Exception:
            pass


def post_reel(video_path: str, caption: str, profile_dir: str, headless: bool,
              username: str | None, debug_dir: str) -> str | None:
    """Upload and share. Returns the reel URL when it can be found, else None. Raises on failure."""
    with sync_playwright() as p:
        ctx = _ctx(p, profile_dir, headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto("https://www.instagram.com/", wait_until="domcontentloaded")
            page.wait_for_timeout(4000)
            if "accounts/login" in page.url or page.get_by_role("button", name="Log in").count():
                raise RuntimeError("Not logged in to Instagram. Run: python run.py login")
            _dismiss_popups(page)

            # Open the Create dialog.
            create = page.locator("svg[aria-label='New post'], svg[aria-label='Create']").first
            create.click()
            page.wait_for_timeout(1500)
            # Creator/business accounts get a small menu: Post / Live video / Ad
            if not page.locator("input[type=file]").count():
                try:
                    _click_text(page, "Post", timeout=3000)
                except PWTimeout:
                    item = page.get_by_text("Post", exact=True)
                    if item.count():
                        item.first.click()
                page.wait_for_timeout(1500)

            page.locator("input[type=file]").first.set_input_files(os.path.abspath(video_path))
            page.wait_for_timeout(4000)
            try:  # "Video posts are now shared as reels" notice
                _click_text(page, "OK", timeout=4000)
            except PWTimeout:
                pass

            # Keep the original 9:16 frame instead of a square crop.
            try:
                page.locator("svg[aria-label='Select crop'], svg[aria-label='Select Crop']").first.click(timeout=4000)
                page.wait_for_timeout(500)
                _click_text(page, "Original", "9:16", timeout=3000)
                page.wait_for_timeout(500)
            except Exception:
                pass

            _click_text(page, "Next", timeout=60000)   # crop -> edit
            page.wait_for_timeout(2000)
            _click_text(page, "Next", timeout=60000)   # edit -> caption
            page.wait_for_timeout(2000)

            box = page.locator("div[role=dialog] [contenteditable=true][aria-label*='caption' i], "
                               "div[role=dialog] [contenteditable=true][role=textbox], "
                               "[aria-label*='caption' i][contenteditable=true]").first
            box.click()
            page.keyboard.insert_text(caption)
            page.wait_for_timeout(1000)

            _click_text(page, "Share", timeout=30000)
            page.get_by_text(re.compile(r"(reel|post) has been shared", re.I)).wait_for(timeout=300000)
            page.wait_for_timeout(2000)

            if not username:
                username = detect_username(page)
            if username:
                page.goto(f"https://www.instagram.com/{username}/reels/", wait_until="domcontentloaded")
                page.wait_for_timeout(5000)
                link = page.locator("a[href*='/reel/']").first
                if link.count():
                    href = link.get_attribute("href")
                    return "https://www.instagram.com" + href if href.startswith("/") else href
            return None
        except Exception:
            os.makedirs(debug_dir, exist_ok=True)
            shot = os.path.join(debug_dir, f"post_fail_{int(time.time())}.png")
            try:
                page.screenshot(path=shot)
                print(f"  [poster] failure screenshot: {shot}")
            except Exception:
                pass
            raise
        finally:
            ctx.close()


def _parse_count(txt: str) -> int | None:
    m = re.search(r"(\d[\d,.]*)\s*([KkMm])?", txt or "")
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    return int(n * {"k": 1e3, "m": 1e6}.get((m.group(2) or "").lower(), 1))


def fetch_reel_views(profile_dir: str, headless: bool, username: str) -> dict[str, int]:
    """Read play counts shown on the profile's Reels grid. Returns {reel_url: views}."""
    out: dict[str, int] = {}
    with sync_playwright() as p:
        ctx = _ctx(p, profile_dir, headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(f"https://www.instagram.com/{username}/reels/", wait_until="domcontentloaded")
            page.wait_for_timeout(6000)
            for _ in range(5):  # load more of the grid
                page.mouse.wheel(0, 3000)
                page.wait_for_timeout(1500)
            for a in page.locator("a[href*='/reel/']").all():
                href = a.get_attribute("href") or ""
                n = _parse_count(a.inner_text())
                if n is not None:
                    url = "https://www.instagram.com" + href if href.startswith("/") else href
                    out[url.split("?")[0].rstrip("/")] = n
        finally:
            ctx.close()
    return out


def detect_username(page) -> str | None:
    """Find the logged-in handle from the 'Profile' link in Instagram's side menu."""
    try:
        page.goto("https://www.instagram.com/", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        for a in page.locator("a[href^='/']:has(img[alt*='profile picture'])").all():
            href = (a.get_attribute("href") or "").strip("/")
            if href and "/" not in href and href not in ("explore", "reels", "direct"):
                return href
        a = page.get_by_role("link", name="Profile")
        if a.count():
            return (a.first.get_attribute("href") or "").strip("/") or None
    except Exception:
        pass
    return None
