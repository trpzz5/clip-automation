"""Offline regression checks. All browser requests are intercepted."""
import time
import unittest
from unittest.mock import patch, Mock

from clipper import submitter as cr, review
import run

URL = "https://contentrewards.com/c/campaigns/" + "a"*36
REEL = "https://www.instagram.com/reel/Some_ID/"
HTML = """<button onclick="document.querySelector('dialog').showModal()">Submit clip</button>
<dialog aria-label="Submit clip">
<input type=url placeholder="https://www.tiktok.com/@username/video...">
<label><input type=checkbox onchange="document.querySelector('#submit').disabled=!this.checked">
I've read the requirements and accept that non-compliant clips may be auto-rejected.</label>
<button id=submit disabled onclick="window.clicks++;this.parentElement.close();
document.querySelector('p').textContent='Clip submitted'">Submit clip</button></dialog>
<p></p><script>window.clicks=0</script>"""


class Submission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = cr.sync_playwright().start()
        cls.browser = cls.p.chromium.launch(headless=True, channel="chrome")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.p.stop()

    def fixture(self, html):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        return page

    def test_plain_support_reply(self):
        from clipper import support
        page = self.fixture("""<meta charset=utf-8><article><div data-testid="paragraph-block">Could you reopen I can provide all 99 links</div>
            <div>Owner • 6h</div><div>Not seen yet • 6h</div></article>
            <article aria-label="Content Rewards Support says…"><div data-testid="conversation-comment-container">
            <div>Passed to a teammate.</div><div>Content Rewards Support • 4h</div><div>Not seen yet • 4h</div></div></article>""")
        page.goto(URL)
        self.assertEqual(support.messages(page),[("Passed to a teammate.","Content Rewards Support")])
        page.get_by_text("Not seen yet • 4h").evaluate("e=>e.innerText='Seen • 5h'")
        self.assertEqual(support.messages(page),[("Passed to a teammate.","Content Rewards Support")])


    def test_exact_link(self):
        page = self.fixture(HTML)
        cr._send(page, URL, REEL, time.time()+60)
        self.assertEqual(page.locator("input[type=url]").input_value(), REEL)
        self.assertEqual(page.evaluate("window.clicks"), 1)

    def test_closed(self):
        with self.assertRaisesRegex(cr.Blocked, "Submissions closed"):
            cr.open_form(self.fixture("Submissions closed" + HTML), URL)

    def test_notice(self):
        with self.assertRaisesRegex(cr.Blocked, "notice"):
            cr.open_form(self.fixture(HTML.replace("<input type=url", "<button>Hold to confirm</button><input type=url")), URL)

    def test_wrong_link_or_expired(self):
        for url, delta in [(REEL, -1), ("https://example.com/reel/123/", 30)]:
            with self.assertRaises(cr.Blocked):
                cr._send(None, URL, url, time.time()+delta)

    def test_no_retry_after_click(self):
        page = Mock()
        page.get_by_text.return_value.first.is_visible.return_value = False
        page.get_by_text.return_value.first.wait_for.side_effect = cr.PWTimeout("no confirmation")
        field, send = Mock(), Mock()
        field.input_value.return_value = REEL
        with patch.object(cr, "open_form", return_value=(field, Mock(), send)), patch("playwright.sync_api.expect"):
            with self.assertRaisesRegex(cr.Blocked, "unconfirmed"):
                cr._send(page, URL, REEL, time.time()+60)
        send.click.assert_called_once()

    def test_retry_before_click(self):
        page = self.fixture(HTML)
        original = cr.open_form
        def second(p, url):
            if mocked.call_count == 1:
                raise cr.PWTimeout("loading")
            return original(p, url)
        with patch.object(cr, "open_form", side_effect=second) as mocked:
            cr._send(page, URL, REEL, time.time()+60)
        self.assertEqual(page.evaluate("window.clicks"), 1)

    def test_pause_pending(self):
        db = run.DB(":memory:")
        self.addCleanup(db.con.close)
        cfg = dict(mode="auto", publishing_paused=True)
        run.post_ready(cfg, None)
        cfg["publishing_paused"] = False
        cid = db.add(status="ready", campaign="test")
        db.begin_publication(cid)
        db.mark(cid, "posted", REEL)
        db.mark_submitted(cid, "unknown")
        run.post_ready(cfg, db)
        self.assertIn("suspended", cfg["_alerts"][0])
        db.mark_submitted(cid)
        self.assertEqual(db.con.execute("select submission_pending from clips").fetchone()[0], 0)

    def test_event_rules(self):
        cfg = run.load_cfg()
        camp = next(c for c in run.load_campaigns(cfg) if c.get("eligible_ranges"))
        cfg["verified_audience"] = dict(account=cfg["instagram_username"], expires=time.time()+60, eligible_percent=50)
        camp.pop("source_hold")
        camp.pop("_file")
        camp.pop("_rules")
        path = __file__
        for start, author, ok in [(2750,"QuarterJade",True),(2700,"QuarterJade",False),
                                  (9320,"QuarterJade",False),(3000,"Other",False)]:
            row = ["example",start,start+31,author+" #uefn #fortnitecreative"]
            proof = dict(source="example", creator="QuarterJade", minutes=30, criteria_verified=True,
                         expires=time.time()+300, fingerprint=review.fingerprint(camp,row,path,cfg["instagram_username"]))
            if ok:
                self.assertEqual(review.validate(camp,cfg,row,path,proof),1800)
                row[-1] += " changed"
            with self.assertRaises(cr.Blocked):
                review.validate(camp,cfg,row,path,proof)


if __name__ == "__main__":
    unittest.main()
