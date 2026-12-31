"""Private Creator support conversation. Never log messenger contents."""
import re
import sys

from playwright.sync_api import sync_playwright
from . import cloud


def conversation(page):
    page.goto("https://contentrewards.com/c/support", wait_until="domcontentloaded")
    launcher = page.get_by_role("button", name=re.compile("Content Rewards Support",re.I))
    launcher.wait_for()
    dialog = page.get_by_role("dialog")
    page.wait_for_timeout(5000)
    if dialog.count() == 1:
        close = dialog.get_by_role("button", name=re.compile("^(close|dismiss|reject all|only necessary|not now)$",re.I))
        if close.count() == 1:
            close.click(timeout=4000)
    launcher.press("Enter")
    print("Support page reached")
    frame = page.frame_locator('iframe[name="intercom-messenger-frame"]')
    frame.get_by_role("main").wait_for()
    page.wait_for_timeout(5000)
    anchor = frame.get_by_text("I can provide all 99 links", exact=False)
    if not anchor.count():
        print("Checking conversation list")
        recent = frame.get_by_role("button", name=re.compile("Recent message|99 links|Could you reopen", re.I))
        if recent.count() == 1:
            recent.click()
        else:
            messages = frame.get_by_text("Messages", exact=True)
            if messages.count() == 1:
                messages.click()
            page.wait_for_timeout(3000)
            print("List size", frame.get_by_role("listitem").count())
            match = frame.get_by_text(re.compile("Could you reopen|99 links|99 Instagram|one.time exception", re.I))
            if match.count() == 1:
                match.click()
            elif frame.get_by_role("listitem").count() == 1:
                frame.get_by_role("listitem").click()
    anchor.wait_for(timeout=12000)
    print("Original request found")
    return frame, anchor


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        ctx = browser.new_context(viewport={"width":1920,"height":1080}, storage_state=cloud.rewards_storage_state_path())
        frame, anchor = conversation(ctx.new_page())
        print(anchor.evaluate("""el => {
          let out=[];
          for(;el && out.length<12;el=el.parentElement)
            out.push([el.tagName,el.getAttribute('role'),el.childElementCount,
                el.nextElementSibling!==null,el.getAttributeNames().filter(x=>x.startsWith('data-'))])
          return out}"""))
        browser.close()


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        import traceback
        print("Support check failed:", type(exc).__name__, [f.lineno for f in traceback.extract_tb(exc.__traceback__) if f.filename.endswith("support.py")])
        sys.exit(1)



