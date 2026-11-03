"""Datenzugriff fürs lokale Dashboard: Jobs lesen, eigenen Status speichern, DB von GitHub holen."""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

STATUSES = ["Neu", "Gemerkt", "Beworben", "Gespräch", "Absage", "Uninteressant"]
DEFAULT_STATUS = "Neu"


@dataclass
class JobRow:
    url_key: str
    title: str
    company: str
    location: str
    url: str
    site: str
    score: int | None
    begruendung: str
    passende_skills: list[str]
    fehlende_skills: list[str]
    first_seen: datetime
    date_posted: str
    notified: bool
    arbeitsmodell: str = "unbekannt"
    status: str = DEFAULT_STATUS
    note: str = ""


def _json_list(value: str | None) -> list[str]:
    if not value:
        return []
    try:
        data = json.loads(value)
    except json.JSONDecodeError:
        return []
    return [str(x) for x in data] if isinstance(data, list) else []


def load_jobs(db_path: str | Path) -> list[JobRow]:
    """Alle bewerteten Jobs, neueste zuerst. Ausgeschlossene/fehlgeschlagene werden nicht angezeigt."""
    path = Path(db_path)
    if not path.exists():
        return []
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(seen_jobs)")}
        if not cols:
            return []
        extra = [c for c in ("begruendung", "passende_skills", "fehlende_skills", "date_posted", "arbeitsmodell")
                 if c in cols]
        select = ", ".join(["url_key", "title", "company", "location", "url", "site", "score", "notified", "first_seen", *extra])
        rows = conn.execute(
            f"SELECT {select} FROM seen_jobs WHERE status = 'scored' ORDER BY first_seen DESC, score DESC"
        ).fetchall()
    finally:
        conn.close()

    jobs = []
    seen_keys: set[str] = set()
    for r in rows:
        d = dict(r)
        key = d["url_key"] or d["url"]
        if key in seen_keys:  # Widget-Keys im Dashboard müssen eindeutig sein
            continue
        seen_keys.add(key)
        jobs.append(JobRow(
            url_key=key,
            title=d["title"] or "",
            company=d["company"] or "",
            location=d["location"] or "",
            url=d["url"] or "",
            site=d["site"] or "",
            score=d["score"],
            begruendung=d.get("begruendung") or "",
            passende_skills=_json_list(d.get("passende_skills")),
            fehlende_skills=_json_list(d.get("fehlende_skills")),
            first_seen=datetime.fromisoformat(d["first_seen"]),
            date_posted=d.get("date_posted") or "",
            notified=bool(d["notified"]),
            arbeitsmodell=d.get("arbeitsmodell") or "unbekannt",
        ))
    return jobs


class StatusStore:
    """Eigener Status + Notiz pro Stelle. Liegt nur lokal (nicht im Repo, nicht auf GitHub)."""

    def __init__(self, path: str | Path):
        path = str(path)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS job_status (
                   url_key    TEXT PRIMARY KEY,
                   status     TEXT NOT NULL,
                   note       TEXT NOT NULL DEFAULT '',
                   updated_at TEXT NOT NULL
               )"""
        )
        self.conn.commit()

    def all(self) -> dict[str, tuple[str, str]]:
        return {k: (s, n) for k, s, n in self.conn.execute("SELECT url_key, status, note FROM job_status")}

    def set(self, url_key: str, status: str | None = None, note: str | None = None) -> None:
        if status is not None and status not in STATUSES:
            raise ValueError(f"Unbekannter Status: {status}")
        cur_status, cur_note = self.all().get(url_key, (DEFAULT_STATUS, ""))
        self.conn.execute(
            """INSERT INTO job_status (url_key, status, note, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(url_key) DO UPDATE SET status = excluded.status, note = excluded.note,
                                                  updated_at = excluded.updated_at""",
            (url_key, status if status is not None else cur_status, note if note is not None else cur_note,
             datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
        self.conn.commit()

    def apply(self, jobs: list[JobRow]) -> list[JobRow]:
        stored = self.all()
        for j in jobs:
            j.status, j.note = stored.get(j.url_key, (DEFAULT_STATUS, ""))
        return jobs


def job_to_dict(j: JobRow) -> dict:
    return {
        "id": j.url_key, "title": j.title, "company": j.company, "location": j.location, "url": j.url,
        "site": j.site, "score": j.score, "begruendung": j.begruendung,
        "passende_skills": j.passende_skills, "fehlende_skills": j.fehlende_skills,
        "first_seen": j.first_seen.isoformat(), "date_posted": j.date_posted, "notified": j.notified,
        "arbeitsmodell": j.arbeitsmodell, "status": j.status, "note": j.note,
    }


def last_run(db_path: str | Path) -> dict | None:
    """Kennzahlen des letzten Laufs aus der Tabelle runs (oder None)."""
    path = Path(db_path)
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT run_date, n_new, n_scored, n_hits FROM runs ORDER BY run_date DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    if not row:
        return None
    return {"date": row[0], "new": row[1], "scored": row[2], "hits": row[3]}


def sync_from_github(repo_dir: str | Path, target: str | Path, branch: str = "state") -> str:
    """Holt jobs.db vom Branch `state` und ersetzt die lokale Kopie (alte wird als .bak gesichert).

    Gibt eine kurze Erfolgsmeldung zurück, wirft RuntimeError mit verständlicher Meldung bei Fehlern.
    """
    repo_dir, target = Path(repo_dir), Path(target)

    def git(*args: str, binary: bool = False):
        try:
            res = subprocess.run(["git", *args], cwd=repo_dir, capture_output=True, timeout=60)
        except FileNotFoundError:
            raise RuntimeError("git ist nicht installiert oder nicht im PATH.") from None
        except subprocess.TimeoutExpired:
            raise RuntimeError("Zeitüberschreitung beim Zugriff auf GitHub.") from None
        if res.returncode != 0:
            raise RuntimeError(res.stderr.decode(errors="replace").strip() or f"git {' '.join(args)} fehlgeschlagen")
        return res.stdout if binary else res.stdout.decode(errors="replace")

    try:
        git("fetch", "--quiet", "origin", branch)
    except RuntimeError as exc:
        if "couldn't find remote ref" in str(exc):
            raise RuntimeError(
                f"Auf GitHub gibt es noch keinen Branch '{branch}'. Er entsteht beim ersten echten Lauf des Workflows."
            ) from None
        raise
    data = git("show", f"origin/{branch}:jobs.db", binary=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.copy2(target, target.with_suffix(target.suffix + ".bak"))
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(target)
    stamp = git("log", "-1", "--format=%cd", "--date=format:%d.%m.%Y %H:%M", f"origin/{branch}").strip()
    return f"Stand von GitHub geladen (letzte Aktualisierung: {stamp})."
