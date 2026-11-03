"""Lokales Job-Dashboard.

Start:  streamlit run dashboard.py      (oder: python -m streamlit run dashboard.py)
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import streamlit as st

from src.config import load_config
from src.dashboard_data import STATUSES, StatusStore, filter_jobs, load_jobs, sync_from_github
from src.models import WORK_MODE_RANK

ROOT = Path(__file__).resolve().parent
cfg = load_config(ROOT / "config.yaml")
DB_PATH = ROOT / cfg.db_path
STATUS_PATH = ROOT / "data" / "meine_status.db"   # nur lokal, wird nie hochgeladen

SITE_NAMES = {"linkedin": "LinkedIn", "indeed": "Indeed", "google": "Google Jobs"}
PERIODS = {"Heute": 1, "Letzte 7 Tage": 7, "Letzte 30 Tage": 30, "Alle": None}
HOMEOFFICE_LABELS = {"remote": ":green-background[🏠 Remote]", "hybrid": ":blue-background[🏠 Hybrid]"}

st.set_page_config(page_title="Jobfinder", page_icon="💼", layout="wide")


@st.cache_resource
def status_store() -> StatusStore:
    return StatusStore(STATUS_PATH)


def last_run() -> str | None:
    if not DB_PATH.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        row = conn.execute("SELECT run_date, n_new, n_scored, n_hits FROM runs ORDER BY run_date DESC LIMIT 1").fetchone()
        conn.close()
    except sqlite3.Error:
        return None
    if not row:
        return None
    d = row[0].split("-")
    return f"Letzter Lauf: {d[2]}.{d[1]}.{d[0]} – {row[2]} bewertet, {row[3]} Top-Treffer"


def save_status(url_key: str) -> None:
    status_store().set(url_key, status=st.session_state[f"status_{url_key}"])


def save_note(url_key: str) -> None:
    status_store().set(url_key, note=st.session_state[f"note_{url_key}"])


def score_badge(score: int | None) -> str:
    if score is None:
        return ":gray-background[–]"
    color = "green" if score >= 9 else "blue" if score >= cfg.min_score else "gray"
    return f":{color}-background[**{score}/10**]"


# --- Seitenleiste --------------------------------------------------------------
with st.sidebar:
    st.header("💼 Jobfinder")
    if st.button("🔄 Neue Jobs von GitHub laden", use_container_width=True, type="primary"):
        try:
            with st.spinner("Lade Datenbank vom Branch 'state' ..."):
                st.success(sync_from_github(ROOT, DB_PATH))
        except RuntimeError as exc:
            st.error(f"Laden fehlgeschlagen: {exc}")
    info = last_run()
    if info:
        st.caption(info)

    st.divider()
    st.subheader("Filter")
    min_score = st.slider("Mindestscore", 0, 10, cfg.min_score)
    period = st.selectbox("Zeitraum (gefunden)", list(PERIODS), index=1)
    statuses = st.multiselect(
        "Status", STATUSES, default=[s for s in STATUSES if s not in ("Absage", "Uninteressant")]
    )
    sites = st.multiselect("Börse", list(SITE_NAMES), format_func=SITE_NAMES.get, placeholder="Alle Börsen")
    homeoffice_only = st.toggle("🏠 Nur mit Homeoffice (Remote/Hybrid)")
    text = st.text_input("Suche (Titel, Firma, Ort, Begründung)")
    sort = st.radio("Sortierung", ["Neueste zuerst", "Bester Score zuerst", "Homeoffice zuerst"])

# --- Daten -------------------------------------------------------------------------
all_jobs = status_store().apply(load_jobs(DB_PATH))

if not all_jobs:
    st.title("Noch keine Jobs")
    st.info(
        "Die Datenbank ist leer oder noch nicht geladen. Klicke links auf **Neue Jobs von GitHub laden**.\n\n"
        "Kommt dort eine Meldung, dass es den Branch `state` noch nicht gibt: Der tägliche Workflow auf GitHub "
        "ist noch nicht gelaufen (Actions → *Daily job search* → *Run workflow*, ohne `dry_run`)."
    )
    st.stop()

jobs = filter_jobs(all_jobs, min_score=min_score, statuses=statuses or None, days=PERIODS[period],
                   sites=sites or None, text=text, homeoffice_only=homeoffice_only)
if sort == "Bester Score zuerst":
    jobs.sort(key=lambda j: (-(j.score or 0), WORK_MODE_RANK.get(j.arbeitsmodell, 2)))
elif sort == "Homeoffice zuerst":
    jobs.sort(key=lambda j: (WORK_MODE_RANK.get(j.arbeitsmodell, 2), -(j.score or 0)))

# --- Kennzahlen ---------------------------------------------------------------------
recent_hits = filter_jobs(all_jobs, min_score=cfg.min_score, days=7)
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Angezeigt", len(jobs))
c2.metric(f"Top-Treffer (≥ {cfg.min_score}) 7 Tage", len(recent_hits))
c3.metric("davon mit Homeoffice", sum(j.arbeitsmodell in ("remote", "hybrid") for j in recent_hits))
c4.metric("Gemerkt", sum(j.status == "Gemerkt" for j in all_jobs))
c5.metric("Beworben", sum(j.status in ("Beworben", "Gespräch") for j in all_jobs))

if not jobs:
    st.info("Keine Stellen für diese Filter. Mindestscore senken oder Zeitraum erweitern.")
    st.stop()

MAX_SHOWN = 100
if len(jobs) > MAX_SHOWN:
    st.caption(f"Zeige die ersten {MAX_SHOWN} von {len(jobs)} Stellen – Filter eingrenzen, um mehr zu sehen.")

# --- Liste ---------------------------------------------------------------------------
for j in jobs[:MAX_SHOWN]:
    with st.container(border=True):
        head, badge = st.columns([10, 2])
        head.markdown(f"#### [{j.title}]({j.url})")
        meta = " · ".join(x for x in (
            j.company, j.location, SITE_NAMES.get(j.site, j.site),
            f"gefunden {j.first_seen.astimezone().strftime('%d.%m.%Y')}",
        ) if x)
        head.caption(meta)
        badge.markdown(score_badge(j.score))
        if j.arbeitsmodell in HOMEOFFICE_LABELS:
            badge.markdown(HOMEOFFICE_LABELS[j.arbeitsmodell])

        if j.begruendung:
            st.write(j.begruendung)
        skills = []
        if j.passende_skills:
            skills.append("✅ " + ", ".join(j.passende_skills))
        if j.fehlende_skills:
            skills.append("❌ " + ", ".join(j.fehlende_skills))
        if skills:
            st.caption("   ·   ".join(skills))

        s_col, n_col, l_col = st.columns([2, 5, 2], vertical_alignment="bottom")
        s_col.selectbox("Status", STATUSES, index=STATUSES.index(j.status), key=f"status_{j.url_key}",
                        on_change=save_status, args=(j.url_key,))
        n_col.text_input("Notiz", value=j.note, key=f"note_{j.url_key}", on_change=save_note, args=(j.url_key,),
                         placeholder="z. B. Bewerbung bis 15.11., Ansprechpartnerin ...")
        l_col.link_button("Zur Stelle ↗", j.url, use_container_width=True)
