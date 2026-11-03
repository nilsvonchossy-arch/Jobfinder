"""SQLite-Speicher für bereits gesehene Jobs und Läufe."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .filters import job_keys
from .models import Job

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen_jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    url_key     TEXT NOT NULL,
    tc_key      TEXT NOT NULL,
    title       TEXT,
    company     TEXT,
    location    TEXT,
    url         TEXT,
    site        TEXT,
    status      TEXT NOT NULL,          -- scored | excluded | score_failed
    score       INTEGER,
    notified    INTEGER NOT NULL DEFAULT 0,
    first_seen  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_seen_url ON seen_jobs(url_key);
CREATE INDEX IF NOT EXISTS idx_seen_tc  ON seen_jobs(tc_key);

CREATE TABLE IF NOT EXISTS runs (
    run_date     TEXT PRIMARY KEY,      -- Datum in Wiener Zeit (YYYY-MM-DD)
    finished_at  TEXT NOT NULL,
    n_scraped    INTEGER,
    n_new        INTEGER,
    n_scored     INTEGER,
    n_hits       INTEGER
);
"""


class JobDB:
    def __init__(self, path: str | Path):
        path = str(path)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "JobDB":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- Jobs -------------------------------------------------------------
    def is_seen(self, job: Job) -> bool:
        url_key, tc_key = job_keys(job)
        row = self.conn.execute(
            "SELECT 1 FROM seen_jobs WHERE (url_key = ? AND url_key != '') OR tc_key = ? LIMIT 1",
            (url_key, tc_key),
        ).fetchone()
        return row is not None

    def mark_seen(self, job: Job, status: str, score: int | None = None, notified: bool = False) -> None:
        url_key, tc_key = job_keys(job)
        self.conn.execute(
            """INSERT INTO seen_jobs
               (url_key, tc_key, title, company, location, url, site, status, score, notified, first_seen)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                url_key, tc_key, job.title, job.company, job.location, job.url, job.site,
                status, score, int(notified), datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        self.conn.commit()

    def count_seen(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM seen_jobs").fetchone()[0]

    # --- Läufe ------------------------------------------------------------
    def has_run_on(self, run_date: str) -> bool:
        return self.conn.execute("SELECT 1 FROM runs WHERE run_date = ?", (run_date,)).fetchone() is not None

    def record_run(self, run_date: str, n_scraped: int, n_new: int, n_scored: int, n_hits: int) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO runs (run_date, finished_at, n_scraped, n_new, n_scored, n_hits)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (run_date, datetime.now(timezone.utc).isoformat(timespec="seconds"), n_scraped, n_new, n_scored, n_hits),
        )
        self.conn.commit()
