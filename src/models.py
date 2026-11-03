"""Gemeinsame Datentypen."""
from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field, field_validator

WORK_MODES = ("remote", "hybrid", "vor_ort", "unbekannt")
WORK_MODE_LABELS = {"remote": "Remote", "hybrid": "Hybrid", "vor_ort": "Vor Ort", "unbekannt": "Unbekannt"}
# Reihenfolge fürs Sortieren bei gleichem Score: Homeoffice zuerst
WORK_MODE_RANK = {"remote": 0, "hybrid": 1, "unbekannt": 2, "vor_ort": 3}


@dataclass
class Job:
    title: str
    company: str
    location: str
    url: str
    site: str
    description: str = ""
    date_posted: str = ""
    job_type: str = ""
    is_remote: bool | None = None
    search_term: str = ""
    from_remote_search: bool = False
    # wird beim Scoring gesetzt
    score: "ScoreResult | None" = field(default=None, repr=False)


class ScoreResult(BaseModel):
    score: int = Field(ge=0, le=10)
    begruendung: str
    passende_skills: list[str] = Field(default_factory=list)
    fehlende_skills: list[str] = Field(default_factory=list)
    arbeitsmodell: str = "unbekannt"

    @field_validator("arbeitsmodell", mode="before")
    @classmethod
    def _normalize_mode(cls, v) -> str:
        """Toleriert Varianten wie 'Remote', 'vor Ort', 'Home Office'; Unbekanntes -> 'unbekannt'."""
        t = str(v or "").strip().lower().replace("-", " ").replace("_", " ")
        if t in ("remote", "home office", "homeoffice", "fully remote", "100% remote"):
            return "remote"
        if t in ("hybrid", "teilweise remote", "teilweise homeoffice"):
            return "hybrid"
        if t in ("vor ort", "onsite", "on site", "präsenz", "office"):
            return "vor_ort"
        return "unbekannt"

    @property
    def has_homeoffice(self) -> bool:
        return self.arbeitsmodell in ("remote", "hybrid")
