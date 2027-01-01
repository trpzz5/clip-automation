"""Read-only checks independent of the publisher and the desktop browser."""
import json
import os
from pathlib import Path
import sqlite3
import time
from contextlib import closing

import yaml

from . import cloud, igapi


def check_records(folder, poll_hours):
    db = (folder / "state.db").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db, uri=True)) as conn:
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Database unavailable")
        pending = conn.execute("SELECT 1 FROM clips WHERE submission_pending=1 LIMIT 1").fetchone()
    states = json.loads((folder / "campaign_status.json").read_text(encoding="utf-8"))
    # The publisher polls on its first hourly run after the cache expires.
    if not 0 <= time.time() - states["_checked"] <= (poll_hours + 1.5) * 3600:
        raise ValueError("Stale campaign data")
    if pending:
        raise ValueError("Pending reconciliation")


def check_account():
    account = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))["instagram_username"]
    # Do not call instagram_token(), which may initiate a token renewal.
    token = cloud.load_secret("ig_token") or os.environ.get("IG_TOKEN")
    if not token:
        raise ValueError("Missing token")
    profile = igapi.me(token)
    if not account or profile["username"].casefold() != account.casefold():
        raise ValueError("Account mismatch")
    return igapi.audience_diagnostic(token, profile["user_id"])


def main():
    failures = []
    try:
        cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
        check_records(Path(cloud.STATE_DIR), cfg.get("status_check_hours", 3))
        print("Saved clip records and recent campaign check verified.")
    except Exception:
        failures.append("Check saved records, campaign poll freshness and submission reconciliation.")
    try:
        result = check_account()
        print("Instagram connection verified.")
        print(result)
        if not result.startswith("Audience country data returned"):
            print("::warning::Country evidence unavailable. Existing campaign holds still apply.")
    except Exception:
        failures.append("Instagram connection could not be verified.")
    print("Mobile monetisation and profile restrictions are outside this check.")
    for message in failures:
        print("::error::" + message)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
