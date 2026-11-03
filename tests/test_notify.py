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
