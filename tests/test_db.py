from src.db import JobDB
from src.models import Job


def job(title="Werkstudent Data (m/w/d)", company="ACME GmbH", url="https://www.linkedin.com/jobs/view/123"):
    return Job(title=title, company=company, location="Wien", url=url, site="linkedin")


def test_unseen_then_seen_by_url():
    db = JobDB(":memory:")
    assert not db.is_seen(job())
    db.mark_seen(job(), status="scored", score=8)
    assert db.is_seen(job(title="Ganz anderer Titel", company="Andere Firma"))  # gleiche URL


def test_seen_by_title_company_on_other_board():
    db = JobDB(":memory:")
    db.mark_seen(job(), status="scored", score=5)
    other_board = job(title="Werkstudent Data", company="ACME", url="https://at.indeed.com/viewjob?jk=zzz")
    assert db.is_seen(other_board)


def test_different_job_not_seen():
    db = JobDB(":memory:")
    db.mark_seen(job(), status="excluded")
    assert not db.is_seen(job(title="Praktikum Marketing", url="https://www.linkedin.com/jobs/view/999"))


def test_runs():
    db = JobDB(":memory:")
    assert not db.has_run_on("2026-11-03")
    db.record_run("2026-11-03", 10, 5, 4, 1)
    assert db.has_run_on("2026-11-03")
    assert not db.has_run_on("2026-11-04")


def test_persists_to_file(tmp_path):
    path = tmp_path / "sub" / "jobs.db"
    with JobDB(path) as db:
        db.mark_seen(job(), status="scored", score=9, notified=True)
    with JobDB(path) as db:
        assert db.is_seen(job())
        assert db.count_seen() == 1
