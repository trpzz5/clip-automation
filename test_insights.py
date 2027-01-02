import os
import unittest
from unittest.mock import patch
from clipper import igapi


@patch.dict(os.environ, {"IG_INSIGHTS_TOKEN": ""})
class InsightsChecks(unittest.TestCase):
    profile = {"username": "sample", "user_id": "123"}

    @patch.object(igapi, "_call")
    def test_reach_is_not_country_evidence(self, call):
        call.side_effect = [{"data": []}, {"data": [{"name": "reach", "value": 721}]}]
        result = igapi.check_insights_access("IGtest", self.profile)
        self.assertIn("Basic Insights access verified", result)
        self.assertNotIn("721", result)
        self.assertFalse(result.startswith("Audience country data returned"))
        self.assertEqual(call.call_args_list[0].args[2]["timeframe"], "this_month")

    @patch.object(igapi, "_call")
    def test_denial_does_not_log_error_body(self, call):
        error = igapi.IGError("sensitive")
        error.api_code = 10
        call.side_effect = error
        for token, scope in [("IGtest","instagram_business_manage_insights"), ("other","instagram_manage_insights")]:
            result = igapi.check_insights_access(token, self.profile)
            self.assertIn(scope, result)
            self.assertNotIn("sensitive", result)

    @patch.object(igapi, "me")
    @patch.object(igapi, "audience_diagnostic")
    def test_separate_credential_requires_same_account(self, diagnostic, me):
        os.environ["IG_INSIGHTS_TOKEN"] = "secondary"
        me.return_value = dict(self.profile, user_id="456")
        self.assertIn("mismatch", igapi.check_insights_access("primary", self.profile))
        diagnostic.assert_not_called()
        me.return_value = self.profile
        diagnostic.return_value = "Audience country data returned. Private review required."
        igapi.check_insights_access("primary", self.profile)
        diagnostic.assert_called_once_with("secondary", "123")
