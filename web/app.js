"use strict";

// --- Konstanten ---------------------------------------------------------------------------
const TABS = [
  { id: "open", label: "Offen", statuses: ["Neu", "Gemerkt", "Beworben", "Gespräch"] },
  { id: "new", label: "Neu", statuses: ["Neu"] },
  { id: "saved", label: "Gemerkt", statuses: ["Gemerkt"] },
  { id: "applied", label: "Beworben", statuses: ["Beworben", "Gespräch"] },
  { id: "archive", label: "Archiv", statuses: ["Absage", "Uninteressant"] },
];
const PERIODS = [["1", "Heute"], ["7", "7 Tage"], ["30", "30 Tage"], ["all", "Alle"]];
const SITE_NAMES = { linkedin: "LinkedIn", indeed: "Indeed", google: "Google Jobs" };
const HOME_RANK = { remote: 0, hybrid: 1, unbekannt: 2, vor_ort: 3 };
const PREFS_KEY = "jobfinder.prefs.v1";

// --- Zustand ------------------------------------------------------------------------------
const state = {
  token: "",
  jobs: [],
  statuses: [],
  minScoreDefault: 7,
  lastRun: null,
  dbExists: false,
  f: { tab: "open", q: "", period: "7", minScore: null, home: false, sort: "new" },
};

const $ = (id) => document.getElementById(id);
const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c) node.append(c);
  return node;
}

function loadPrefs() {
  try {
    const saved = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
    Object.assign(state.f, saved, { q: "" });
  } catch { /* privater Modus o. Ä. – Standardwerte nutzen */ }
}
function savePrefs() {
  try {
    const { q, ...rest } = state.f;
    localStorage.setItem(PREFS_KEY, JSON.stringify(rest));
  } catch { /* egal */ }
}

// --- API ----------------------------------------------------------------------------------
// Aktionen laufen als GET mit Sitzungs-Token: Die Codespaces-Weiterleitung (iPad) blockiert POST an private Ports.
async function api(path, params) {
  let url = path;
  if (params !== undefined) {
    const q = new URLSearchParams({ t: state.token });
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null) q.set(k, v);
    url += "?" + q.toString();
  }
  const res = await fetch(url, { cache: "no-store" });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Fehler ${res.status}`);
  return data;
}

async function loadJobs() {
  const data = await api("/api/jobs");
  state.jobs = data.jobs;
  state.statuses = data.statuses;
  state.minScoreDefault = data.min_score;
  state.lastRun = data.last_run;
  state.dbExists = data.db_exists;
  state.token = data.token;
  if (state.f.minScore === null) state.f.minScore = String(data.min_score);
}

// --- Filtern & Sortieren ------------------------------------------------------------------
function daysAgo(iso) {
  const d = new Date(iso);
  const start = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
  return Math.round((start(new Date()) - start(d)) / 86400000);
}

function matchesBase(j) {
  const f = state.f;
  if ((j.score ?? 0) < Number(f.minScore)) return false;
  if (f.period !== "all" && daysAgo(j.first_seen) >= Number(f.period)) return false;
  if (f.home && !["remote", "hybrid"].includes(j.arbeitsmodell)) return false;
  if (f.q) {
    const hay = `${j.title} ${j.company} ${j.location} ${j.begruendung} ${j.note}`.toLowerCase();
    if (!f.q.toLowerCase().split(/\s+/).every((w) => hay.includes(w))) return false;
  }
  return true;
}
const tabOf = (id) => TABS.find((t) => t.id === id) || TABS[0];
const inTab = (j, tabId) => tabOf(tabId).statuses.includes(j.status);

function visibleJobs() {
  const list = state.jobs.filter((j) => matchesBase(j) && inTab(j, state.f.tab));
  const home = (j) => HOME_RANK[j.arbeitsmodell] ?? 2;
  const byNew = (a, b) => b.first_seen.localeCompare(a.first_seen) || (b.score ?? 0) - (a.score ?? 0);
  const sorters = {
    new: byNew,
    score: (a, b) => (b.score ?? 0) - (a.score ?? 0) || home(a) - home(b) || byNew(a, b),
    home: (a, b) => home(a) - home(b) || (b.score ?? 0) - (a.score ?? 0) || byNew(a, b),
  };
  return list.sort(sorters[state.f.sort] || byNew);
}

// --- Rendering ----------------------------------------------------------------------------
function formatDate(iso) {
  const n = daysAgo(iso);
  if (n <= 0) return "heute";
  if (n === 1) return "gestern";
  if (n < 7) return `vor ${n} Tagen`;
  return new Date(iso).toLocaleDateString("de-AT", { day: "2-digit", month: "2-digit", year: "numeric" });
}
function safeUrl(u) {
  try { const p = new URL(u); return p.protocol === "https:" || p.protocol === "http:" ? p.href : "#"; }
  catch { return "#"; }
}

function renderHeader() {
  const r = state.lastRun;
  let text = "Noch kein Lauf geladen";
  if (r) {
    const [y, m, d] = r.date.split("-");
    text = `Letzter Lauf ${d}.${m}.${y} · ${r.scored} bewertet · ${r.hits} Top-Treffer`;
  }
  $("subtitle").textContent = text;
}

function renderTabs() {
  const tabs = $("tabs");
  tabs.replaceChildren(...TABS.map((t) => {
    const n = state.jobs.filter((j) => matchesBase(j) && inTab(j, t.id)).length;
    return el("button", {
      class: "tab", type: "button", role: "tab", "aria-selected": String(state.f.tab === t.id),
      onclick: () => { state.f.tab = t.id; savePrefs(); render(); },
    }, t.label, el("span", { class: "count", text: String(n) }));
  }));
}

function renderSegmented(container, options, key) {
  container.replaceChildren(...options.map(([value, label]) => el("button", {
    type: "button", "aria-pressed": String(state.f[key] === value),
    onclick: () => { state.f[key] = value; savePrefs(); render(); },
  }, label)));
}

function scoreClass(s) {
  if (s === null || s === undefined) return "low";
  if (s >= 9) return "top";
  if (s >= state.minScoreDefault) return "good";
  return "low";
}

function card(j) {
  const meta = [j.company, j.location, SITE_NAMES[j.site] || j.site, formatDate(j.first_seen)].filter(Boolean).join(" · ");
  const badges = [];
  if (j.arbeitsmodell === "remote") badges.push(el("span", { class: "badge remote", text: "🏠 Remote" }));
  if (j.arbeitsmodell === "hybrid") badges.push(el("span", { class: "badge hybrid", text: "🏠 Hybrid / Homeoffice" }));
  if (j.notified) badges.push(el("span", { class: "badge notified", text: "✉︎ per Mail gemeldet" }));

  const skills = [
    ...j.passende_skills.map((s) => el("span", { class: "skill has", text: `✓ ${s}` })),
    ...j.fehlende_skills.map((s) => el("span", { class: "skill miss", text: `✕ ${s}` })),
  ];

  const status = el("select", { class: "status", "aria-label": "Status" },
    ...state.statuses.map((s) => el("option", { value: s, text: s, selected: s === j.status })));
  const note = el("textarea", { class: "note", rows: "1", placeholder: "Notiz hinzufügen …", "aria-label": "Notiz" });
  note.value = j.note;
  const saved = el("span", { class: "saved", text: "Gespeichert" });

  const node = el("article", { class: "card", "data-id": j.id },
    el("div", { class: "card-head" },
      el("div", { class: "card-main" },
        el("a", { class: "card-title", href: safeUrl(j.url), target: "_blank", rel: "noopener noreferrer", text: j.title }),
        el("div", { class: "meta", text: meta }),
      ),
      el("div", { class: `score ${scoreClass(j.score)}`, "aria-label": `Score ${j.score ?? "–"} von 10` },
        el("b", { text: j.score ?? "–" }), el("small", { text: "/10" })),
    ),
    badges.length ? el("div", { class: "badges" }, badges) : null,
    j.begruendung ? el("p", { class: "reason", text: j.begruendung }) : null,
    skills.length ? el("div", { class: "skills" }, skills) : null,
    el("div", { class: "card-foot" },
      status, note, saved,
      el("a", { class: "btn btn-secondary", href: safeUrl(j.url), target: "_blank", rel: "noopener noreferrer", text: "Zur Stelle ↗" }),
    ),
  );

  status.addEventListener("change", () => changeStatus(j, status.value, node));
  let timer;
  const flushNote = async () => {
    clearTimeout(timer);
    if (note.value === j.note) return;
    const value = note.value;
    try {
      await api("/api/status", { id: j.id, note: value });
      j.note = value;
      saved.classList.add("show");
      setTimeout(() => saved.classList.remove("show"), 1400);
    } catch (e) { toast(`Notiz nicht gespeichert: ${e.message}`, { error: true }); }
  };
  note.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(flushNote, 600); });
  note.addEventListener("blur", flushNote);
  return node;
}

function renderEmpty(list) {
  const empty = $("empty");
  if (list.length) { empty.hidden = true; return; }
  empty.hidden = false;
  if (!state.jobs.length) {
    empty.replaceChildren(
      el("h2", { text: "Noch keine Jobs" }),
      el("p", { text: state.dbExists
        ? "Die Datenbank enthält noch keine bewerteten Stellen. Sobald der tägliche Lauf auf GitHub Stellen bewertet hat, lädst du sie hier mit „Neue Jobs laden“."
        : "Hol dir mit „Neue Jobs laden“ den aktuellen Stand des täglichen Laufs von GitHub." }),
      el("button", { class: "btn btn-primary", type: "button", onclick: sync, text: "Neue Jobs laden" }),
    );
  } else {
    empty.replaceChildren(
      el("h2", { text: "Keine Stellen für diese Filter" }),
      el("p", { text: "Erweitere den Zeitraum, senke den Mindestscore oder wechsle den Tab." }),
      el("button", { class: "btn btn-secondary", type: "button", onclick: resetFilters, text: "Filter zurücksetzen" }),
    );
  }
}

function render() {
  renderTabs();
  renderSegmented($("period"), PERIODS, "period");
  const min = String(state.minScoreDefault);
  const scoreOpts = [["0", "Alle"], ["5", "ab 5"], [min, `ab ${min}`], ["9", "ab 9"]]
    .filter(([v], i, arr) => arr.findIndex(([w]) => w === v) === i);
  renderSegmented($("minscore"), scoreOpts, "minScore");
  $("homeoffice").setAttribute("aria-pressed", String(state.f.home));
  $("sort").value = state.f.sort;

  const list = visibleJobs();
  const home = list.filter((j) => ["remote", "hybrid"].includes(j.arbeitsmodell)).length;
  $("summary").textContent = list.length
    ? `${list.length} ${list.length === 1 ? "Stelle" : "Stellen"}${home ? ` · ${home} mit Homeoffice` : ""}`
    : "";
  $("list").replaceChildren(...list.map(card));
  renderEmpty(list);
}

function resetFilters() {
  Object.assign(state.f, { tab: "open", q: "", period: "all", minScore: "0", home: false });
  $("q").value = "";
  savePrefs();
  render();
}

// --- Aktionen -----------------------------------------------------------------------------
async function changeStatus(job, newStatus, node, { silent = false } = {}) {
  const prev = job.status;
  if (prev === newStatus) return;
  job.status = newStatus;  // sofort reagieren, dann speichern
  try {
    await api("/api/status", { id: job.id, status: newStatus });
  } catch (e) {
    job.status = prev;
    render();
    toast(`Status nicht gespeichert: ${e.message}`, { error: true });
    return;
  }
  if (!inTab(job, state.f.tab) && node && node.isConnected) {
    await collapse(node);
    render();
  } else {
    renderTabs();
  }
  if (!silent) {
    toast(`„${job.title.slice(0, 48)}${job.title.length > 48 ? "…" : ""}“ → ${newStatus}`, {
      undo: () => changeStatus(job, prev, null, { silent: true }).then(render),
    });
  }
}

function collapse(node) {
  if (reduceMotion()) {
    return node.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 150, easing: "ease" }).finished;
  }
  const h = node.offsetHeight;
  return node.animate([
    { opacity: 1, transform: "scale(1)", height: `${h}px`, marginBottom: "0px" },
    { opacity: 0, transform: "scale(0.98)", height: `${h}px`, offset: 0.45 },
    { opacity: 0, transform: "scale(0.98)", height: "0px", paddingTop: "0px", paddingBottom: "0px", marginBottom: "-0.75rem" },
  ], { duration: 380, easing: "cubic-bezier(0.22, 1, 0.36, 1)", fill: "forwards" }).finished;
}

let toastTimer;
function toast(message, { undo, error } = {}) {
  const t = $("toast");
  const action = $("toast-action");
  $("toast-text").textContent = message;
  t.classList.toggle("error", Boolean(error));
  action.hidden = !undo;
  action.onclick = undo ? () => { hideToast(); undo(); } : null;
  t.hidden = false;
  t.classList.add("hide");
  requestAnimationFrame(() => requestAnimationFrame(() => t.classList.remove("hide")));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, undo ? 6000 : 4000);
}
function hideToast() {
  const t = $("toast");
  t.classList.add("hide");
  clearTimeout(toastTimer);
  setTimeout(() => { if (t.classList.contains("hide")) t.hidden = true; }, 400);
}

async function sync() {
  const btn = $("sync");
  if (btn.disabled) return;
  btn.disabled = true;
  btn.classList.add("busy");
  btn.querySelector(".btn-label").textContent = "Lädt …";
  try {
    const res = await api("/api/sync", {});
    await loadJobs();
    renderHeader();
    render();
    toast(res.message);
  } catch (e) {
    toast(e.message, { error: true });
  } finally {
    btn.disabled = false;
    btn.classList.remove("busy");
    btn.querySelector(".btn-label").textContent = "Neue Jobs laden";
  }
}

// --- Start --------------------------------------------------------------------------------
function wire() {
  $("sync").addEventListener("click", sync);
  $("q").addEventListener("input", (e) => { state.f.q = e.target.value.trim(); render(); });
  $("homeoffice").addEventListener("click", () => { state.f.home = !state.f.home; savePrefs(); render(); });
  $("sort").addEventListener("change", (e) => { state.f.sort = e.target.value; savePrefs(); render(); });
  document.addEventListener("keydown", (e) => {
    const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
    if (e.key === "/" && !typing) { e.preventDefault(); $("q").focus(); }
    if (e.key === "Escape" && document.activeElement === $("q")) { $("q").value = ""; state.f.q = ""; render(); }
  });
  const chrome = $("chrome");
  window.addEventListener("scroll", () => chrome.classList.toggle("scrolled", window.scrollY > 4), { passive: true });
}

(async function init() {
  loadPrefs();
  wire();
  try {
    await loadJobs();
  } catch (e) {
    $("subtitle").textContent = "Server nicht erreichbar";
    toast(e.message, { error: true });
    return;
  }
  renderHeader();
  render();
})();
