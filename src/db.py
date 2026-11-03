"""SQLite-Speicher für bereits gesehene Jobs und Läufe."""
from __future__ import annotations

import json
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

# Spalten, die später dazugekommen sind (für das Dashboard). Alte DBs werden beim Öffnen ergänzt.
EXTRA_COLUMNS = {
    "begruendung": "TEXT",
    "passende_skills": "TEXT",   # JSON-Liste
    "fehlende_skills": "TEXT",   # JSON-Liste
    "date_posted": "TEXT",
    "job_type": "TEXT",
    "is_remote": "INTEGER",
    "search_term": "TEXT",
    "arbeitsmodell": "TEXT",
}


class JobDB:
    def __init__(self, path: str | Path):
        path = str(path)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        existing = {row[1] for row in self.conn.execute("PRAGMA table_info(seen_jobs)")}
        for name, sql_type in EXTRA_COLUMNS.items():
            if name not in existing:
                self.conn.execute(f"ALTER TABLE seen_jobs ADD COLUMN {name} {sql_type}")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "JobDB":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- Jobs -------------------------------------------------------------
    def is_seen(self, job: Job, ignore_scored: bool = False) -> bool:
        """Schon gesehen? Mit ignore_scored zählen nur ausgeschlossene Stellen (für eine Neubewertung)."""
        url_key, tc_key = job_keys(job)
        status_filter = " AND status = 'excluded'" if ignore_scored else ""
        row = self.conn.execute(
            "SELECT 1 FROM seen_jobs WHERE ((url_key = ? AND url_key != '') OR tc_key = ?)" + status_filter + " LIMIT 1",
            (url_key, tc_key),
        ).fetchone()
        return row is not None

    def forget(self, job: Job) -> int:
        """Entfernt bisherige Bewertungen dieser Stelle (vor einer Neubewertung). Gibt die Anzahl Zeilen zurück."""
        url_key, tc_key = job_keys(job)
        cur = self.conn.execute(
            "DELETE FROM seen_jobs WHERE ((url_key = ? AND url_key != '') OR tc_key = ?) AND status != 'excluded'",
            (url_key, tc_key),
        )
        self.conn.commit()
        return cur.rowcount

    def mark_seen(self, job: Job, status: str, score: int | None = None, notified: bool = False) -> None:
        url_key, tc_key = job_keys(job)
        s = job.score
        if score is None and s is not None:
            score = s.score
        self.conn.execute(
            """INSERT INTO seen_jobs
               (url_key, tc_key, title, company, location, url, site, status, score, notified, first_seen,
                begruendung, passende_skills, fehlende_skills, date_posted, job_type, is_remote, search_term,
                arbeitsmodell)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                url_key, tc_key, job.title, job.company, job.location, job.url, job.site,
                status, score, int(notified), datetime.now(timezone.utc).isoformat(timespec="seconds"),
                s.begruendung if s else None,
                json.dumps(s.passende_skills, ensure_ascii=False) if s else None,
                json.dumps(s.fehlende_skills, ensure_ascii=False) if s else None,
                job.date_posted or None, job.job_type or None,
                None if job.is_remote is None else int(job.is_remote), job.search_term or None,
                s.arbeitsmodell if s else None,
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
