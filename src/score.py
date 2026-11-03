"""Bewertung einer Stelle gegen den Lebenslauf mit Claude."""
from __future__ import annotations

import json
import logging
import re

from pydantic import ValidationError

from .config import Config
from .models import Job, ScoreResult

log = logging.getLogger(__name__)

# JSON-Schema für strukturierte Ausgabe. Wertebereich 0–10 prüft pydantic (ScoreResult).
SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "begruendung": {"type": "string"},
        "passende_skills": {"type": "array", "items": {"type": "string"}},
        "fehlende_skills": {"type": "array", "items": {"type": "string"}},
        "arbeitsmodell": {"type": "string", "enum": ["remote", "hybrid", "vor_ort", "unbekannt"]},
    },
    "required": ["score", "begruendung", "passende_skills", "fehlende_skills", "arbeitsmodell"],
    "additionalProperties": False,
}

SYSTEM_TEMPLATE = """Du bist ein erfahrener Karriereberater und bewertest Stellenanzeigen für einen Studenten.
Du bewertest, wie gut eine Stelle zum Lebenslauf UND zu den Präferenzen passt. Die Präferenzen enthalten auch
die Bewertungsregeln; halte dich genau daran.

<lebenslauf>
{cv}
</lebenslauf>

<praeferenzen>
{preferences}
</praeferenzen>

Allgemeine Bewertungsskala (score, ganze Zahl 0–10), sofern die Präferenzen nichts anderes sagen:
- 9–10: passt hervorragend zu Interessen, Präferenzen und Profil – sofort bewerben.
- 7–8: passt gut – realistische Chance, kleinere Lücken oder ein Punkt ist unklar.
- 4–6: teilweise passend – deutliche Lücken, Präferenzen nur teilweise erfüllt oder inhaltlich nur Plan B.
- 0–3: passt nicht.

Obergrenzen aus den Präferenzen haben Vorrang vor der Skala. Gelten mehrere, zählt die niedrigste.
Fehlt der Stundenumfang in der Anzeige, bewerte nach Titel und Kontext ohne Abzug und erwähne die Unsicherheit.

Antworte ausschließlich mit JSON in diesem Format:
{{"score": <0-10>, "begruendung": "<höchstens 2 kurze Sätze, max. 250 Zeichen>", "passende_skills": ["..."], "fehlende_skills": ["..."], "arbeitsmodell": "<remote|hybrid|vor_ort|unbekannt>"}}
Die Begründung richtet sich direkt an den Studenten (Du-Form) und nennt den wichtigsten Grund für den Score,
bei Abzug den Grund dafür. Skills jeweils kurz (1–3 Wörter), maximal 5 pro Liste.
arbeitsmodell laut Anzeige: "remote" = vollständig oder überwiegend von zu Hause; "hybrid" = regelmäßig
Homeoffice-Tage möglich; "vor_ort" = ausdrücklich Präsenz ohne Homeoffice; "unbekannt" = nicht erwähnt.
Rate nicht – ohne Angabe in der Anzeige ist es "unbekannt"."""

USER_TEMPLATE = """Bewerte diese Stelle:

Titel: {title}
Firma: {company}
Ort: {location}
Remote: {remote}
Anstellungsart: {job_type}
Quelle: {site}

Beschreibung:
{description}"""

RETRY_HINT = (
    "Deine letzte Antwort war kein gültiges JSON im geforderten Format ({error}). "
    "Antworte jetzt nur mit dem JSON-Objekt; score muss eine ganze Zahl von 0 bis 10 sein, "
    "arbeitsmodell einer von remote, hybrid, vor_ort, unbekannt."
)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_score_json(text: str) -> ScoreResult:
    """Parst und validiert die LLM-Antwort. Wirft ValueError bei ungültigem Inhalt.

    Toleriert Markdown-Code-Fences und Text vor/nach dem JSON-Objekt.
    """
    if not text or not text.strip():
        raise ValueError("leere Antwort")
    cleaned = _FENCE_RE.sub("", text.strip())
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("kein JSON-Objekt gefunden") from None
        try:
            data = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError(f"ungültiges JSON: {exc.msg}") from None
    if not isinstance(data, dict):
        raise ValueError("JSON ist kein Objekt")
    # Score als "8" oder 8.0 tolerieren, aber nicht 8.5
    score = data.get("score")
    if isinstance(score, str) and score.strip().isdigit():
        data["score"] = int(score.strip())
    elif isinstance(score, float) and score.is_integer():
        data["score"] = int(score)
    try:
        return ScoreResult.model_validate(data, strict=False)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise ValueError(f"Validierung fehlgeschlagen: {first['loc']}: {first['msg']}") from None


def build_user_message(job: Job, max_chars: int) -> str:
    desc = (job.description or "").strip() or "(keine Beschreibung verfügbar – nur nach Titel bewerten)"
    if len(desc) > max_chars:
        desc = desc[:max_chars] + "\n[... gekürzt]"
    remote = {True: "ja", False: "nein", None: "unbekannt"}[job.is_remote]
    return USER_TEMPLATE.format(
        title=job.title, company=job.company or "unbekannt", location=job.location or "unbekannt",
        remote=remote, job_type=job.job_type or "unbekannt", site=job.site, description=desc,
    )


class Scorer:
    def __init__(self, cfg: Config, cv: str, api_key: str | None, client=None):
        if client is None:
            import anthropic

            client = anthropic.Anthropic(api_key=api_key, max_retries=4, timeout=120.0)
        self.client = client
        self.cfg = cfg
        # Muss pro Lauf byte-identisch bleiben, damit das Prompt-Caching greift
        self.system = SYSTEM_TEMPLATE.format(cv=cv.strip(), preferences=cfg.preferences.strip())
        self.usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "calls": 0}

    def _call(self, messages: list[dict]) -> str | None:
        response = self.client.messages.create(
            model=self.cfg.model,
            max_tokens=4000,
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCORE_SCHEMA}},
        )
        u = response.usage
        self.usage["calls"] += 1
        self.usage["input"] += u.input_tokens or 0
        self.usage["output"] += u.output_tokens or 0
        self.usage["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        self.usage["cache_write"] += getattr(u, "cache_creation_input_tokens", 0) or 0
        if response.stop_reason == "refusal":
            log.warning("Modell hat die Bewertung abgelehnt (refusal)")
            return None
        return next((b.text for b in response.content if b.type == "text"), "")

    def score(self, job: Job) -> ScoreResult | None:
        """Bewertet eine Stelle. Gibt None zurück, wenn es auch nach einem Retry nicht klappt."""
        import anthropic

        messages = [{"role": "user", "content": build_user_message(job, self.cfg.max_description_chars)}]
        for attempt in (1, 2):
            try:
                text = self._call(messages)
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError):
                raise  # falscher Key / falsches Modell: Lauf abbrechen, betrifft alle Jobs
            except anthropic.APIError as exc:
                log.error("API-Fehler bei '%s' (%s): %s", job.title, job.company, exc)
                return None
            if text is None:
                return None
            try:
                return parse_score_json(text)
            except ValueError as exc:
                log.warning("Ungültige Antwort (Versuch %d) für '%s': %s", attempt, job.title, exc)
                if attempt == 1:
                    messages = messages + [
                        {"role": "assistant", "content": text or "(leer)"},
                        {"role": "user", "content": RETRY_HINT.format(error=exc)},
                    ]
        log.error("Überspringe '%s' (%s): keine gültige Bewertung", job.title, job.company)
        return None

    def log_usage(self) -> None:
        u = self.usage
        log.info(
            "LLM-Verbrauch: %d Aufrufe, %d Input-Tokens (+%d aus Cache gelesen, %d in Cache geschrieben), %d Output-Tokens",
            u["calls"], u["input"], u["cache_read"], u["cache_write"], u["output"],
        )
