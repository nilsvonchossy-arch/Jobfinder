"""Gemeinsame Datentypen."""
from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field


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
