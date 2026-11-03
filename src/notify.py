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
HOMEOFFICE_TEXT = {"remote": "🏠 Remote", "hybrid": "🏠 Hybrid/Homeoffice"}

# Design-Tokens – identisch zum Dashboard (web/app.css), als feste Hex-Werte für Mail-Programme
FONT = "-apple-system,BlinkMacSystemFont,'SF Pro Text','Segoe UI',Roboto,Helvetica,Arial,sans-serif"
C = {
    "bg": "#f5f5f7", "surface": "#ffffff", "label": "#1d1d1f", "secondary": "#6e6e73", "tertiary": "#86868b",
    "separator": "#e5e5ea", "accent": "#0071e3",
    "green": "#1d7c35", "green_bg": "#e3f6e8", "blue": "#0060c0", "blue_bg": "#e0edfb",
    "red": "#c4141f", "red_bg": "#fdebea", "gray_bg": "#ececee",
}
HOMEOFFICE_BADGES = {
    "remote": ("🏠 Remote", "ho-remote", C["green"], C["green_bg"]),
    "hybrid": ("🏠 Hybrid / Homeoffice", "ho-hybrid", C["blue"], C["blue_bg"]),
}

# Dark Mode für Mail-Programme, die es unterstützen (Apple Mail, iOS Mail, einige Webmailer)
DARK_CSS = """
:root { color-scheme: light dark; supported-color-schemes: light dark; }
@media (prefers-color-scheme: dark) {
  .bg { background: #000000 !important; }
  .card { background: #1c1c1e !important; }
  .label { color: #f5f5f7 !important; }
  .secondary { color: #a1a1a6 !important; }
  .sep { border-color: #38383a !important; }
  .s-top, .ho-remote, .sk-has { background: #12351d !important; color: #4cd964 !important; }
  .s-good, .ho-hybrid { background: #0b2a4a !important; color: #64b5ff !important; }
  .s-low { background: #2c2c2e !important; color: #a1a1a6 !important; }
  .sk-miss { background: #3a1716 !important; color: #ff6961 !important; }
  .btn { background: #2997ff !important; }
}
"""


def _safe_url(url: str) -> str:
    return url if url.startswith(("https://", "http://")) else "#"


def _pill(text: str, cls: str, fg: str, bg: str, size: int = 12, weight: int = 600) -> str:
    return (f'<span class="{cls}" style="display:inline-block;margin:0 6px 6px 0;padding:3px 10px;'
            f'border-radius:980px;background:{bg};color:{fg};font-size:{size}px;font-weight:{weight};'
            f'line-height:18px;letter-spacing:0.005em;">{html.escape(text)}</span>')


def _homeoffice_badge(mode: str) -> str:
    if mode not in HOMEOFFICE_BADGES:
        return ""
    label, cls, fg, bg = HOMEOFFICE_BADGES[mode]
    return _pill(label, cls, fg, bg)


def build_subject(n: int, now: datetime) -> str:
    noun = "neuer Job" if n == 1 else "neue Jobs"
    return f"{n} {noun} für dich – {now.strftime('%d.%m.%Y')}"


def _score_block(score: int) -> str:
    if score >= 9:
        cls, fg, bg = "s-top", C["green"], C["green_bg"]
    elif score >= 7:
        cls, fg, bg = "s-good", C["blue"], C["blue_bg"]
    else:
        cls, fg, bg = "s-low", C["secondary"], C["gray_bg"]
    return (f'<div class="{cls}" style="display:inline-block;min-width:44px;padding:7px 9px;border-radius:12px;'
            f'background:{bg};color:{fg};text-align:center;white-space:nowrap;">'
            f'<span style="font-size:20px;line-height:20px;font-weight:700;letter-spacing:-0.02em;">{score}</span>'
            f'<span style="font-size:11px;font-weight:600;opacity:0.75;">/10</span></div>')


def _job_card(job: Job) -> str:
    s = job.score
    assert s is not None
    e = html.escape
    url = e(_safe_url(job.url))
    meta = " · ".join(x for x in (job.company, job.location, SITE_NAMES.get(job.site, job.site)) if x)
    skills = "".join(_pill(f"✓ {x}", "sk-has", C["green"], C["green_bg"], weight=500) for x in s.passende_skills)
    skills += "".join(_pill(f"✕ {x}", "sk-miss", C["red"], C["red_bg"], weight=500) for x in s.fehlende_skills)
    badge = _homeoffice_badge(s.arbeitsmodell)
    return f"""
<tr><td style="padding:0 0 12px 0;">
  <table role="presentation" class="card" width="100%" cellpadding="0" cellspacing="0"
         style="background:{C['surface']};border-radius:18px;">
    <tr><td style="padding:20px 22px 18px 22px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
        <td style="vertical-align:top;padding-right:12px;">
          <a href="{url}" class="label" style="font-size:17px;line-height:22px;font-weight:600;letter-spacing:-0.015em;
             color:{C['label']};text-decoration:none;">{e(job.title)}</a>
          <div class="secondary" style="font-size:13px;line-height:18px;color:{C['secondary']};margin-top:4px;">{e(meta)}</div>
        </td>
        <td style="vertical-align:top;text-align:right;width:64px;">{_score_block(s.score)}</td>
      </tr></table>
      {f'<div style="margin-top:12px;font-size:0;">{badge}</div>' if badge else ''}
      <p class="label" style="margin:{'6px' if badge else '12px'} 0 0 0;font-size:15px;line-height:22px;letter-spacing:-0.009em;
         color:{C['label']};">{e(s.begruendung)}</p>
      {f'<div style="margin-top:12px;font-size:0;">{skills}</div>' if skills else ''}
      <table role="presentation" class="sep" width="100%" cellpadding="0" cellspacing="0"
             style="margin-top:{'8px' if skills else '16px'};border-top:1px solid {C['separator']};"><tr>
        <td style="padding-top:14px;">
          <a href="{url}" class="btn" style="display:inline-block;padding:9px 18px;border-radius:980px;background:{C['accent']};
             color:#ffffff;font-size:14px;font-weight:600;letter-spacing:-0.01em;text-decoration:none;">Zur Stelle ↗</a>
        </td>
      </tr></table>
    </td></tr>
  </table>
</td></tr>"""


def _homeoffice_summary(jobs: list[Job]) -> str:
    n = sum(1 for j in jobs if j.score and j.score.has_homeoffice)
    return f"🏠 {n} davon mit Homeoffice/Remote. " if n else ""


def build_html(jobs: list[Job], now: datetime) -> str:
    cards = "".join(_job_card(j) for j in jobs)
    n = len(jobs)
    heading = f"{n} {'neuer Job' if n == 1 else 'neue Jobs'} für dich"
    date = now.strftime("%d.%m.%Y")
    summary = _homeoffice_summary(jobs)
    return f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark">
<title>{html.escape(build_subject(n, now))}</title><style>{DARK_CSS}</style></head>
<body class="bg" style="margin:0;padding:0;background:{C['bg']};font-family:{FONT};-webkit-font-smoothing:antialiased;">
  <table role="presentation" class="bg" width="100%" cellpadding="0" cellspacing="0" style="background:{C['bg']};">
    <tr><td align="center" style="padding:32px 12px 24px 12px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px;">
        <tr><td style="padding:0 6px 20px 6px;">
          <div class="secondary" style="font-size:13px;line-height:18px;font-weight:600;color:{C['secondary']};
               letter-spacing:0.01em;">JOBFINDER · {date}</div>
          <h1 class="label" style="margin:4px 0 0 0;font-size:28px;line-height:32px;font-weight:700;letter-spacing:-0.022em;
              color:{C['label']};">{html.escape(heading)}</h1>
          <p class="secondary" style="margin:8px 0 0 0;font-size:14px;line-height:20px;color:{C['secondary']};">
            {html.escape(summary)}Sortiert nach Passung, bei Gleichstand Homeoffice zuerst.
            Bewertet automatisch – bitte vor einer Bewerbung selbst prüfen.</p>
        </td></tr>
        {cards}
        <tr><td class="secondary" style="padding:12px 6px 0 6px;font-size:12px;line-height:18px;color:{C['tertiary']};
            text-align:center;">Stellen der letzten 24 Stunden · LinkedIn, Indeed, Google Jobs<br>
            Status und Notizen pflegst du im Dashboard: <span style="white-space:nowrap;">python dashboard.py</span></td></tr>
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
