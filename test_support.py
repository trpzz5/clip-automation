"""No network calls or real submissions."""
import json
import unittest
from unittest.mock import patch, Mock
from clipper import support as s

class SupportTests(unittest.TestCase):
    def test_filter(self):
        frame = Mock()
        frame.get_by_role.return_value.evaluate_all.return_value = [
            ("Hello", "Support"), ("Could you reopen I can provide all 99 links","me"),
            ("Follow-up","me"), ("Received","Team")]
        self.assertEqual(s.messages(frame), [("Received","Team")])

    def test_no_historical_publication_path(self):
        import inspect
        self.assertFalse(hasattr(s,"process"))
        self.assertNotIn("_send(",inspect.getsource(s.run))
        self.assertNotIn("submitter",inspect.getsource(s.run))

    def test_no_repeat_notification(self):
        with patch.object(s,"issues",return_value=[{"body":"<!-- cr-case-v1-X -->"}]), patch.object(s,"gh") as gh:
            self.assertFalse(s.alert("X","title","notice"))
            gh.assert_not_called()
