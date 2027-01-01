"""Back up delayed support cron runs using the existing clip workflow timer."""
from datetime import datetime
import json
import os
import subprocess
import time


def due(runs, now):
    for run in runs:
        age = now - datetime.fromisoformat(run["created_at"].replace("Z", "+00:00")).timestamp()
        if age >= 900:
            continue
        if run["status"] != "completed" or run["conclusion"] == "success":
            return False
        if age < 300:
            return False
    return True


def check():
    if os.environ.get("CR_SUPPORT_PAUSED", "").lower() == "true":
        print("Support checks paused")
        return
    endpoint = "repos/" + os.environ["GITHUB_REPOSITORY"] + "/actions/workflows/support.yml"
    raw = subprocess.check_output(["gh", "api", endpoint + "/runs?branch=main&per_page=20"],
                                  timeout=30)
    if not due(json.loads(raw)["workflow_runs"], time.time()):
        print("Recent support check found")
        return
    subprocess.run(["gh", "api", "-X", "POST", endpoint + "/dispatches",
                    "-f", "ref=main", "-f", "inputs[backup]=true"], check=True, timeout=30)
    print("Requested a support check")


if __name__ == "__main__":
    check()
