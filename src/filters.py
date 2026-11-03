"""Vorfilter und Normalisierung für Dedup (ohne LLM)."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .models import Job

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})

# Gender-Zusätze wie (m/w/d), (w/m/x), m/f/d, (all genders), (gn*)
_GENDER_RE = re.compile(
    r"\(\s*(?:[mwfdxi]\s*[/|,]\s*)+[mwfdxi]\s*\)"
    r"|\b(?:[mwfdx]\s*/\s*){2,}[mwfdx]\b"
    r"|\(\s*(?:all genders?|alle geschlechter|gn\*?|d\*?)\s*\)",
    re.IGNORECASE,
)

_LEGAL_FORMS = re.compile(
    r"\b(gmbh|ag|kg|og|eu|e\.u\.|se|ltd|limited|inc|llc|co|und|and|mbh|ges\.?m\.?b\.?h\.?)\b"
)

_TRACKING_PARAMS = re.compile(
    r"^(utm_.*|trk|trkinfo|refid|trackingid|position|pagenum|from|src|source|ref|"
    r"gclid|fbclid|tk|advn|vjs|alid|ebp|ad|sjdu|xpse|xfps|xkcb|camk)$",
    re.IGNORECASE,
)

_LINKEDIN_ID = re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?]*-)?(\d+)")


def clean_title(title: str) -> str:
    """Entfernt doppelt wiederholte Titel, wie Indeed sie manchmal liefert:
    'Studentenjob X Studentenjob X Fondmanagement' -> 'Studentenjob X'."""
    words = (title or "").split()
    for k in range(len(words) // 2, 1, -1):
        if words[:k] == words[k : 2 * k]:
            return " ".join(words[:k])
    return " ".join(words)


def normalize_text(text: str | None) -> str:
    """Kleinschreibung, Umlaute auflösen, Akzente/Sonderzeichen entfernen."""
    if not text:
        return ""
    t = text.lower().translate(_UMLAUTS)
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())


def normalize_title(title: str | None) -> str:
    return normalize_text(_GENDER_RE.sub(" ", title or ""))


def normalize_company(company: str | None) -> str:
    c = normalize_text(company)
    c = _LEGAL_FORMS.sub(" ", c)
    return " ".join(c.split())


def normalize_url(url: str | None) -> str:
    """Stabiler Schlüssel für eine Job-URL (Tracking-Parameter weg, Job-IDs extrahiert)."""
    if not url:
        return ""
    url = url.strip()
    m = _LINKEDIN_ID.search(url)
    if m:
        return f"linkedin:{m.group(1)}"
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.")
    query = parse_qsl(parts.query, keep_blank_values=False)
    if "indeed." in host:
        jk = dict(query).get("jk") or dict(query).get("vjk")
        if jk:
            return f"indeed:{jk}"
    kept = sorted((k, v) for k, v in query if not _TRACKING_PARAMS.match(k))
    path = parts.path.rstrip("/")
    return urlunsplit(("https", host, path, urlencode(kept), ""))


def title_company_key(title: str | None, company: str | None) -> str:
    raw = f"{normalize_title(title)}|{normalize_company(company)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def job_keys(job: Job) -> tuple[str, str]:
    return normalize_url(job.url), title_company_key(job.title, job.company)


def build_exclude_regex(words: list[str]) -> re.Pattern[str] | None:
    words = [w.strip() for w in words if w and w.strip()]
    if not words:
        return None
    alternatives = "|".join(r"\s+".join(map(re.escape, w.split())) for w in words)
    return re.compile(rf"\b(?:{alternatives})\b", re.IGNORECASE)


def excluded_word(title: str, pattern: re.Pattern[str] | None) -> str | None:
    """Gibt das gefundene Ausschlusswort zurück (oder None)."""
    if pattern is None or not title:
        return None
    m = pattern.search(title)
    return m.group(0) if m else None


def dedup_in_run(jobs: list[Job]) -> list[Job]:
    """Entfernt Duplikate innerhalb eines Laufs (z. B. gleiche Stelle auf LinkedIn und Indeed).

    Bei Duplikaten wird die Variante mit der längeren Beschreibung behalten.
    """
    result: list[Job] = []
    index_by_key: dict[str, int] = {}
    for job in jobs:
        url_key, tc_key = job_keys(job)
        keys = [k for k in (url_key, tc_key) if k]
        existing = next((index_by_key[k] for k in keys if k in index_by_key), None)
        if existing is None:
            idx = len(result)
            result.append(job)
        else:
            idx = existing
            if len(job.description or "") > len(result[idx].description or ""):
                result[idx] = job
        for k in keys:
            index_by_key[k] = idx
    return result


# Formulierungen für "vollständig remote" – "1 Tag Homeoffice" reicht bewusst nicht
_FULL_REMOTE_RE = re.compile(
    r"100\s?%\s?(?:remote|home\s?office|homeoffice)"
    r"|\b(?:fully|full|komplett|vollständig|vollstaendig|ausschließlich|ausschliesslich|rein)\s+remote\b"
    r"|\bremote[- ]first\b|\bortsunabhängig|\bortsunabhaengig"
    r"|\b(?:deutschlandweit|österreichweit|oesterreichweit|bundesweit)\b"
    r"|\bremote\s+(?:aus|in|von)\s+(?:ganz\s+)?(?:deutschland|österreich|oesterreich|der eu|europa)\b"
    r"|\b(?:work|arbeite[nt]?)\s+(?:from|von)\s+(?:anywhere|überall|ueberall)\b",
    re.IGNORECASE,
)


def is_fully_remote(job: Job) -> bool:
    text = f"{job.title} {job.location} {job.description}"
    return bool(_FULL_REMOTE_RE.search(text))


def remote_ok(job: Job, home_keywords: list[str]) -> bool:
    """Stellen aus der Remote-Suche nur behalten, wenn sie im Heimatort liegen oder vollständig remote sind."""
    if not job.from_remote_search:
        return True
    loc = (job.location or "").lower()
    if any(k.lower() in loc for k in home_keywords):
        return True
    return is_fully_remote(job)
