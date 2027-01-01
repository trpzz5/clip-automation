"""Offline paid-clip tests. No network, publication, or use of real media."""
from unittest.mock import Mock,patch
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from clipper import captions, clearance, cloud, render, review, compliance
from clipper.ffmpeg import FFMPEG
from clipper.rules import Rules
from clipper.submitter import Blocked
import run

SRC = "https://www.twitch.tv/videos/123"
BASE = dict(name="Example", campaign_url="https://contentrewards.com/c/campaigns/"+"a"*36,
            active=True,sources=[SRC],rules={"min_seconds":30,"max_seconds":60,"platforms":["instagram"]})
ROW = (SRC,12,44,"#Ad\nExample")
CFG = dict(instagram_username="sample",default_min_seconds=30,default_max_seconds=60)


def evidence():
    ev = clearance.required_evidence(BASE)
    for field in ev:
        if ev[field] is False:
            ev[field]=True
        if field.endswith("_reference"):
            ev[field]="test reference"
    ev.update(source=SRC,source_start=12,source_end=44,reviewed_at=time.time()-5,expires=time.time()+100,
              original_contribution="Specific commentary on the source",native_partnership="unavailable",
              native_tool_evidence="fixture record",oral_disclosure="verified_first_10s",
              draft_status="not_required",live_brief_sha256="0"*64)
    return ev


class Gate(unittest.TestCase):
    def test_audience_diagnostic_keeps_private_data_out_of_logs(self):
        from clipper import igapi
        error = igapi.IGError("private response")
        error.api_code = 10
        sample = {"dimension_keys": ["country"], "results": [{"value": 12345}]}
        with patch.object(igapi, "_call", side_effect=[
            error, {"data": []}, {"data": [{"total_value": {"breakdowns": [sample]}}]}
        ]):
            self.assertEqual(igapi.audience_diagnostic("token", "id"), "Audience request rejected (Meta code 10).")
            self.assertIn("No country", igapi.audience_diagnostic("token", "id"))
            self.assertEqual(igapi.audience_diagnostic("token", "id"), "Audience country data returned. Private review required.")

    def test_event_vods_and_creator_binding(self):
        camp = next(c for c in run.load_campaigns(run.load_cfg()) if c.get("eligible_ranges"))
        self.assertEqual(len(camp["sources"]), 3)
        for src in camp["sources"]:
            name = src["mention"][0]
            lo, hi = camp["eligible_ranges"][name]
            url = src["url"]
            def check(start, end, creator=name, source=url):
                proof = dict(source=source, source_start=start, source_end=end,
                             exact_event_vod=source, creator=creator)
                clearance.verify_source(camp, (source, start, end, name), proof)
            check(lo, lo+30)
            with self.assertRaises(Blocked):
                check(lo-1, lo+29)
            if hi:
                check(hi-30, hi)
                with self.assertRaises(Blocked):
                    check(hi-29, hi+1)
            with self.assertRaises(Blocked):
                check(lo, lo+30, creator="Other")
            with self.assertRaises(Blocked):
                check(lo, lo+30, source="https://www.twitch.tv/videos/2971608511")

    def test_allowlist_cannot_override_source_bounds(self):
        camp=dict(BASE,sources=[dict(url=SRC,to=40)],approved_vods=[SRC])
        with self.assertRaises(Blocked):
            clearance.verify_source(camp,ROW,evidence())

    def test_disclosure(self):
        r=Rules(required_hashtags=["#fortnite","#Fortnite","#AD","#test"],required_mentions=["@demo"])
        out=captions.build(None,{"title":"Test moment"},"",r,BASE,None,None)
        self.assertTrue(out.startswith("#Ad\n"))
        self.assertIn("@demo",out)
        self.assertEqual(out.lower().count("#ad"),1)
        self.assertEqual(out.lower().count("#fortnite"),1)
        r.required_hashtags=["#one","#two","#three","#four","#five"]
        with self.assertRaises(ValueError):
            captions.build(None,{"title":"Test moment"},"",r,BASE,None,None)

    def test_disclosure_cannot_be_auto_certified(self):
        self.assertFalse(hasattr(review,"auto_review"))
        with self.assertRaises(Blocked):
            clearance.editorial(BASE,CFG,(SRC,12,44,"#game"),__file__,evidence())

    def test_block_missing_review(self):
        for field in ("original_contribution","source_rights_reference","music_rights_reference",
                      "third_party_rights_reference","visual_rules_verified","source_time_verified",
                      "source_creator_verified","disclosure_overlay_verified","live_brief_sha256",
                      "instagram_restrictions_resolved","oral_disclosure","account_eligible","reviewed_at"):
            ev=evidence()
            ev.pop(field)
            with self.subTest(field=field),self.assertRaises(Blocked):
                clearance.editorial(BASE,CFG,ROW,__file__,ev)

    def test_native_and_draft(self):
        for camp,change in [(dict(native_partnership_required=True),{}),({},dict(native_partnership="available")),
                            (dict(draft_required=True),{}),({},dict(draft_status="approved")),
                            (dict(single_frame=True),dict(single_frame_verified=False))]:
            with self.subTest(camp=camp),self.assertRaises(Blocked):
                clearance.editorial(dict(BASE,**camp),CFG,ROW,__file__,dict(evidence(),**change))

    @patch.object(compliance,"media_info",return_value=dict(width=1080,height=1920,duration=32,audio=True))
    def test_reviewed_draft(self,media):
        ev=dict(evidence(),draft_status="approved",draft_receipt="example review receipt")
        clearance.editorial(dict(BASE,draft_required=True),CFG,ROW,__file__,ev)
        media.return_value["duration"]=61
        with self.assertRaises(Blocked):
            clearance.editorial(BASE,CFG,ROW,__file__,ev)

    def test_source(self):
        c=dict(BASE,sources=[dict(url=SRC,**{"from":"0:00:12","to":"0:00:44"},mention=["Example"])])
        clearance.verify_source(c,ROW,evidence())
        for x in [dict(source_start=10),dict(source="different")]:
            with self.assertRaises(Blocked):
                clearance.verify_source(c,ROW,dict(evidence(),**x))
        with self.assertRaises(Blocked):
            clearance.verify_source(dict(BASE,sources=[SRC+"4"]),ROW,evidence())

    def test_audience(self):
        for camp in [dict(audience_check=True),dict(rules_text="Audience must be at least 50% native")]:
            with self.assertRaises(Blocked):
                clearance.audience(camp,CFG,50)
            a=dict(account="sample",expires=70,observed_at=45,evidence_reference="fixture",
                   metric="audience",countries=["AU","CA","GB","NZ","US"],eligible_percent=50)
            clearance.audience(camp,dict(CFG,verified_audience=a),50)
            for change in [dict(eligible_percent=49),dict(account="other"),dict(expires=40),dict(metric="likes")]:
                with self.assertRaises(Blocked):
                    clearance.audience(camp,dict(CFG,verified_audience=dict(a,**change)),50)

    @patch.object(cloud,"_gh")
    def test_private_storage(self,gh):
        gh.return_value.stdout='{"isDraft":false}'
        with self.assertRaises(RuntimeError):
            cloud.store_clip(__file__,"a.mp4")
        self.assertEqual(gh.call_count,1)
        gh.return_value.stdout='{"isDraft":true}'
        cloud.store_clip(__file__,"a.mp4")
        self.assertEqual(gh.call_args.args[:2],("release","upload"))
        with self.assertRaises(ValueError):
            cloud.fetch_clip("*.mp4",".")

    @patch.object(cloud,"IS_CLOUD",True)
    def test_pause(self):
        for switch,local in [("true",False),("false",True),("",False)]:
            with patch.dict(os.environ,PUBLISHING_PAUSED=switch):
                run.post_ready(dict(mode="auto",publishing_paused=local),None)

    def test_brand(self):
        style=dict(corner="top-left",opacity=0.2,width=200,sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        camp=dict(BASE,name="MoorHouse",watermark=style)
        clearance.check_watermark(camp,__file__)
        for opacity in (0.01,0.6):
            style["opacity"]=opacity
            with self.assertRaises(Blocked):
                clearance.check_watermark(camp,__file__)

    def test_render_disclosure_and_logo(self):
        with tempfile.TemporaryDirectory() as d:
            def ff(*args):
                return subprocess.check_output([FFMPEG,"-loglevel","error",*args],cwd=d)
            ff("-f","lavfi","-i","color=blue:size=320x180:rate=15","-f","lavfi","-i","anoisesrc=amplitude=0.04","-t","1","source.mp4")
            ff("-f","lavfi","-i","color=white:size=220x50","-frames:v","1","brand.png")
            out=str(Path(d)/"out.mp4")
            render.render_reel(str(Path(d)/"source.mp4"),out,facecam=None,cold_open_at=None,ass_name=None,
                overlay_png=str(Path(d)/"brand.png"),lay=render.layout(False,False),
                paid=True,watermark=dict(corner="top-right",width=220,opacity=0.2))
            pixels=ff("-i",out,"-frames:v","1","-pix_fmt","gray","-f","rawvideo","-")
            self.assertEqual(len(pixels),1080*1920)
            self.assertGreater(sum(v>200 for v in pixels[175*1080:270*1080]),1000)
            self.assertGreater(pixels[50*1080+900],pixels[50*1080+200]+20)
