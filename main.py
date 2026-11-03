"""Job-Agent: scrapen -> vorfiltern -> mit Claude bewerten -> Mail.

Beispiele:
    python main.py --dry-run --no-score --csv jobs.csv   # nur scrapen, CSV schreiben
    python main.py --dry-run --limit 5                   # scrapen + 5 Jobs bewerten, Konsole
    python main.py                                       # echter Lauf (Mail + DB-Update)
"""
from __future__ import annotations

import argparse
import csv
import logging
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from src.config import load_config, load_cv, load_secrets
from src.db import JobDB
from src.filters import build_exclude_regex, dedup_in_run, excluded_word, remote_ok
from src.models import WORK_MODE_RANK, Job
from src.scrape import scrape_all

VIENNA = ZoneInfo("Europe/Vienna")
log = logging.getLogger("jobfinder")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Täglicher Job-Agent (Werkstudent/Praktikum)")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--dry-run", action="store_true",
                   help="Keine Mail, keine DB-Änderung; Ergebnis in der Konsole")
    p.add_argument("--force", action="store_true",
                   help="Uhrzeit- und 'heute schon gelaufen'-Prüfung ignorieren")
    p.add_argument("--no-score", action="store_true", help="Nur scrapen und filtern, kein LLM")
    p.add_argument("--limit", type=int, default=None, help="Max. Anzahl Jobs fürs Scoring (überschreibt Config)")
    p.add_argument("--hours-old", type=int, default=None, help="Zeitraum in Stunden (überschreibt hours_old)")
    p.add_argument("--rescore", action="store_true",
                   help="Bereits bewertete Stellen erneut bewerten (z. B. nach geänderten Präferenzen)")
    p.add_argument("--csv", metavar="PFAD", help="Neue Jobs (nach Vorfilter) als CSV speichern")
    p.add_argument("--preview", metavar="PFAD", default=None,
                   help="HTML-Mail zusätzlich als Datei speichern (bei --dry-run Default: preview.html)")
    p.add_argument("--test-notification", "--test-mail", dest="test_notification", action="store_true",
                   help="Nur eine Test-Benachrichtigung schicken (Issue bzw. Mail), keine Suche")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("JobSpy", "jobspy", "httpx", "urllib3", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING if not verbose else logging.INFO)


def write_csv(path: str, jobs: list[Job]) -> None:
    fields = ["site", "title", "company", "location", "date_posted", "job_type", "is_remote",
              "search_term", "url", "score", "begruendung", "description_chars"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for j in jobs:
            w.writerow({
                "site": j.site, "title": j.title, "company": j.company, "location": j.location,
                "date_posted": j.date_posted, "job_type": j.job_type, "is_remote": j.is_remote,
                "search_term": j.search_term, "url": j.url,
                "score": j.score.score if j.score else "",
                "begruendung": j.score.begruendung if j.score else "",
                "description_chars": len(j.description or ""),
            })
    log.info("CSV gespeichert: %s (%d Zeilen)", path, len(jobs))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    setup_logging(args.verbose)
    cfg = load_config(args.config)
    if args.hours_old:
        cfg.hours_old = args.hours_old
    secrets = load_secrets()
    now = datetime.now(VIENNA)
    today = now.date().isoformat()

    if args.test_notification:
        from src.notify import NotifyError, diagnose_gmail, missing_config, send_test_notification

        problem = missing_config(cfg.notify_via, secrets)
        if problem:
            log.error("%s", problem)
            return 2
        try:
            where = send_test_notification(cfg.notify_via, now, secrets)
        except NotifyError as exc:
            log.error("%s", exc)
            if cfg.notify_via == "smtp":
                log.info("Diagnose (Anmeldeversuch mit absichtlich falschem Fantasie-Konto):")
                for line in diagnose_gmail():
                    log.info("  %s", line)
            return 1
        log.info("Test-Benachrichtigung gesendet: %s", where)
        return 0

    db = JobDB(cfg.db_path)
    # --no-score ist ein reiner Testmodus: nichts in die DB schreiben, keine Mail
    persist = not args.dry_run and not args.no_score

    # --- Zeitfenster-Prüfung (für die zwei Cron-Zeiten in GitHub Actions) ---
    if persist and not args.force:
        if now.hour < cfg.send_after_hour:
            log.info("Es ist %s in Wien – vor %d Uhr, nichts zu tun.", now.strftime("%H:%M"), cfg.send_after_hour)
            return 0
        if db.has_run_on(today):
            log.info("Heute (%s) gab es schon einen erfolgreichen Lauf – nichts zu tun.", today)
            return 0

    # --- Secrets prüfen, bevor wir Zeit mit Scrapen verbringen ---
    need_llm = not args.no_score
    if need_llm and not secrets.anthropic_api_key:
        log.error("ANTHROPIC_API_KEY fehlt (oder --no-score verwenden).")
        return 2
    if persist:
        from src.notify import missing_config

        problem = missing_config(cfg.notify_via, secrets)
        if problem:
            log.error("%s", problem)
            return 2

    # --- 1. Scrapen ---
    log.info("Scrape %d Begriffe × %d Börsen ...", len(cfg.search_terms), len(cfg.sites))
    scraped, counts, errors = scrape_all(cfg)
    log.info("Gescrapt: %d Stellen %s", len(scraped), counts)

    # --- 2. Vorfilter: Duplikate im Lauf, schon gesehen, Ausschlusswörter ---
    unique = dedup_in_run(scraped)
    if cfg.remote_search:
        before = len(unique)
        unique = [j for j in unique if remote_ok(j, cfg.remote_search.home_keywords)]
        if before - len(unique):
            log.info("Remote-Suche: %d Stellen verworfen (nicht in Wien und nicht vollständig remote)",
                     before - len(unique))
    new_jobs = [j for j in unique if not db.is_seen(j, ignore_scored=args.rescore)]
    if args.rescore:
        log.info("Neubewertung: bereits bewertete Stellen werden erneut bewertet (Zeitraum %d h)", cfg.hours_old)
    exclude_re = build_exclude_regex(cfg.exclude_words)
    candidates, excluded = [], []
    for j in new_jobs:
        word = excluded_word(j.title, exclude_re)
        (excluded if word else candidates).append(j)
        if word:
            log.debug("Ausgeschlossen (%s): %s", word, j.title)
    log.info("Nach Dedup: %d eindeutig, %d neu, %d ausgeschlossen, %d Kandidaten",
             len(unique), len(new_jobs), len(excluded), len(candidates))

    if persist:
        for j in excluded:
            db.mark_seen(j, status="excluded")

    # --- 3. Scoring ---
    scored: list[Job] = []
    if need_llm and candidates:
        from src.score import Scorer

        limit = args.limit if args.limit is not None else cfg.max_jobs_to_score
        if len(candidates) > limit:
            log.warning("%d Kandidaten, bewerte nur die ersten %d (Limit). Rest kommt beim nächsten Lauf.",
                        len(candidates), limit)
        scorer = Scorer(cfg, load_cv(cfg.cv_path), secrets.anthropic_api_key)
        for i, job in enumerate(candidates[:limit], 1):
            result = scorer.score(job)
            if result is None:
                if persist:
                    if args.rescore:
                        db.forget(job)
                    db.mark_seen(job, status="score_failed")
                continue
            job.score = result
            scored.append(job)
            log.info("[%d/%d] %2d/10  %s – %s", i, min(limit, len(candidates)), result.score, job.title, job.company)
        scorer.log_usage()

    # Bester Score zuerst; bei gleichem Score Homeoffice (remote vor hybrid) zuerst
    hits = sorted((j for j in scored if j.score and j.score.score >= cfg.min_score),
                  key=lambda j: (-j.score.score, WORK_MODE_RANK.get(j.score.arbeitsmodell, 2)))

    if args.csv:
        write_csv(args.csv, scored if need_llm else candidates)

    # --- 4. Ausgabe / Mail ---
    if need_llm:
        from src.notify import NotifyError, build_html, build_markdown, deliver, print_console

        preview_path = args.preview or ("preview.html" if args.dry_run else None)
        if hits and preview_path:
            with open(preview_path, "w", encoding="utf-8") as f:
                f.write(build_html(hits, now))
            md_path = str(preview_path).rsplit(".", 1)[0] + ".md"
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(build_markdown(hits, now))
            log.info("Vorschau gespeichert: %s (Mail) und %s (GitHub-Issue)", preview_path, md_path)

        if args.dry_run:
            print_console(scored, cfg.min_score)
        elif hits:
            try:
                where = deliver(cfg.notify_via, hits, now, secrets)
            except NotifyError as exc:
                # Bewertete Stellen NICHT als gesehen speichern – der nächste Lauf meldet sie erneut.
                log.error("%s", exc)
                log.error("Die %d Treffer werden beim nächsten erfolgreichen Lauf erneut gemeldet.", len(hits))
                db.close()
                return 1
            log.info("Benachrichtigung mit %d Treffern verschickt: %s", len(hits), where)
        else:
            log.info("Keine Treffer ≥ %d – keine Benachrichtigung.", cfg.min_score)

        if persist:
            hit_ids = {id(j) for j in hits}
            for j in scored:
                if args.rescore:
                    db.forget(j)
                db.mark_seen(j, status="scored", score=j.score.score, notified=id(j) in hit_ids)

    if errors:
        log.warning("%d Scraping-Fehler in diesem Lauf:\n  %s", len(errors), "\n  ".join(errors))

    if persist:
        db.record_run(today, len(scraped), len(new_jobs), len(scored), len(hits))
        log.info("DB: %d Jobs insgesamt gespeichert.", db.count_seen())
    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
