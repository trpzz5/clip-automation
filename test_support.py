"""No network calls or real submissions."""
import json
import unittest
from unittest.mock import patch, Mock
from clipper import support as s

LINK = "https://www.instagram.com/reel/example/"
DATA = {LINK:"campaign"}
OK = ("Your exception is approved. The following reels meet all campaign requirements, "
      "including audience criteria. You may submit them via the campaign forms by 2099-01-01 12:00 UTC: "+LINK)


class SupportTests(unittest.TestCase):
    def test_filter(self):
        frame = Mock()
        frame.get_by_role.return_value.evaluate_all.return_value = [
            ("Hello", "Support"), ("Could you reopen I can provide all 99 links","me"),
            ("Follow-up","me"), ("Received","Team")]
        self.assertEqual(s.messages(frame), [("Received","Team")])

    def test_fail_closed(self):
        for body in ("Approved", "Late submissions are allowed", "Not "+OK,
                     OK+" except closed campaigns", OK.replace("2099","2020"),
                     OK.replace("example","other"), OK.replace("approved","denied")):
            self.assertFalse(s.permission(body, "Agent", DATA)[0])
        self.assertFalse(s.permission(OK, "Bot", DATA)[0])
        self.assertEqual(s.permission(OK, "Agent", DATA)[0], [LINK])

    def test_no_repeat_notification(self):
        with patch.object(s,"issues",return_value=[{"body":"<!-- cr-case-v1-X -->"}]), patch.object(s,"gh") as gh:
            self.assertFalse(s.alert("X","title","notice"))
            gh.assert_not_called()

    def test_submit_once(self):
        item = {"body":"<!-- cr-case-v1-X -->","number":1}
        with patch.object(s,"issues",return_value=[item]), patch.object(s,"gh",side_effect=lambda *args:json.dumps(item)), patch.object(s,"messages",return_value=[(OK,"Agent")]), patch.object(s,"alert"), patch("clipper.submitter._send") as send:
            for seen in ({LINK.rstrip("/")},set(),set()):
                s.process(Mock(),Mock(),[(OK,"Agent")],"X",DATA,seen)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1:3],("campaign",LINK))

