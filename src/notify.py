"""HTML-Mail bauen und per SMTP (Gmail) senden; Konsolen-Ausgabe für --dry-run."""
from __future__ import annotations

import html
import logging
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage

from .config import Secrets
from .models import WORK_MODE_RANK, Job

log = logging.getLogger(__name__)

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
SITE_NAMES = {"linkedin": "LinkedIn", "indeed": "Indeed", "google": "Google Jobs"}
HOMEOFFICE_BADGES = {
    "remote": ("🏠 Remote", "#15803d", "#dcfce7"),
    "hybrid": ("🏠 Hybrid / Homeoffice", "#1d4ed8", "#dbeafe"),
}
HOMEOFFICE_TEXT = {"remote": "🏠 Remote", "hybrid": "🏠 Hybrid/Homeoffice"}


def _homeoffice_badge(mode: str) -> str:
    if mode not in HOMEOFFICE_BADGES:
        return ""
    label, fg, bg = HOMEOFFICE_BADGES[mode]
    return (f'<span style="display:inline-block;margin-top:6px;padding:2px 8px;border-radius:10px;background:{bg};'
            f'color:{fg};font-size:12px;font-weight:600;">{label}</span>')


def build_subject(n: int, now: datetime) -> str:
    noun = "neuer Job" if n == 1 else "neue Jobs"
    return f"{n} {noun} für dich – {now.strftime('%d.%m.%Y')}"


def _badge_color(score: int) -> str:
    if score >= 9:
        return "#15803d"  # grün
    if score >= 7:
        return "#2563eb"  # blau
    return "#6b7280"      # grau


def _skills_html(label: str, skills: list[str], color: str) -> str:
    if not skills:
        return ""
    chips = "".join(
        f'<span style="display:inline-block;margin:2px 4px 2px 0;padding:2px 8px;border-radius:10px;'
        f'background:{color};font-size:12px;color:#111827;">{html.escape(s)}</span>'
        for s in skills
    )
    return f'<div style="margin-top:6px;font-size:12px;color:#4b5563;">{label}: {chips}</div>'


def _job_card(job: Job) -> str:
    s = job.score
    assert s is not None
    e = html.escape
    meta = " · ".join(x for x in (job.company, job.location, SITE_NAMES.get(job.site, job.site)) if x)
    return f"""
<tr><td style="padding:0 0 16px 0;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
         style="border:1px solid #e5e7eb;border-radius:8px;background:#ffffff;">
    <tr><td style="padding:16px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
        <td style="vertical-align:top;">
          <a href="{e(job.url)}" style="font-size:16px;font-weight:600;color:#111827;text-decoration:none;">{e(job.title)}</a>
          <div style="font-size:13px;color:#6b7280;margin-top:2px;">{e(meta)}</div>
          {_homeoffice_badge(s.arbeitsmodell)}
        </td>
        <td style="vertical-align:top;text-align:right;width:56px;">
          <span style="display:inline-block;min-width:40px;padding:4px 8px;border-radius:6px;background:{_badge_color(s.score)};
                       color:#ffffff;font-weight:700;font-size:14px;text-align:center;">{s.score}/10</span>
        </td>
      </tr></table>
      <p style="margin:10px 0 0 0;font-size:14px;line-height:1.45;color:#374151;">{e(s.begruendung)}</p>
      {_skills_html("Passt", s.passende_skills, "#dcfce7")}
      {_skills_html("Fehlt", s.fehlende_skills, "#fee2e2")}
      <div style="margin-top:12px;">
        <a href="{e(job.url)}" style="display:inline-block;padding:6px 14px;border-radius:6px;background:#111827;
                  color:#ffffff;font-size:13px;text-decoration:none;">Zur Stelle →</a>
      </div>
    </td></tr>
  </table>
</td></tr>"""


def _homeoffice_summary(jobs: list[Job]) -> str:
    n = sum(1 for j in jobs if j.score and j.score.has_homeoffice)
    return f"🏠 {n} davon mit Homeoffice/Remote. " if n else ""


def build_html(jobs: list[Job], now: datetime) -> str:
    cards = "".join(_job_card(j) for j in jobs)
    title = html.escape(build_subject(len(jobs), now))
    return f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;">
    <tr><td align="center" style="padding:24px 12px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px;">
        <tr><td style="padding:0 0 16px 0;">
          <h1 style="margin:0;font-size:20px;color:#111827;">{title}</h1>
          <p style="margin:4px 0 0 0;font-size:13px;color:#6b7280;">
            {html.escape(_homeoffice_summary(jobs))}Sortiert nach Passung, bei Gleichstand Homeoffice zuerst.
            Bewertet automatisch – bitte vor einer Bewerbung selbst prüfen.</p>
        </td></tr>
        {cards}
        <tr><td style="font-size:11px;color:#9ca3af;text-align:center;padding-top:8px;">
          Jobfinder · Stellen der letzten 24 Stunden · LinkedIn, Indeed, Google Jobs</td></tr>
      </table>
    </td></tr>
  </table>
</body></html>"""


def build_text(jobs: list[Job], now: datetime) -> str:
    lines = [build_subject(len(jobs), now), _homeoffice_summary(jobs).strip(), ""]
    for j in jobs:
        s = j.score
        lines += [
            f"[{s.score}/10] {j.title}" + (f"  {HOMEOFFICE_TEXT[s.arbeitsmodell]}" if s.has_homeoffice else ""),
            f"  {j.company} · {j.location}",
            f"  {s.begruendung}",
            f"  {j.url}",
            "",
        ]
    return "\n".join(lines)


def send_mail(subject: str, jobs: list[Job], now: datetime, secrets: Secrets) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = secrets.smtp_user
    msg["To"] = secrets.mail_to
    msg.set_content(build_text(jobs, now))
    msg.add_alternative(build_html(jobs, now), subtype="html")

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context, timeout=30) as smtp:
        smtp.login(secrets.smtp_user, secrets.smtp_pass)
        smtp.send_message(msg)


def print_console(jobs: list[Job], min_score: int) -> None:
    """Ausgabe für --dry-run: alle bewerteten Jobs, Treffer markiert."""
    ranked = sorted(jobs, key=lambda j: (-(j.score.score if j.score else -1),
                                         WORK_MODE_RANK.get(j.score.arbeitsmodell if j.score else "", 2)))
    hits = sum(1 for j in ranked if j.score and j.score.score >= min_score)
    print()
    print("=" * 100)
    print(f" {len(ranked)} bewertete Stellen, davon {hits} Treffer (Score ≥ {min_score}) – DRY RUN, keine Mail")
    print("=" * 100)
    for j in ranked:
        s = j.score
        mark = "★" if s.score >= min_score else " "
        ho = f"  [{HOMEOFFICE_TEXT[s.arbeitsmodell]}]" if s.has_homeoffice else ""
        print(f"{mark} {s.score:>2}/10  {j.title[:70]}{ho}")
        print(f"          {j.company} · {j.location} · {j.site}")
        print(f"          {s.begruendung}")
        if s.passende_skills:
            print(f"          + {', '.join(s.passende_skills)}")
        if s.fehlende_skills:
            print(f"          - {', '.join(s.fehlende_skills)}")
        print(f"          {j.url}")
        print()
