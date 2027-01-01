import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from clipper import verify


class Verify(unittest.TestCase):
    def test_poll_grace_and_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            db = folder / "state.db"
            conn = sqlite3.connect(db)
            conn.execute("create table clips (submission_pending int)")
            conn.close()
            before = db.read_bytes()
            status = folder / "campaign_status.json"
            status.write_text(json.dumps({"_checked": time.time() - 4 * 3600}))
            verify.check_records(folder, 3)
            self.assertEqual(db.read_bytes(), before)
            with self.assertRaisesRegex(ValueError, "Stale"):
                verify.check_records(folder, 2)
            conn = sqlite3.connect(db)
            conn.execute("insert into clips values(1)")
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ValueError, "reconciliation"):
                verify.check_records(folder, 3)

    @patch.object(verify.cloud, "load_secret", return_value="test")
    @patch.object(verify.igapi, "me", return_value={"username": "other"})
    @patch.object(verify.igapi, "audience_diagnostic")
    def test_wrong_account(self, diagnostic, profile, secret):
        with self.assertRaisesRegex(ValueError, "mismatch"):
            verify.check_account()
        diagnostic.assert_not_called()
