"""Scraping über python-jobspy – pro Börse und Suchbegriff isoliert, mit Pausen."""
from __future__ import annotations

import logging
import math
import os
import random
import time
from dataclasses import dataclass

from .config import Config
from .filters import clean_title
from .models import Job

log = logging.getLogger(__name__)

RETRY_PAUSE_SECONDS = (20.0, 35.0)  # Pause vor dem einen Wiederholungsversuch nach HTTP 429
GOOGLE_MAX_EMPTY = 2                 # Google Jobs nach so vielen leeren Antworten in Folge auslassen


class _JobspyErrorCapture(logging.Handler):
    """jobspy loggt Fehler wie 429/'blocked' nur, statt Exceptions zu werfen – hier einsammeln."""

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _clean(value) -> str:
    """NaN/None -> '' (pandas liefert fehlende Werte als float('nan'))."""
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return str(value).strip()


def _to_bool(value) -> bool | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return bool(value)


@dataclass(frozen=True)
class Search:
    site: str
    term: str
    location: str
    results_wanted: int
    distance: int | None = None
    remote: bool = False

    @property
    def label(self) -> str:
        return f"'{self.term}'" + (f" remote {self.location}" if self.remote else "")


def build_searches(cfg: Config) -> list[Search]:
    """Alle Suchen eines Laufs: Ort × Begriffe × Börsen, danach optional die Remote-Suche (nur LinkedIn).

    LinkedIn hat in der öffentlichen Suche keinen Remote-Filter. Die Remote-Suche läuft deshalb landesweit mit
    "remote" im Suchbegriff; echte Remote-Stellen filtert danach filters.remote_ok() heraus.
    """
    searches = [
        Search(site, term, cfg.location, cfg.results_wanted, distance=cfg.distance_miles)
        for term in cfg.search_terms
        for site in cfg.sites
    ]
    rs = cfg.remote_search
    if rs and "linkedin" in cfg.sites:
        searches += [
            Search("linkedin", term, loc, rs.results_wanted, remote=True)
            for loc in rs.locations
            for term in rs.terms
        ]
    return searches


def _scrape_one(search: Search, cfg: Config) -> list[Job]:
    from jobspy import scrape_jobs  # Import hier, damit Tests ohne Netzwerk-Abhängigkeiten laufen

    site, term = search.site, search.term
    kwargs = dict(
        site_name=[site],
        search_term=term,
        location=search.location,
        results_wanted=search.results_wanted,
        hours_old=cfg.hours_old,
        country_indeed=cfg.country_indeed,
        fetch_description=True,  # LinkedIn: volle Beschreibung, nötig fürs Scoring
        verbose=0,
    )
    if search.distance is not None:
        kwargs["distance"] = search.distance
    if site == "google":
        # Google Jobs braucht einen natürlichsprachigen Suchstring
        city = search.location.split(",")[0].strip()
        kwargs["google_search_term"] = f"{term} jobs near {city} since yesterday"
    ca_cert = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE")
    if ca_cert:
        kwargs["ca_cert"] = ca_cert

    df = scrape_jobs(**kwargs)
    jobs: list[Job] = []
    for row in df.to_dict(orient="records"):
        title, url = clean_title(_clean(row.get("title"))), _clean(row.get("job_url"))
        if not title or not url:
            continue
        jobs.append(
            Job(
                title=title,
                company=_clean(row.get("company")),
                location=_clean(row.get("location")),
                url=url,
                site=_clean(row.get("site")) or site,
                description=_clean(row.get("description")),
                date_posted=_clean(row.get("date_posted")),
                job_type=_clean(row.get("job_type")),
                is_remote=_to_bool(row.get("is_remote")),
                search_term=term,
                from_remote_search=search.remote,
            )
        )
    return jobs


def scrape_all(cfg: Config) -> tuple[list[Job], dict[str, int], list[str]]:
    """Scrapt alle Börsen × Suchbegriffe.

    Gibt (jobs, anzahl_pro_boerse, fehlerliste) zurück. Fehler einer Börse brechen den
    Lauf nicht ab. Blockt eine Börse (z. B. HTTP 429), wird sie für den Rest des Laufs
    übersprungen.
    """
    all_jobs: list[Job] = []
    counts: dict[str, int] = {s: 0 for s in cfg.sites}
    errors: list[str] = []
    skipped: set[str] = set()
    google_empty = 0
    first = True

    capture = _JobspyErrorCapture()
    jobspy_logger = logging.getLogger("jobspy")
    jobspy_logger.addHandler(capture)
    try:
        for search in build_searches(cfg):
            site = search.site
            if site in skipped:
                continue
            if not first:
                time.sleep(random.uniform(*cfg.pause_seconds))
            first = False

            jobs, problem = _scrape_with_retry(search, cfg, capture)
            counts[site] += len(jobs)
            all_jobs.extend(jobs)
            log.info("%-8s %-40s -> %3d Stellen", site, search.label, len(jobs))
            if problem:
                errors.append(f"{site} / {search.label}: {problem}")
                if "blocked" in problem or "403" in problem:
                    log.warning("%s blockt weiterhin – überspringe die Börse für den Rest des Laufs", site)
                    skipped.add(site)

            if site == "google":
                google_empty = google_empty + 1 if not jobs else 0
                if google_empty >= GOOGLE_MAX_EMPTY:
                    log.info("Google Jobs liefert nichts – lasse es für den Rest des Laufs aus")
                    skipped.add("google")
    finally:
        jobspy_logger.removeHandler(capture)
    return all_jobs, counts, errors


def _scrape_with_retry(search: Search, cfg: Config, capture: _JobspyErrorCapture) -> tuple[list[Job], str | None]:
    """Ein Aufruf + bei 429/Block genau ein Wiederholungsversuch. Gibt (jobs, problem) zurück."""
    for attempt in (1, 2):
        capture.messages.clear()
        try:
            jobs = _scrape_one(search, cfg)
        except Exception as exc:  # noqa: BLE001 – eine Börse darf den Lauf nicht abbrechen
            return [], f"{type(exc).__name__}: {str(exc)[:200]}"
        problem = "; ".join(dict.fromkeys(capture.messages)) or None
        rate_limited = problem is not None and ("429" in problem or "blocked" in problem)
        if rate_limited and not jobs and attempt == 1:
            pause = random.uniform(*RETRY_PAUSE_SECONDS)
            log.warning("%s: %s – neuer Versuch in %.0f s", search.site, problem, pause)
            time.sleep(pause)
            continue
        if problem and jobs:
            # Teilergebnis (z. B. 429 beim Laden einzelner Beschreibungen) – nur loggen
            log.debug("%s / %s: %s (aber %d Stellen erhalten)", search.site, search.label, problem, len(jobs))
            return jobs, None
        return jobs, problem
    return [], problem
