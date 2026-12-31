"""SQLite state: which moments were clipped, what was posted, and when."""
from __future__ import annotations

import sqlite3
import time


class DB:
    def __init__(self, path: str):
        self.con = sqlite3.connect(path)
        self.con.executescript("""
        CREATE TABLE IF NOT EXISTS clips (
            id INTEGER PRIMARY KEY, campaign TEXT, video_url TEXT, video_title TEXT,
            start REAL, "end" REAL, path TEXT, caption TEXT, status TEXT, problems TEXT,
            created REAL, posted REAL, post_url TEXT);
        CREATE UNIQUE INDEX IF NOT EXISTS clip_key ON clips(campaign, video_url, start);
        """)
        cols = {r[1] for r in self.con.execute("PRAGMA table_info(clips)")}
        for col, typ in (("views", "INTEGER"), ("min_views", "INTEGER"), ("views_checked", "REAL"),
                         ("submitted", "REAL"), ("submit_error", "TEXT"), ("style", "TEXT"),
                         ("priority", "INTEGER"), ("submission_pending", "INTEGER DEFAULT 0")):
            if col not in cols:
                self.con.execute(f"ALTER TABLE clips ADD COLUMN {col} {typ}")
        self.con.commit()

    def seen(self, campaign, video_url, start) -> bool:
        cur = self.con.execute("SELECT 1 FROM clips WHERE campaign=? AND video_url=? AND abs(start-?)<20 "
                               "AND status NOT IN ('error','replaced')",
                               (campaign, video_url, start))
        return cur.fetchone() is not None

    def add(self, **kw) -> int:
        kw.setdefault("created", time.time())
        cols = ",".join(f'"{k}"' for k in kw)
        cur = self.con.execute(f"INSERT OR REPLACE INTO clips ({cols}) VALUES ({','.join('?' * len(kw))})",
                               list(kw.values()))
        self.con.commit()
        return cur.lastrowid

    def ready(self):
        # Paid campaign clips first, Creative Commons (unpaid) clips last; within that, clips naming a well-known
        # creator (priority 1, rule 3 of the reel review) before the rest, oldest first.
        return self.con.execute("SELECT id, campaign, path, caption FROM clips WHERE status='ready' "
                                "ORDER BY (campaign LIKE 'CC - %'), coalesce(priority, 0) DESC, created").fetchall()

    def mark(self, clip_id, status, post_url=None):
        self.con.execute("UPDATE clips SET status=?, post_url=?, posted=? WHERE id=?",
                         (status, post_url, time.time() if status == "posted" else None, clip_id))
        self.con.commit()

    def posts_today(self, utc_offset_hours: float = 5.5) -> int:
        """Campaign posts since local midnight (India time by default). Test/Creative Commons posts don't count."""
        off = utc_offset_hours * 3600
        start = ((time.time() + off) // 86400) * 86400 - off
        return self.con.execute("SELECT count(*) FROM clips WHERE status='posted' AND posted>=? "
                                "AND campaign NOT LIKE 'CC - %'", (start,)).fetchone()[0]

    def posts_since(self, seconds: float) -> int:
        return self.con.execute("SELECT count(*) FROM clips WHERE status='posted' AND posted>?",
                                (time.time() - seconds,)).fetchone()[0]

    def last_post_time(self) -> float:
        r = self.con.execute("SELECT max(posted) FROM clips WHERE status='posted'").fetchone()[0]
        return r or 0.0

    def all(self):
        return self.con.execute('SELECT id, campaign, video_title, start, "end", status, problems, post_url, path, '
                                "views, min_views FROM clips ORDER BY created DESC").fetchall()

    def posted_with_urls(self):
        return self.con.execute("SELECT id, campaign, post_url, min_views FROM clips "
                                "WHERE status='posted' AND post_url IS NOT NULL").fetchall()

    def set_views(self, clip_id, views):
        self.con.execute("UPDATE clips SET views=?, views_checked=? WHERE id=?", (views, time.time(), clip_id))
        self.con.commit()

    def payout_table(self):
        return self.con.execute('SELECT campaign, video_title, post_url, views, min_views FROM clips '
                                "WHERE status='posted' ORDER BY posted DESC").fetchall()

    def video_done(self, campaign, video_url, per_video) -> bool:
        n = self.con.execute("SELECT count(*) FROM clips WHERE campaign=? AND video_url=? "
                             "AND status NOT IN ('error','replaced','skipped')",
                             (campaign, video_url)).fetchone()[0]
        return n >= per_video

    def begin_publication(self, clip_id):
        cur = self.con.execute("UPDATE clips SET status='publishing', submission_pending=1 "
                               "WHERE id=? AND status='ready'", (clip_id,))
        if cur.rowcount != 1:
            raise RuntimeError("Clip already claimed or no longer ready")
        self.con.commit()

    def mark_submitted(self, clip_id, error=None):
        self.con.execute("UPDATE clips SET submitted=?, submit_error=?, submission_pending=? WHERE id=?",
                         (None if error else time.time(), error, int(error is not None), clip_id))
        self.con.commit()

    def last_post_by_campaign(self) -> dict:
        return dict(self.con.execute("SELECT campaign, max(posted) FROM clips WHERE status='posted' GROUP BY campaign"))
