import sqlite3
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from src.dashboard_data import StatusStore, filter_jobs, load_jobs, sync_from_github
from src.db import JobDB
from src.models import Job, ScoreResult


def scored_job(title, score, url, site="linkedin", mode="unbekannt"):
    j = Job(title=title, company="ACME", location="Wien", url=url, site=site, date_posted="2026-11-03")
    j.score = ScoreResult(score=score, begruendung=f"Begründung {title}", passende_skills=["Excel"],
                          fehlende_skills=["SQL"], arbeitsmodell=mode)
    return j


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "jobs.db"
    with JobDB(path) as db:
        db.mark_seen(scored_job("Werkstudent BI", 9, "https://www.linkedin.com/jobs/view/1", mode="remote"),
                     status="scored", notified=True)
        db.mark_seen(scored_job("Praktikum HR", 5, "https://at.indeed.com/viewjob?jk=a", site="indeed"), status="scored")
        db.mark_seen(Job("Senior Dev", "X", "Wien", "https://www.linkedin.com/jobs/view/2", "linkedin"), status="excluded")
    return path


def test_load_jobs_reads_scoring_details(db_path):
    jobs = load_jobs(db_path)
    assert [j.title for j in jobs] == ["Werkstudent BI", "Praktikum HR"] or len(jobs) == 2
    bi = next(j for j in jobs if j.title == "Werkstudent BI")
    assert bi.score == 9 and bi.begruendung == "Begründung Werkstudent BI"
    assert bi.passende_skills == ["Excel"] and bi.fehlende_skills == ["SQL"]
    assert bi.notified and bi.url_key == "linkedin:1"
    assert all(j.title != "Senior Dev" for j in jobs)  # ausgeschlossene nicht anzeigen


def test_load_jobs_missing_file(tmp_path):
    assert load_jobs(tmp_path / "gibtsnicht.db") == []


def test_old_db_is_migrated(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE seen_jobs (id INTEGER PRIMARY KEY, url_key TEXT NOT NULL, tc_key TEXT NOT NULL,
        title TEXT, company TEXT, location TEXT, url TEXT, site TEXT, status TEXT NOT NULL, score INTEGER,
        notified INTEGER NOT NULL DEFAULT 0, first_seen TEXT NOT NULL)""")
    conn.execute("INSERT INTO seen_jobs VALUES (1,'linkedin:5','k','Alt','A','Wien','u','linkedin','scored',8,0,'2026-11-01T06:00:00+00:00')")
    conn.commit(); conn.close()
    assert load_jobs(path)[0].begruendung == ""  # alte DB ohne neue Spalten lesbar
    with JobDB(path) as db:  # Öffnen ergänzt die Spalten
        db.mark_seen(scored_job("Neu", 7, "https://www.linkedin.com/jobs/view/6"), status="scored")
    titles = {j.title: j for j in load_jobs(path)}
    assert titles["Neu"].begruendung == "Begründung Neu" and titles["Alt"].score == 8


def test_status_store_roundtrip(tmp_path, db_path):
    store = StatusStore(tmp_path / "status.db")
    store.set("linkedin:1", status="Beworben")
    store.set("linkedin:1", note="Bewerbung bis 15.11.")
    jobs = store.apply(load_jobs(db_path))
    bi = next(j for j in jobs if j.url_key == "linkedin:1")
    assert bi.status == "Beworben" and bi.note == "Bewerbung bis 15.11."
    other = next(j for j in jobs if j.url_key != "linkedin:1")
    assert other.status == "Neu" and other.note == ""
    with pytest.raises(ValueError):
        store.set("x", status="Quatsch")


def test_filter_jobs(db_path):
    jobs = load_jobs(db_path)
    assert [j.title for j in filter_jobs(jobs, min_score=7)] == ["Werkstudent BI"]
    assert [j.title for j in filter_jobs(jobs, sites=["indeed"])] == ["Praktikum HR"]
    assert [j.title for j in filter_jobs(jobs, text="hr")] == ["Praktikum HR"]
    assert filter_jobs(jobs, statuses=["Beworben"]) == []
    later = datetime.now(timezone.utc) + timedelta(days=10)
    assert filter_jobs(jobs, days=7, now=later) == []
    assert len(filter_jobs(jobs, days=None, now=later)) == 2


def test_sync_from_github(tmp_path, db_path):
    def git(*args, cwd):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)

    remote = tmp_path / "remote.git"
    git("init", "--bare", "-q", str(remote), cwd=tmp_path)
    pub = tmp_path / "pub"
    git("init", "-q", "-b", "state", str(pub), cwd=tmp_path)
    (pub / "jobs.db").write_bytes(db_path.read_bytes())
    git("add", "jobs.db", cwd=pub)
    git("commit", "-qm", "db", cwd=pub)
    git("push", "-q", str(remote), "state", cwd=pub)

    local = tmp_path / "local"
    git("clone", "-q", str(remote), str(local), cwd=tmp_path)
    target = local / "data" / "jobs.db"
    target.parent.mkdir()
    target.write_bytes(b"alt")
    msg = sync_from_github(local, target)
    assert "Stand von GitHub geladen" in msg
    assert len(load_jobs(target)) == 2
    assert (local / "data" / "jobs.db.bak").read_bytes() == b"alt"


def test_sync_without_state_branch(tmp_path):
    subprocess.run(["git", "init", "--bare", "-q", str(tmp_path / "r.git")], check=True)
    subprocess.run(["git", "clone", "-q", str(tmp_path / "r.git"), str(tmp_path / "l")], check=True, capture_output=True)
    with pytest.raises(RuntimeError, match="noch keinen Branch"):
        sync_from_github(tmp_path / "l", tmp_path / "l" / "data" / "jobs.db")


def test_homeoffice_filter(db_path):
    jobs = load_jobs(db_path)
    assert {j.title: j.arbeitsmodell for j in jobs} == {"Werkstudent BI": "remote", "Praktikum HR": "unbekannt"}
    assert [j.title for j in filter_jobs(jobs, homeoffice_only=True)] == ["Werkstudent BI"]
