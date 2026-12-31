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


class Blocked(RuntimeError):
    """Do not publish or certify requirements when eligibility is unclear."""


_CLOSED = re.compile(r"\b(?:submissions? (?:are )?closed(?:Submit)?|no longer accepting|out of budget|paused|campaign (?:has )?ended|ended on|isn't taking new clips)\b", re.I)


def open_form(page, url):
    if not re.fullmatch(r"https://contentrewards\.com/c/campaigns/[0-9a-f-]{36}/?", url):
        raise Blocked("Invalid campaign URL")
    page.goto(url, wait_until="domcontentloaded", timeout=25000)
    button = page.get_by_role("button", name="Submit clip", exact=True)
    try:
        button.first.wait_for(timeout=12000)
    except PWTimeout:
        pass
    if page.url.split("?")[0].rstrip("/") != url.rstrip("/") or page.get_by_role("button", name="Sign in").count():
        raise Blocked("Login required or campaign redirect")
    body = page.locator("body").inner_text()
    closed = _CLOSED.search(body)
    if closed:
        raise Blocked(closed.group())
    if not button.count() or not button.first.is_enabled():
        raise Blocked("Submit unavailable")
    button.first.click(timeout=5000)
    dlg = page.get_by_role("dialog", name="Submit clip", exact=True)
    dlg.wait_for(timeout=10000)
    field = dlg.locator('input[type="url"]:visible, input[placeholder^="https://"]:visible, input[aria-label="Clip link"]:visible')
    hold = dlg.get_by_role("button", name=re.compile("hold to confirm", re.I))
    field.or_(hold).first.wait_for(timeout=8000)
    if hold.count():
        raise Blocked("Campaign notice requires review and acknowledgment")
    if re.search(r"not linked|already submitted to another|submission(s)? closed", dlg.inner_text(), re.I):
        raise Blocked("Account or campaign unavailable")
    if field.count() != 1 or not field.is_editable() or field.input_value():
        raise Blocked("Expected one empty link field")
    check = dlg.get_by_role("checkbox", name=re.compile("read the requirements", re.I))
    send = dlg.get_by_role("button", name="Submit clip", exact=True)
    if check.count() != 1 or send.count() != 1 or send.is_enabled():
        raise Blocked("Unrecognized or preselected submission form")
    return field, check, send


def _send(page, url, reel, deadline):
    if not re.fullmatch(r"https://(?:www\.)?instagram\.com/reel/[A-Za-z0-9_-]+/?", reel):
        raise Blocked("Missing or invalid Instagram permalink")
    # Retry only before a click. Never resubmit after an ambiguous response.
    for attempt in range(3):
        if time.time() >= deadline - 10:
            raise Blocked("Submission deadline reached")
        try:
            field, check, send = open_form(page, url)
            field.fill(reel, timeout=5000)
            check.check(timeout=5000)
            from playwright.sync_api import expect
            try:
                expect(send).to_be_enabled(timeout=8000)
            except AssertionError:
                raise PWTimeout("Submit did not become available")
            if field.input_value().rstrip("/") != reel.rstrip("/"):
                raise Blocked("Submission link changed")
            break
        except PWTimeout:
            if attempt == 2:
                raise Blocked("Form unavailable after three pre-submit attempts") from None
            page.wait_for_timeout(5000 * (attempt + 1))
    if time.time() >= deadline - 6:
        raise Blocked("Submission deadline reached")
    confirmed = page.get_by_text(re.compile(r"^(?:your )?clip (?:is )?submitted[!.]?$", re.I))
    if confirmed.first.is_visible():
        raise Blocked("Stale confirmation")
    try:
        send.click(timeout=5000)
        confirmed.first.wait_for(state="visible", timeout=20000)
    except Exception:
        raise Blocked("Submission unconfirmed. Verify the exact reel in My submissions before any retry") from None


def submit(profile_dir, headless, campaign_url, reel_url, *, storage_state, deadline):
    with sync_playwright() as p:
        if storage_state:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(storage_state=storage_state)
        else:
            ctx = _ctx(p, profile_dir, headless)
        try:
            _send(ctx.new_page(), campaign_url, reel_url, deadline)
        finally:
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


def campaign_states(urls: list[str], storage_state: str) -> dict[str, dict]:
    """Read-only preflight. Unknown and blocked campaigns cannot publish."""
    out = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(storage_state=storage_state)
        page = ctx.new_page()
        for url in urls:
            try:
                open_form(page, url)
                out[url] = {"live": True, "note": "link form available"}
            except Blocked as e:
                out[url] = {"live": False, "note": str(e)}
            except Exception as e:
                out[url] = {"live": None, "note": type(e).__name__}
        ctx.storage_state(path=storage_state)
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
