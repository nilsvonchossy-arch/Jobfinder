from datetime import datetime

from src.models import Job, ScoreResult
from src.notify import build_html, build_subject, build_text


def job(title, score, mode):
    j = Job(title=title, company="ACME", location="Wien", url=f"https://x/{title}", site="linkedin")
    j.score = ScoreResult(score=score, begruendung="b", arbeitsmodell=mode)
    return j


NOW = datetime(2026, 11, 3, 7, 0)


def test_subject():
    assert build_subject(1, NOW) == "1 neuer Job für dich – 03.11.2026"
    assert build_subject(3, NOW) == "3 neue Jobs für dich – 03.11.2026"


def test_homeoffice_badges_and_summary():
    jobs = [job("A", 9, "remote"), job("B", 8, "hybrid"), job("C", 8, "vor_ort")]
    html = build_html(jobs, NOW)
    assert "🏠 Remote" in html and "🏠 Hybrid" in html
    assert "2 davon mit Homeoffice" in html
    text = build_text(jobs, NOW)
    assert "[9/10] A  🏠 Remote" in text and "[8/10] C\n" in text


def test_no_summary_without_homeoffice():
    assert "davon mit Homeoffice" not in build_html([job("C", 8, "vor_ort")], NOW)


# --- Mailversand ------------------------------------------------------------------------------
import smtplib  # noqa: E402

import pytest  # noqa: E402

from src import notify  # noqa: E402
from src.config import Secrets  # noqa: E402

GOOD = Secrets(smtp_user="nils@gmail.com", smtp_pass="abcdefghijklmnop", mail_to="nils@gmail.com")


def test_hints_for_good_secrets_are_empty():
    assert notify.smtp_secret_hints(GOOD) == []


@pytest.mark.parametrize("secrets,needle", [
    (Secrets(smtp_user="nils", smtp_pass="abcdefghijklmnop", mail_to="a@b.c"), "SMTP_USER sieht nicht"),
    (Secrets(smtp_user="nils@gmail.com", smtp_pass="MeinGooglePasswort1!", mail_to="a@b.c"), "16 Buchstaben"),
    (Secrets(smtp_user="nils@gmail.com", smtp_pass="abcd efgh ijkl mnop", mail_to="a@b.c"), "Leerzeichen"),
    (Secrets(smtp_user="nils@gmail.com", smtp_pass="abcdefghijklmnöp", mail_to="a@b.c"), "ASCII"),
    (Secrets(smtp_user="nils@gmail.com", smtp_pass="abcdefghijklmnop", mail_to="nils"), "MAIL_TO"),
])
def test_hints_detect_problems_without_leaking(secrets, needle):
    hints = " ".join(notify.smtp_secret_hints(secrets))
    assert needle in hints
    assert (secrets.smtp_pass or "") not in hints  # Passwort selbst nie ausgeben


class FakeSMTP:
    """Simuliert smtplib.SMTP/SMTP_SSL; Verhalten pro Port steuerbar."""
    behavior: dict = {}
    sent: list = []

    def __init__(self, host, port, **kw):
        self.port = port
        mode = self.behavior.get(port, "ok")
        if mode == "connect_fail":
            raise ConnectionRefusedError("refused")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self):
        pass

    def starttls(self, **kw):
        pass

    def login(self, user, pw):
        mode = self.behavior.get(self.port, "ok")
        if mode == "disconnect":
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        if mode == "auth":
            raise smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")

    def send_message(self, msg):
        FakeSMTP.sent.append((self.port, msg["Subject"]))


@pytest.fixture
def fake_smtp(monkeypatch):
    FakeSMTP.behavior, FakeSMTP.sent = {}, []
    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


def test_send_ok_on_465(fake_smtp):
    notify.send_mail("S", [job("A", 9, "remote")], NOW, GOOD)
    assert fake_smtp.sent == [(465, "S")]


def test_fallback_to_587_on_disconnect(fake_smtp):
    fake_smtp.behavior = {465: "disconnect"}
    notify.send_mail("S", [job("A", 9, "remote")], NOW, GOOD)
    assert fake_smtp.sent == [(587, "S")]


def test_disconnect_on_both_ports_gives_clear_error(fake_smtp):
    fake_smtp.behavior = {465: "disconnect", 587: "disconnect"}
    bad = Secrets(smtp_user="nils@gmail.com", smtp_pass="MeinPasswort", mail_to="nils@gmail.com")
    with pytest.raises(notify.MailError) as exc:
        notify.send_mail("S", [job("A", 9, "remote")], NOW, bad)
    assert "Verbindung bei der Anmeldung beendet" in str(exc.value) and "16 Buchstaben" in str(exc.value)
    assert "MeinPasswort" not in str(exc.value)


def test_auth_error_not_retried_and_explained(fake_smtp):
    fake_smtp.behavior = {465: "auth"}
    with pytest.raises(notify.MailError, match="Anmeldung abgelehnt \\(535\\)"):
        notify.send_mail("S", [job("A", 9, "remote")], NOW, GOOD)
    assert fake_smtp.sent == []


def test_test_notification_via_smtp(fake_smtp):
    notify.send_test_notification("smtp", NOW, GOOD)
    assert fake_smtp.sent and fake_smtp.sent[0][1].startswith("Jobfinder: Test-Benachrichtigung")


def test_diagnose_reports_reply_per_port(fake_smtp, monkeypatch):
    class Diag(FakeSMTP):
        esmtp_features = {"auth": " LOGIN PLAIN XOAUTH2"}
    Diag.behavior = {465: "auth", 587: "disconnect"}
    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", Diag)
    monkeypatch.setattr(notify.smtplib, "SMTP", Diag)
    lines = notify.diagnose_gmail()
    assert "Port 465" in lines[0] and "535" in lines[0] and "LOGIN PLAIN" in lines[0]
    assert "Port 587" in lines[1] and "blockiert" in lines[1]



# --- GitHub-Issue ------------------------------------------------------------------------------
import io  # noqa: E402
import json as _json  # noqa: E402
import urllib.error  # noqa: E402

GH = Secrets(github_token="t", github_repository="me/Jobfinder", github_owner="me")


def test_markdown_escapes_and_neutralizes_mentions():
    j = job("Werkstudent [KI] @firma", 9, "remote")
    j.url = "https://x.y/job(1)"
    md = notify.build_markdown([j], NOW)
    assert "\\[KI\\]" in md and "@\u200bfirma" in md and "@firma" not in md
    assert "(https://x.y/job%281%29)" in md
    assert "🏠 Remote" in md and "**9/10**" in md


def test_markdown_truncates_very_long_bodies():
    jobs = [job(f"Stelle {i}", 8, "hybrid") for i in range(400)]
    for j in jobs:
        j.score.begruendung = "x" * 400
    md = notify.build_markdown(jobs, NOW)
    assert len(md) <= notify.MAX_ISSUE_BODY + 500 and "weitere Treffer" in md


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(code):
    return urllib.error.HTTPError("u", code, "err", {}, io.BytesIO(b"{}"))


def test_create_issue_assigns_owner(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout):
        calls.append((req.full_url, _json.loads(req.data), req.get_header("Authorization")))
        return FakeResponse(b'{"html_url": "https://github.com/me/Jobfinder/issues/1"}')
    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_urlopen)
    url = notify.create_github_issue("T", "B", GH)
    assert url.endswith("/issues/1")
    assert calls[0][0] == "https://api.github.com/repos/me/Jobfinder/issues"
    assert calls[0][1] == {"title": "T", "body": "B", "assignees": ["me"]} and calls[0][2] == "Bearer t"


def test_create_issue_retries_without_assignee_on_422(monkeypatch):
    payloads = []

    def fake_urlopen(req, timeout):
        payloads.append(_json.loads(req.data))
        if len(payloads) == 1:
            raise _http_error(422)
        return FakeResponse(b'{"html_url": "u"}')
    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_urlopen)
    assert notify.create_github_issue("T", "B", GH) == "u"
    assert "assignees" not in payloads[1]


def test_create_issue_permission_error_is_explained(monkeypatch):
    def fake_urlopen(req, timeout):
        raise _http_error(403)
    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(notify.NotifyError, match="issues: write"):
        notify.create_github_issue("T", "B", GH)


def test_missing_config():
    assert notify.missing_config("github_issue", GH) is None
    assert "GitHub Actions" in notify.missing_config("github_issue", Secrets())
    assert notify.missing_config("smtp", GOOD) is None
    assert "SMTP_USER" in notify.missing_config("smtp", Secrets())


def test_deliver_dispatches(monkeypatch, fake_smtp):
    monkeypatch.setattr(notify, "create_github_issue", lambda title, body, s: f"https://issue/{title}")
    assert notify.deliver("github_issue", [job("A", 9, "remote")], NOW, GH).startswith("GitHub-Issue https://issue/1 neuer Job")
    assert notify.deliver("smtp", [job("A", 9, "remote")], NOW, GOOD) == "Mail an nils@gmail.com"
