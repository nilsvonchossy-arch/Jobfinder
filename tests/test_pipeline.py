"""End-to-End-Test von main.py mit gemocktem Scraper, LLM und SMTP."""
import json
from datetime import datetime

import pytest

import main as app
from src.models import Job
from tests.fakes import FakeClient


def jobs():
    return [
        Job("Werkstudent Data Analytics (m/w/d)", "ACME GmbH", "Wien", "https://www.linkedin.com/jobs/view/1", "linkedin", "SQL, Python"),
        Job("Werkstudent Data Analytics", "ACME", "Wien", "https://at.indeed.com/viewjob?jk=a", "indeed", "SQL, Python, Power BI"),
        Job("Senior Data Engineer", "BigCorp", "Wien", "https://www.linkedin.com/jobs/view/2", "linkedin", "10 Jahre"),
        Job("Praktikum Marketing", "Foo AG", "Wien", "https://www.linkedin.com/jobs/view/3", "linkedin", "Social Media"),
    ]


def answer(kwargs):
    from tests.fakes import make_response
    text = kwargs["messages"][0]["content"]
    score = 9 if "Data Analytics" in text else 4
    return make_response(json.dumps({"score": score, "begruendung": "Test", "passende_skills": [], "fehlende_skills": []}))


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cv = tmp_path / "cv.md"
    cv.write_text("CV")
    cfg.write_text(
        f"search_terms: [x]\nexclude_words: [Senior]\ncv_path: {cv}\ndb_path: {tmp_path / 'jobs.db'}\n"
        "send_after_hour: 0\n"
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("SMTP_USER", "me@gmail.com")
    monkeypatch.setenv("SMTP_PASS", "pw")
    monkeypatch.setenv("MAIL_TO", "me@gmail.com")
    monkeypatch.setattr(app, "scrape_all", lambda c: (jobs(), {"linkedin": 3, "indeed": 1}, []))
    client = FakeClient([answer] * 20)
    import src.score
    orig_init = src.score.Scorer.__init__
    monkeypatch.setattr(src.score.Scorer, "__init__",
                        lambda self, c, cv, key, client_=None: orig_init(self, c, cv, key, client=client))
    sent = []
    import src.notify
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPOSITORY", "me/Jobfinder")

    def fake_deliver(via, hits, now, s):
        sent.append((src.notify.build_subject(len(hits), now), hits))
        return "test"
    monkeypatch.setattr(src.notify, "deliver", fake_deliver)
    monkeypatch.chdir(tmp_path)
    return {"cfg": str(cfg), "client": client, "sent": sent, "tmp": tmp_path}


def test_real_run_sends_mail_and_dedups(env):
    assert app.main(["--config", env["cfg"], "--force"]) == 0
    # 4 Jobs -> 1 Duplikat (LinkedIn/Indeed) + 1 "Senior" ausgeschlossen -> 2 bewertet
    assert len(env["client"].requests) == 2
    assert len(env["sent"]) == 1
    subject, hits = env["sent"][0]
    assert subject.startswith("1 neuer Job für dich – ")
    assert hits[0].title.startswith("Werkstudent Data Analytics")

    # Begründung + Skills landen in der DB (fürs Dashboard)
    from src.dashboard_data import load_jobs
    stored = load_jobs(env["tmp"] / "jobs.db")
    assert len(stored) == 2 and all(j.begruendung == "Test" for j in stored)

    # Zweiter Lauf: alles schon gesehen -> kein LLM-Aufruf, keine Mail
    assert app.main(["--config", env["cfg"], "--force"]) == 0
    assert len(env["client"].requests) == 2
    assert len(env["sent"]) == 1


def test_second_run_same_day_is_skipped_without_force(env):
    assert app.main(["--config", env["cfg"]]) == 0
    n = len(env["client"].requests)
    assert app.main(["--config", env["cfg"]]) == 0  # heute schon gelaufen -> sofort Ende
    assert len(env["client"].requests) == n


def test_dry_run_no_mail_no_db_writes(env, capsys):
    assert app.main(["--config", env["cfg"], "--dry-run"]) == 0
    assert app.main(["--config", env["cfg"], "--dry-run"]) == 0
    assert len(env["client"].requests) == 4  # beide Läufe bewerten erneut, DB unverändert
    assert env["sent"] == []
    assert "DRY RUN" in capsys.readouterr().out
    assert (env["tmp"] / "preview.html").exists()


def test_no_mail_when_no_hits(env, monkeypatch):
    monkeypatch.setattr(app, "scrape_all", lambda c: (jobs()[3:], {}, []))
    assert app.main(["--config", env["cfg"], "--force"]) == 0
    assert env["sent"] == []


def test_mail_failure_keeps_hits_for_next_run(env, monkeypatch):
    import src.notify

    def boom(*a, **k):
        raise src.notify.NotifyError("kaputt")

    monkeypatch.setattr(src.notify, "deliver", boom)
    assert app.main(["--config", env["cfg"], "--force"]) == 1
    from src.db import JobDB
    with JobDB(env["tmp"] / "jobs.db") as db:
        assert db.count_seen() == 1          # nur die ausgeschlossene "Senior"-Stelle
        assert not db.has_run_on(app.datetime.now(app.VIENNA).date().isoformat())
    # nächster Lauf (Mail geht wieder): Treffer werden erneut bewertet und gemeldet
    monkeypatch.setattr(src.notify, "deliver", lambda via, hits, now, s: env["sent"].append(("x", hits)) or "ok")
    assert app.main(["--config", env["cfg"], "--force"]) == 0
    assert len(env["sent"]) == 1


def test_test_notification_flag(env, monkeypatch):
    import src.notify
    calls = []
    monkeypatch.setattr(src.notify, "send_test_notification", lambda via, now, s: calls.append(via) or "ok")
    assert app.main(["--config", env["cfg"], "--test-notification"]) == 0
    assert app.main(["--config", env["cfg"], "--test-mail"]) == 0   # alter Name funktioniert weiter
    assert calls == ["github_issue", "github_issue"]
    assert env["client"].requests == []      # keine Suche, kein LLM


def test_real_run_without_github_token_stops_early(env, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN")
    assert app.main(["--config", env["cfg"], "--force"]) == 2
    assert env["client"].requests == []      # bricht vor Suche und LLM ab


def test_rescore_reevaluates_and_replaces_rows(env):
    assert app.main(["--config", env["cfg"], "--force"]) == 0
    assert len(env["client"].requests) == 2 and len(env["sent"]) == 1
    # normaler zweiter Lauf: nichts Neues
    assert app.main(["--config", env["cfg"], "--force"]) == 0
    assert len(env["client"].requests) == 2
    # Neubewertung: beide bewerteten Stellen erneut, Treffer erneut gemeldet, keine doppelten Zeilen
    assert app.main(["--config", env["cfg"], "--force", "--rescore", "--hours-old", "72"]) == 0
    assert len(env["client"].requests) == 4 and len(env["sent"]) == 2
    from src.db import JobDB
    with JobDB(env["tmp"] / "jobs.db") as db:
        assert db.count_seen() == 3   # 2 bewertet + 1 ausgeschlossen, nicht 5


def test_hours_old_override(env, monkeypatch):
    seen = []
    monkeypatch.setattr(app, "scrape_all", lambda c: seen.append(c.hours_old) or ([], {}, []))
    assert app.main(["--config", env["cfg"], "--force", "--hours-old", "72"]) == 0
    assert seen == [72]
