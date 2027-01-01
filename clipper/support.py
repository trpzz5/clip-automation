"""Private Creator support conversation. Never log messenger contents."""
import re
import subprocess
import time
from datetime import datetime, timezone
import hashlib
import json
import sys
import os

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



def messages(frame):
    parts = frame.get_by_role("article").evaluate_all(r"""els => els.map(el => {
        // Both rich messages and plain agent replies have an author/time footer.
        const lines = el.innerText.split('\n').map(x=>x.trim()).filter(Boolean);
        const footer = lines.findLastIndex(s => s.includes(' • ') &&
            !/^(?:not seen yet|seen|sent|delivered|unread)\s*•/i.test(s));
        const author = footer >= 0 ? lines[footer].split(' • ')[0].trim() : '';
        const body = footer > 0 ? lines.slice(0,footer).join('\n') :
            [...el.querySelectorAll('[data-testid="paragraph-block"]')]
            .map(p => p.innerText.trim()).join('\n');
        if (!body && !el.querySelector('img,video') &&
            el.querySelector('[data-testid="conversation-comment-container"]') && lines.length)
            throw Error('Unrecognized message layout');
        return [body || (el.querySelector('img,video') ? '[attachment]' : ''),author];
    })""")
    start = [i for i,(body,author) in enumerate(parts)
             if "I can provide all 99 links" in body and "Could you reopen" in body]
    if len(start) != 1 or not parts[start[0]][1]:
        raise ValueError("Original message unavailable")
    owner = parts[start[0]][1]
    return [(body, author) for body, author in parts[start[0]+1:] if body and author != owner]


def gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, text=True,
                          check=True, timeout=45).stdout.strip()


def issues():
    return [i for batch in json.loads(gh("api","--paginate","--slurp",
            "repos/{owner}/{repo}/issues?state=all&per_page=100&creator=github-actions%5Bbot%5D"))
            for i in batch if i["user"]["login"]=="github-actions[bot]"]


def alert(key, title, text):
    marker = f"<!-- cr-case-v1-{key} -->"
    for issue in issues():
        if marker in (issue.get("body") or ""):
            return False
    result = gh("issue","create","--title",title,"--body",
                f"@trpzz5 {text}\n\n[Open Content Rewards Support](https://contentrewards.com/c/support)\n\n{marker}")
    if not result.startswith("https://github.com/trpzz5/clip-automation/issues/"):
        raise RuntimeError("Delivery unconfirmed")
    return True



def cohort(path):
    import sqlite3
    import pathlib
    import yaml
    with sqlite3.connect(pathlib.Path(path).resolve().as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute("""SELECT id,post_url,campaign,posted FROM clips
           WHERE id BETWEEN 412 AND 818 AND posted IS NOT NULL AND
           id NOT IN (416,418,518,520,521,522,523,565,567,573,575,576,577,578)
           ORDER BY id""").fetchall()
    if len(rows) != 99 or hashlib.sha256(json.dumps(rows).encode()).hexdigest() != (
            "3264f4eab6c1adace548ce7af92f1879587944f87ea1ab7433419ae5ee1742c6"):
        raise ValueError("Posting ledger changed")
    campaigns = {c["name"]: c["campaign_url"] for c in (
        yaml.safe_load(p.read_text(encoding="utf-8-sig")) for p in
        pathlib.Path("campaigns").glob("*.yaml")) if c and c.get("campaign_url")}
    data = {url: campaigns[name] for _, url, name, _ in rows}
    if len(data) != 99 or len(set(data.values())) != 6:
        raise ValueError("Original campaigns unavailable")
    if hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest() != (
            "801424f271f9b185bfc648542eb17a243bdd40e7f486f5a422237cacd095ba98"):
        raise ValueError("Campaign mapping changed")
    return data


def history(page):
    """Include zero-view, rejected and pending records, including virtualized cards."""
    import sqlite3
    with sqlite3.connect("file:state/state.db?mode=ro",uri=True) as db:
        baseline = {x[0].rstrip("/") for x in db.execute(
            "SELECT post_url FROM clips WHERE id IN (578,416,418,410,577)")}
    page.goto("https://contentrewards.com/c/submissions",wait_until="domcontentloaded")
    page.wait_for_timeout(4000)
    page.get_by_role("tab", name=re.compile(r"^Pending \d+$")).wait_for()
    seen = set()
    total = int(page.get_by_role("tab",name=re.compile(r"^Clips \d+$")).inner_text().strip().split()[-1])
    for status in ("Pending","Rejected","Approved","Deleted"):
        tab = page.get_by_role("tab", name=re.compile(r"^"+status+r" \d+$"))
        expected = int(tab.inner_text().strip().split()[-1])
        if not expected:
            continue
        if tab.get_attribute("aria-selected") != "true":
            tab.click(timeout=8000)
            page.wait_for_timeout(2400)
        if tab.get_attribute("aria-selected") != "true":
            raise RuntimeError("Wrong history tab")
        links = page.locator('a[href*="instagram.com/"]')
        found = set()
        for _ in range(120):
            for href in links.evaluate_all("els=>els.map(a=>a.href)"):
                match = re.search(r"instagram\.com/(?:[^/]+/)?(?:reels?|p)/([\w-]+)", href)
                if match:
                    found.add("https://www.instagram.com/reel/"+match[1])
            if len(found) >= expected:
                break
            page.mouse.move(900,620)
            page.mouse.wheel(0,790)
            page.wait_for_timeout(750)
        print("Monitor result: complete tab",status,len(found)==expected)
        if len(found) != expected or seen.intersection(found):
            raise RuntimeError("Incomplete history tab")
        seen.update(found)
    if len(seen) != total or len(baseline) != 5 or not baseline <= seen:
        raise RuntimeError("Submission history incomplete")
    return seen


def permission(body, author, candidates):
    """Only auto-process complete decisions with explicit eligibility and exact scope.
    Everything else goes to review, including ordinary window extensions.
    """
    if not author or re.search(r"bot|automated|assistant|^Content Rewards Support$", author, re.I):
        return [], 0
    text = " ".join(body.split())
    match = re.fullmatch(
        r"(?:(?:Hi|Hey|Hello) \w+[,!.] )?"
        r"(?:(?:We(?: have|'ve)? approved (?:your|the) |(?:Your|The) )"
        r"(?:one-time )?(?:late[- ]submission )?exception(?: (?:is|has been) approved)?)[.!] "
        r"(?:We (?:have )?(?:verified|confirmed) (?:that )?)?(All 99 reels|The following reels) "
        r"(?:meet|satisfy) all (?:original )?campaign (?:requirements|criteria),? including (?:the )?audience (?:requirements|criteria)[.!] "
        r"(?:You (?:can|may) |Please )?submit (?:them |these reels )?(?:through|via|using) (?:the )?(?:original |normal |usual )?"
        r"(?:campaign |submission )?forms? (?:before|by|until) (\d{4}-\d\d-\d\d \d\d:\d\d) UTC[.:!]?"
        r"((?: https://(?:www\.)?instagram\.com/reel/[\w-]+/?)*)", text, re.I)
    if not match or "approved" not in text.lower():
        return [], 0
    scope, until, links = match.groups()
    deadline = datetime.strptime(until, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()
    if deadline <= time.time() + 30:
        return [], 0
    if scope.lower() == "all 99 reels" and not links:
        return list(candidates), deadline
    urls = [u.rstrip("/") + "/" for u in links.split()]
    if scope.lower() == "the following reels" and urls and set(urls) <= candidates.keys():
        return list(dict.fromkeys(urls)), deadline
    return [], 0


def process(ctx, frame, replies, key, candidates, seen):
    from .submitter import _send, Blocked
    approved, deadline = permission(*replies[-1], candidates)
    if not approved:
        print("Monitor result: private review needed")
        return
    if seen is None:
        seen = history(ctx.new_page())
    marker = f"<!-- cr-case-v1-{key} -->"
    ledger = issues()
    item, = [i for i in ledger if marker in (i["body"] or "")]
    records = "\n".join(i["body"] or "" for i in ledger)
    page = ctx.new_page()
    for url in approved:
        code = hashlib.sha256(url.encode()).hexdigest()
        reservation = f"<!-- cr-attempt-{code} -->"
        if reservation in records or url.rstrip("/") in seen:
            continue
        if time.time()+30 >= deadline or messages(frame) != replies:
            break
        # Reserve before any possible click, even across runner cancellation.
        endpoint = "repos/{owner}/{repo}/issues/" + str(item["number"])
        item["body"] += "\n" + reservation
        saved = json.loads(gh("api", endpoint, "-X", "PATCH", "-f", "body="+item["body"]))
        if reservation not in saved["body"]:
            raise RuntimeError("Reservation missing")
        try:
            _send(page, candidates[url], url, deadline)
        except Blocked:
            alert("blocked-"+key, "Content Rewards submission needs review",
                  "A form was unavailable or confirmation was unclear. Check submission history before retrying.")
            return
        seen.add(url.rstrip("/"))
    if all(u.rstrip("/") in seen for u in approved):
        alert("complete-"+key, "Content Rewards submission check complete",
              "The verified set has submission records or confirmations. Review status is available in Content Rewards.")


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        ctx = browser.new_context(viewport={"width":1920,"height":1080},
                                  storage_state=cloud.rewards_storage_state_path())
        frame, _ = conversation(ctx.new_page())
        replies = messages(frame)
        print("Monitor result: inbound messages", len(replies))
        if replies:
            # One alert for the latest state, even if several replies arrived together.
            key = hashlib.sha256(f"{len(replies)-1}-{replies[-1][0]}".encode()).hexdigest()
            alert(key, "Content Rewards support replied",
                  "New messages are available. Open the support conversation to review them. A reply alone does not establish eligibility.")
        else:
            issues()
        candidates = cohort("state/state.db")
        print("Monitor result: verified candidate set",len(candidates))
        seen = None
        if os.environ.get("CHECK_HISTORY") == "workflow_dispatch":
            seen = history(ctx.new_page())
            print("Monitor result: historical matches",sum(url.rstrip("/") in seen for url in candidates))
        if replies:
            # A timing exception cannot establish per-reel rights or disclosure.
            print("Monitor result: review only. Historical submission disabled.")
        browser.close()


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        import traceback
        print("Support check failed:", type(exc).__name__, [f.lineno for f in traceback.extract_tb(exc.__traceback__) if f.filename.endswith("support.py")])
        if os.environ.get("CHECK_HISTORY") == "schedule":
            alert("access", "Content Rewards monitor needs attention",
                  "The scheduled check could not finish. Check the latest Actions run and verify support access.")
        sys.exit(1)
