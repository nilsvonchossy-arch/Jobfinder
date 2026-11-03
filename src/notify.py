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
SMTP_PORT = 465            # SSL
SMTP_PORT_STARTTLS = 587   # Fallback, falls 465 die Verbindung abbricht


class MailError(RuntimeError):
    """Mailversand fehlgeschlagen – Meldung ist für den Nutzer verständlich formuliert."""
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


def smtp_secret_hints(secrets: Secrets) -> list[str]:
    """Hinweise zu typischen Fehlern in den SMTP-Secrets – ohne deren Inhalt preiszugeben."""
    hints = []
    user, pw, to = secrets.smtp_user or "", secrets.smtp_pass or "", secrets.mail_to or ""
    if "@" not in user or user.count("@") != 1 or " " in user:
        hints.append("SMTP_USER sieht nicht wie eine E-Mail-Adresse aus (komplette Gmail-Adresse eintragen).")
    elif not user.lower().endswith(("@gmail.com", "@googlemail.com")):
        hints.append("SMTP_USER ist keine @gmail.com-Adresse – bei Google-Workspace-Konten ist das ok, sonst prüfen.")
    if not user.isascii() or not pw.isascii():
        hints.append("SMTP_USER oder SMTP_PASS enthält Sonderzeichen außerhalb von ASCII (z. B. Umlaute, "
                     "unsichtbare Zeichen aus der Zwischenablage).")
    compact = pw.replace(" ", "")
    if " " in pw:
        hints.append("SMTP_PASS enthält Leerzeichen – das App-Passwort am besten ohne Leerzeichen eintragen.")
    if len(compact) != 16 or not compact.isalpha():
        hints.append(f"SMTP_PASS hat {len(compact)} Zeichen (ohne Leerzeichen); ein Gmail-App-Passwort hat genau "
                     "16 Buchstaben. Vermutlich ist das normale Google-Passwort oder ein Tippfehler eingetragen.")
    if "@" not in to:
        hints.append("MAIL_TO sieht nicht wie eine E-Mail-Adresse aus.")
    return hints


def _deliver(msg: EmailMessage, secrets: Secrets) -> None:
    context = ssl.create_default_context()
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context, timeout=30) as smtp:
            smtp.login(secrets.smtp_user, secrets.smtp_pass)
            smtp.send_message(msg)
            return
    except (smtplib.SMTPServerDisconnected, ConnectionError, TimeoutError, OSError) as exc:
        if isinstance(exc, smtplib.SMTPResponseException):
            raise
        log.warning("Port %d: Verbindung abgebrochen (%s) – versuche Port %d mit STARTTLS",
                    SMTP_PORT, exc, SMTP_PORT_STARTTLS)
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT_STARTTLS, timeout=30) as smtp:
        smtp.ehlo()
        smtp.starttls(context=context)
        smtp.ehlo()
        smtp.login(secrets.smtp_user, secrets.smtp_pass)
        smtp.send_message(msg)


def send_mail(subject: str, jobs: list[Job], now: datetime, secrets: Secrets) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = secrets.smtp_user
    msg["To"] = secrets.mail_to
    msg.set_content(build_text(jobs, now))
    msg.add_alternative(build_html(jobs, now), subtype="html")

    try:
        _deliver(msg, secrets)
    except smtplib.SMTPAuthenticationError as exc:
        raise MailError(_explain(
            f"Gmail hat die Anmeldung abgelehnt ({exc.smtp_code}). SMTP_USER und SMTP_PASS (App-Passwort) prüfen.",
            secrets)) from None
    except smtplib.SMTPServerDisconnected as exc:
        raise MailError(_explain(
            f"Gmail hat die Verbindung bei der Anmeldung beendet ({exc}) – auf Port 465 und 587. Das passiert meist "
            "bei fehlerhaften Zugangsdaten (z. B. Zeichen, die nicht in ein App-Passwort gehören).", secrets)) from None
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(_explain(f"Mailversand fehlgeschlagen: {type(exc).__name__}: {exc}", secrets)) from None


def _explain(message: str, secrets: Secrets) -> str:
    hints = smtp_secret_hints(secrets)
    if hints:
        return message + "\nHinweise zu den Secrets:\n  - " + "\n  - ".join(hints)
    return message + "\nDie Secrets sehen formal korrekt aus (Adresse + 16-stelliges App-Passwort). Prüfe, ob das " \
        "App-Passwort zum Konto in SMTP_USER gehört und noch existiert (myaccount.google.com/apppasswords)."


def diagnose_gmail() -> list[str]:
    """Prüft, wie Gmail auf eine Anmeldung mit einem absichtlich falschen Fantasie-Konto reagiert.

    Antwortet Gmail mit 535 (abgelehnt), ist der Server von hier erreichbar und das Problem liegt beim
    eigenen Konto. Bricht Gmail auch hier ab, blockiert es vermutlich die IP-Adresse dieses Rechners.
    Es werden keine echten Zugangsdaten verwendet oder ausgegeben.
    """
    lines = []
    context = ssl.create_default_context()
    for port in (SMTP_PORT, SMTP_PORT_STARTTLS):
        try:
            if port == SMTP_PORT:
                smtp = smtplib.SMTP_SSL(SMTP_HOST, port, context=context, timeout=20)
            else:
                smtp = smtplib.SMTP(SMTP_HOST, port, timeout=20)
            with smtp:
                smtp.ehlo()
                if port == SMTP_PORT_STARTTLS:
                    smtp.starttls(context=context)
                    smtp.ehlo()
                auth = smtp.esmtp_features.get("auth", "?").strip()
                try:
                    smtp.login("jobfinder-diagnose-test@gmail.com", "abcdefghijklmnop")
                    result = "Anmeldung mit Fantasie-Konto angenommen (unerwartet)"
                except smtplib.SMTPAuthenticationError as exc:
                    result = f"Fantasie-Konto korrekt abgelehnt mit Code {exc.smtp_code} – Gmail ist erreichbar"
                except smtplib.SMTPServerDisconnected:
                    result = "Gmail bricht auch beim Fantasie-Konto ab – vermutlich wird diese IP blockiert"
                lines.append(f"Port {port}: verbunden, AUTH-Verfahren: {auth}. {result}")
        except (smtplib.SMTPException, OSError) as exc:
            lines.append(f"Port {port}: Verbindung fehlgeschlagen ({type(exc).__name__}: {exc})")
    return lines


def send_test_mail(now: datetime, secrets: Secrets) -> None:
    """Kurze Testmail mit einer Beispielstelle – prüft nur die Zugangsdaten, ohne Suche."""
    from .models import ScoreResult

    job = Job(title="Beispiel: Werkstudent:in KI-Automatisierung", company="Jobfinder-Test", location="Remote",
              url="https://github.com/nilsvonchossy-arch/Jobfinder", site="linkedin")
    job.score = ScoreResult(score=9, begruendung="Das ist eine Testmail – wenn du sie siehst, funktioniert der "
                            "Versand. Echte Stellen kommen mit dem täglichen Lauf.",
                            passende_skills=["Testmail"], fehlende_skills=[], arbeitsmodell="remote")
    send_mail(f"Jobfinder: Testmail – {now.strftime('%d.%m.%Y %H:%M')}", [job], now, secrets)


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
