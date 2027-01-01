import time
import unittest
from unittest.mock import patch
from pathlib import Path
from clipper import finder, review, submitter, render
import run

VOD = "https://www.twitch.tv/videos/1234"
DESC = "Clip from " + VOD
BRIEF = "Caption must include #game\nSubmit within 30 minutes of posting."
TEXT = ("__TITLE__:Game Stream\nAll campaigns\nPublisher\nGame Stream\n" + DESC +
        "\nJoined\nLaunched 2d ago\nGaming\nSubmit clip\nInstagram\nPer 1K views\n$1\nMin payout\n$10\nMax payout\n$20\nBrief\n" + BRIEF)


class CampaignChecks(unittest.TestCase):
    def test_manual_campaign_restrictions(self):
        self.assertTrue(finder.restrictions("Turn on the app's paid partnership setting.")["native_partnership_required"])
        self.assertTrue(finder.restrictions("Discord for pre-approval BEFORE publishing.")["draft_required"])
        self.assertTrue(finder.restrictions("Do not post until approved by the team.")["draft_required"])

    def test_exact(self):
        c = finder.parse_campaign(TEXT, [VOD], "x")
        self.assertTrue(c["accepting"])
        self.assertEqual(c["simple_brief"], DESC + "\n" + BRIEF)
        camp = dict(active=True, added_by="finder", sources=[VOD], approval_issue=2, simple_brief=c["simple_brief"])
        self.assertEqual(review.automated_window(camp), 30)
        for change in [dict(audience_check=True), dict(source_hold="check"), dict(single_frame=True),
                       dict(simple_brief=c["simple_brief"]+"\nOnly feature a named player."),
                       dict(sources=[VOD+"2"]),dict(brief_urls=["https://example.org"])]:
            self.assertEqual(review.automated_window(dict(camp, **change)), 0)

    def test_new_pool(self):
        t = "__TITLE__:Pool\nAll campaigns\nReach\nPool\nClip on Instagram Reels.\nJoined\nCloses Jan 22 · 22d left\nLaunched 1d ago\nStreamer\n$10K pool\nSubmit clip\nBrief\nCaption must include #game"
        link = "https://reachclipping.whop.site/brief/xyz"
        c = finder.parse_campaign(t, [link], "x")
        self.assertEqual(c["rules_links"], [link])
        self.assertEqual(c["pool"],10000)
        self.assertIn("Instagram",c["platforms"])
        self.assertTrue(c["ends"].endswith("01-22"))
        self.assertFalse(finder.parse_campaign(t+"\nSubmissions closed", [],"x")["accepting"])

    def test_rules(self):
        r = finder.restrictions("No split-screen content. Audience must be 50% US. 34:00 - END")
        self.assertTrue(r["single_frame"] and r["audience_check"] and r["restricted_source"])
        self.assertFalse(finder.restrictions("Caption or overlay must mention Lacy")["overlay"])
        self.assertEqual(render.portrait_crop(dict(x=0,y=0,w=320,h=160)),"crop=90:160:115:0")

    def test_no_legacy_publications(self):
        cfg=run.load_cfg()
        for c in run.load_campaigns(cfg):
            if "approval_issue" not in c:
                self.assertFalse(review.automated_window(c))
        camp = dict(active=True, sources=[VOD], campaign_url="fixture", audience_check=True)
        with self.assertRaisesRegex(submitter.Blocked,"audience evidence"):
            review.validate(camp,dict(instagram_username="fixture"),(VOD,0,31,"#game"),"x",None)

    def test_restricted_episode(self):
        r = finder.restrictions("Only episode to clip. Start a dedicated clip page. Post every clip on TikTok, Reels and Shorts.")
        self.assertTrue(r["account_check"] and r["restricted_source"])

    def test_storage(self):
        db = run.DB(":memory:")
        self.addCleanup(db.con.close)
        for name in ["active","closed","unknown"]:
            db.add(status="ready",campaign=name)
        with patch.object(run.cloud,"IS_CLOUD",True), patch.object(run,"_status",return_value={
                "active":{"live":True},"closed":{"live":False}}):
            self.assertEqual(run.active_stock(db),1)

    def test_reply(self):
        with patch("subprocess.run") as sub:
            run.campaign_reply(22,"approve later")
            sub.assert_not_called()

