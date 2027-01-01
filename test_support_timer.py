import os
import unittest
from unittest.mock import patch
from clipper import support_timer as timer


class SupportTimer(unittest.TestCase):
    def test_timing(self):
        run = dict(created_at="1970-01-01T00:00:00Z", status="completed", conclusion="success")
        self.assertFalse(timer.due([run], 899))
        self.assertTrue(timer.due([run], 900))
        self.assertTrue(timer.due([], 1))
        self.assertFalse(timer.due([dict(run, status="queued", conclusion=None)], 700))
        self.assertTrue(timer.due([dict(run, conclusion="failure")], 700))
        self.assertFalse(timer.due([dict(run, conclusion="failure")], 10))

    @patch.dict(os.environ, CR_SUPPORT_PAUSED="true")
    @patch.object(timer.subprocess, "check_output")
    def test_pause(self, read):
        timer.check()
        read.assert_not_called()

    @patch.dict(os.environ, CR_SUPPORT_PAUSED="false", GITHUB_REPOSITORY="example/repo")
    @patch.object(timer.subprocess, "check_output", return_value=b'{"workflow_runs":[]}')
    @patch.object(timer.subprocess, "run")
    def test_dispatch_support_only(self, send, read):
        timer.check()
        send.assert_called_once_with(["gh","api","-X","POST",
            "repos/example/repo/actions/workflows/support.yml/dispatches",
            "-f","ref=main","-f","inputs[backup]=true"],check=True,timeout=30)
