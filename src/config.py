"""Lädt config.yaml und Secrets aus Umgebungsvariablen."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator

SUPPORTED_SITES = {"linkedin", "indeed", "google"}


class RemoteSearch(BaseModel):
    """Zusätzliche Suche nach Remote-Stellen (nur LinkedIn unterstützt Remote + 'letzte 24 h')."""
    locations: list[str] = Field(default_factory=lambda: ["Austria"])
    terms: list[str] = Field(default_factory=list)
    results_wanted: int = 15
    # Stellen in diesen Orten gelten immer als passend; alle anderen müssen vollständig remote sein
    home_keywords: list[str] = Field(default_factory=lambda: ["Vienna", "Wien"])


class Config(BaseModel):
    search_terms: list[str]
    sites: list[str] = Field(default_factory=lambda: ["linkedin", "indeed", "google"])
    location: str = "Vienna, Austria"
    country_indeed: str = "Austria"
    distance_miles: int = 20
    hours_old: int = 24
    results_wanted: int = 20
    pause_seconds: tuple[float, float] = (3.0, 6.0)
    remote_search: RemoteSearch | None = None

    exclude_words: list[str] = Field(default_factory=list)

    model: str = "claude-haiku-5-5"
    min_score: int = Field(default=7, ge=0, le=10)
    max_jobs_to_score: int = 150
    max_description_chars: int = 6000
    preferences: str = ""

    cv_path: str = "cv.md"
    db_path: str = "data/jobs.db"
    send_after_hour: int = 7
    # github_issue: Treffer als Issue im Repo (GitHub schickt dir eine Mail) – funktioniert in GitHub Actions.
    # smtp: eigene HTML-Mail über Gmail – Gmail blockiert das aber von GitHub-Servern aus, also nur lokal.
    notify_via: Literal["github_issue", "smtp"] = "github_issue"

    @field_validator("sites")
    @classmethod
    def _check_sites(cls, v: list[str]) -> list[str]:
        v = [s.lower().strip() for s in v]
        unknown = set(v) - SUPPORTED_SITES
        if unknown:
            raise ValueError(f"Unbekannte Börse(n): {sorted(unknown)}; erlaubt: {sorted(SUPPORTED_SITES)}")
        return v


def load_config(path: str | Path = "config.yaml") -> Config:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return Config(**data)


def load_cv(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8")


class Secrets(BaseModel):
    anthropic_api_key: str | None = None
    smtp_user: str | None = None
    smtp_pass: str | None = None
    mail_to: str | None = None
    # in GitHub Actions automatisch vorhanden (GITHUB_TOKEN muss im Workflow übergeben werden)
    github_token: str | None = None
    github_repository: str | None = None
    github_owner: str | None = None


def load_secrets() -> Secrets:
    def get(name: str) -> str | None:
        val = os.environ.get(name, "").strip()
        return val or None

    return Secrets(
        anthropic_api_key=get("ANTHROPIC_API_KEY"),
        smtp_user=get("SMTP_USER"),
        smtp_pass=get("SMTP_PASS"),
        mail_to=get("MAIL_TO"),
        github_token=get("GITHUB_TOKEN"),
        github_repository=get("GITHUB_REPOSITORY"),
        github_owner=get("GITHUB_REPOSITORY_OWNER"),
    )
