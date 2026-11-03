import json

import pytest

from src.config import Config
from src.models import Job
from src.score import Scorer, build_user_message, parse_score_json
from tests.fakes import FakeClient

VALID = {"score": 8, "begruendung": "Passt gut.", "passende_skills": ["SQL"], "fehlende_skills": ["Tableau"]}


class TestParse:
    def test_valid(self):
        r = parse_score_json(json.dumps(VALID))
        assert r.score == 8 and r.passende_skills == ["SQL"]

    def test_code_fence(self):
        assert parse_score_json("```json\n" + json.dumps(VALID) + "\n```").score == 8

    def test_text_around_json(self):
        assert parse_score_json("Hier ist die Bewertung:\n" + json.dumps(VALID) + "\nViel Erfolg!").score == 8

    def test_score_as_string_or_float(self):
        assert parse_score_json(json.dumps({**VALID, "score": "7"})).score == 7
        assert parse_score_json(json.dumps({**VALID, "score": 9.0})).score == 9

    def test_missing_skill_lists_default_empty(self):
        r = parse_score_json('{"score": 3, "begruendung": "nein"}')
        assert r.passende_skills == [] and r.fehlende_skills == []

    @pytest.mark.parametrize("bad", [
        "", "kein json", "[1, 2]", '{"score": 11, "begruendung": "x"}', '{"score": -1, "begruendung": "x"}',
        '{"score": 7.5, "begruendung": "x"}', '{"begruendung": "x"}', '{"score": 5}', '{"score": 5, "begruendung": "x"',
    ])
    def test_invalid_raises(self, bad):
        with pytest.raises(ValueError):
            parse_score_json(bad)


def make_job(desc="Beschreibung"):
    return Job(title="Werkstudent BI", company="ACME", location="Wien", url="https://x/1", site="linkedin", description=desc)


def make_scorer(texts):
    cfg = Config(search_terms=["x"], max_description_chars=50)
    client = FakeClient(texts)
    return Scorer(cfg, "Mein CV", api_key=None, client=client), client


class TestScorer:
    def test_success_first_try(self):
        scorer, client = make_scorer([json.dumps(VALID)])
        assert scorer.score(make_job()).score == 8
        assert len(client.requests) == 1
        req = client.requests[0]
        assert req["model"] == "claude-haiku-5-5"
        assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert "Mein CV" in req["system"][0]["text"]
        assert req["output_config"]["format"]["type"] == "json_schema"

    def test_retry_once_then_success(self):
        scorer, client = make_scorer(["kaputt", json.dumps(VALID)])
        assert scorer.score(make_job()).score == 8
        assert len(client.requests) == 2
        retry_msgs = client.requests[1]["messages"]
        assert retry_msgs[-1]["role"] == "user" and "kein gültiges JSON" in retry_msgs[-1]["content"]

    def test_two_failures_skip(self):
        scorer, client = make_scorer(["kaputt", '{"score": 42, "begruendung": "x"}'])
        assert scorer.score(make_job()) is None
        assert len(client.requests) == 2

    def test_system_prompt_stable_across_jobs(self):
        scorer, client = make_scorer([json.dumps(VALID), json.dumps(VALID)])
        scorer.score(make_job("A"))
        scorer.score(make_job("B"))
        assert client.requests[0]["system"] == client.requests[1]["system"]  # Voraussetzung fürs Caching

    def test_description_truncated(self):
        msg = build_user_message(make_job("x" * 500), max_chars=50)
        assert "[... gekürzt]" in msg and "x" * 51 not in msg


class TestArbeitsmodell:
    def test_default_unknown_when_missing(self):
        assert parse_score_json(json.dumps(VALID)).arbeitsmodell == "unbekannt"

    @pytest.mark.parametrize("raw,expected", [
        ("remote", "remote"), ("Remote", "remote"), ("Home Office", "remote"), ("hybrid", "hybrid"),
        ("vor_ort", "vor_ort"), ("vor Ort", "vor_ort"), ("unbekannt", "unbekannt"), ("irgendwas", "unbekannt"),
    ])
    def test_normalized(self, raw, expected):
        r = parse_score_json(json.dumps({**VALID, "arbeitsmodell": raw}))
        assert r.arbeitsmodell == expected
        assert r.has_homeoffice == (expected in ("remote", "hybrid"))

    def test_schema_requires_arbeitsmodell(self):
        from src.score import SCORE_SCHEMA
        assert "arbeitsmodell" in SCORE_SCHEMA["required"]
        assert SCORE_SCHEMA["properties"]["arbeitsmodell"]["enum"] == ["remote", "hybrid", "vor_ort", "unbekannt"]
