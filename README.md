# Jobfinder

Täglicher Job-Agent für Werkstudenten- und Praktikumsstellen in Wien.

1. holt neue Stellen der letzten 24 h von **LinkedIn, Indeed und Google Jobs** (über [python-jobspy](https://github.com/speedyapply/JobSpy)),
2. filtert grob vor (Ausschlusswörter, Duplikate, schon gesehene Stellen), damit keine LLM-Kosten für offensichtlich unpassende Stellen entstehen,
3. bewertet jede Stelle mit **Claude** gegen deinen Lebenslauf (Score 0–10 + Begründung + passende/fehlende Skills),
4. meldet die Treffer (Score ≥ 7) als **GitHub-Issue**, das dir zugewiesen wird – GitHub schickt dir dazu eine Mail;
   ohne Treffer gibt es keine Benachrichtigung (lokal alternativ als eigene HTML-Mail über Gmail),
5. zeigt alle bewerteten Stellen in einem **lokalen Dashboard** mit Filtern, Status (gemerkt, beworben, …) und Notizen.

Bewirbt sich **nicht** automatisch.

```
main.py              CLI und Ablauf
dashboard.py         lokales Dashboard (Webserver, nur Standardbibliothek)
web/                 Oberfläche des Dashboards (HTML/CSS/JS)
config.yaml          Suchbegriffe, Ort, Filter, Modell, Mindestscore
cv.md                dein Lebenslauf (Vorlage ausfüllen!)
src/scrape.py        Scraping je Börse × Suchbegriff, Fehler isoliert, Pausen, 1 Retry bei HTTP 429
src/filters.py       Ausschlusswörter, Normalisierung, Dedup-Schlüssel
src/db.py            SQLite: gesehene Jobs + Läufe
src/score.py         Claude-Scoring (strukturierte JSON-Ausgabe, Validierung, 1 Retry, Prompt-Caching)
src/notify.py        Benachrichtigung: GitHub-Issue (Standard) oder HTML-Mail per Gmail-SMTP, Konsolenausgabe
src/dashboard_data.py  Daten fürs Dashboard: Jobs laden, Status speichern, DB von GitHub holen
tests/               Unit-Tests (Filter, Dedup, JSON-Parsing, Pipeline)
.github/workflows/   täglicher Lauf + Tests
```

## Lokal einrichten

Python 3.11 oder neuer:

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

1. **`cv.md` ausfüllen.** Stichpunkte reichen; je konkreter Skills und Stundenwunsch, desto besser die Scores.
2. **`config.yaml` anpassen**: Suchbegriffe, Remote-Suche, Ausschlusswörter, `min_score` und `preferences`.
   `preferences` enthält auch die Bewertungsregeln (z. B. „Plan-B-Stelle höchstens 7“) und geht wörtlich an das LLM –
   wenn sich deine Suche ändert, reicht es, diesen Text anzupassen.
3. **Secrets als Umgebungsvariablen setzen** (nie ins Repo schreiben):

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
export SMTP_USER="deine.adresse@gmail.com"
export SMTP_PASS="abcdefghijklmnop"     # Gmail-App-Passwort, siehe unten
export MAIL_TO="deine.adresse@gmail.com"
```

### Ausführen

```bash
# 1) Nur scrapen + vorfiltern, Ergebnis als CSV (kein API-Key nötig)
python main.py --dry-run --no-score --csv jobs.csv

# 2) Scrapen + 5 Stellen bewerten, Ausgabe in der Konsole + preview.html (keine Mail, DB bleibt unverändert)
python main.py --dry-run --limit 5

# 3) Echter Lauf: benachrichtigen + gesehene Jobs in data/jobs.db speichern
#    (lokal nur mit notify_via: smtp in config.yaml – Issues legt nur GitHub Actions an)
python main.py --force

# Tests
python -m pytest -q
```

| Flag | Wirkung |
|---|---|
| `--dry-run` | keine Mail, **keine DB-Änderung** → beliebig oft wiederholbar; Ergebnis in der Konsole, HTML-Vorschau in `preview.html` |
| `--no-score` | kein LLM; nur Scraping + Filter (sinnvoll mit `--csv`) |
| `--limit N` | höchstens N Stellen bewerten (überschreibt `max_jobs_to_score`) |
| `--csv PFAD` | bewertete (bzw. mit `--no-score` gefilterte) Stellen als CSV |
| `--preview PFAD` | Vorschau als Datei speichern (HTML-Mail + `.md` fürs Issue) |
| `--rescore` | bereits bewertete Stellen neu bewerten (nach geänderten Präferenzen) |
| `--hours-old N` | Zeitraum in Stunden statt `hours_old` aus der Config, z. B. `72` |
| `--test-notification` | nur eine Test-Benachrichtigung schicken, keine Suche |
| `--force` | Uhrzeit-Prüfung (ab 7:00 Wien) und „heute schon gelaufen“ ignorieren |
| `-v` | ausführliches Log (u. a. welche Stelle wegen welches Wortes ausgeschlossen wurde) |

## Dashboard auf dem iPad (GitHub Codespace)

Auf dem iPad läuft kein Python – das Dashboard läuft dort in einem **GitHub Codespace** (kleiner Cloud-Rechner zu
diesem Repo) und wird in Safari geöffnet. Nur du hast Zugriff (GitHub-Login), kein weiteres Konto nötig. Persönliche
GitHub-Konten haben 60 Codespace-Stunden pro Monat frei.

1. In Safari öffnen: <https://codespaces.new/nilsvonchossy-arch/Jobfinder> → **Create codespace**.
   Beim ersten Mal dauert das 2–3 Minuten (Python-Pakete werden installiert).
2. Das Dashboard startet automatisch und lädt die neuesten Jobs. Unten im Bereich **PORTS** bei
   *Jobfinder-Dashboard (8501)* aufs **Globus-Symbol** tippen → das Dashboard öffnet sich in einem neuen Tab.
3. Im Dashboard-Tab: *Teilen* → **Zum Home-Bildschirm**.
4. Später: <https://github.com/codespaces> öffnen und deinen Jobfinder-Codespace antippen, um ihn zu wecken
   (nach 30 Minuten ohne Nutzung schläft er ein, der Start dauert ca. 30–60 Sekunden).

Status und Notizen liegen im Codespace (`data/meine_status.db`) und bleiben erhalten, solange der Codespace existiert.
GitHub löscht Codespaces nach 30 Tagen ohne Nutzung – einmal im Monat öffnen reicht.

## Dashboard auf dem Laptop (Mac/Windows)

Eine kleine Web-App im Apple-Stil, die nur auf deinem Laptop läuft. Sie zeigt alle bewerteten Stellen mit Score,
Begründung, Skills und 🏠-Homeoffice-Markierung. Pro Stelle setzt du einen Status (Neu, Gemerkt, Beworben, Gespräch,
Absage, Uninteressant) und eine Notiz. Beides wird sofort gespeichert, Statusänderungen kannst du rückgängig machen.

- **Tabs:** Offen · Neu · Gemerkt · Beworben · Archiv (Absage/Uninteressant)
- **Filter:** Suche (Taste `/`), Zeitraum, Mindestscore, nur Homeoffice; Sortierung nach Datum, Score oder Homeoffice
- Hell/Dunkel folgt deinem System; reduzierte Bewegung/Transparenz und erhöhter Kontrast werden berücksichtigt.

**Einmalig einrichten** (Git und Python 3.11+ müssen installiert sein):

```bash
git clone https://github.com/nilsvonchossy-arch/Jobfinder.git
cd Jobfinder
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

**Starten** (jedes Mal):

```bash
cd Jobfinder
source .venv/bin/activate            # Windows: .venv\Scripts\activate
git pull                             # holt Code-Updates
python dashboard.py
```

Der Browser öffnet sich unter <http://localhost:8501> (anderer Port: `python dashboard.py --port 9000`). Beenden mit
`Strg+C`. Mit **„Neue Jobs laden“** holst du den aktuellen Stand des täglichen Laufs vom Branch `state`. Dafür muss
`git` auf deinem Laptop Zugriff auf das private Repo haben (z. B. über die GitHub-Anmeldung beim ersten `git clone`).

- Der Server hört nur auf `localhost` und nimmt keine Anfragen von anderen Rechnern oder fremden Webseiten an.
- **Status und Notizen** liegen nur auf deinem Laptop in `data/meine_status.db`. Sie werden nie hochgeladen und vom
  täglichen Lauf nicht verändert. Wenn du den Ordner löschst, sind sie weg; zum Sichern die Datei kopieren.
- Das Laden ersetzt `data/jobs.db` durch den GitHub-Stand. Die vorherige Version bleibt als `data/jobs.db.bak` liegen.

## Benachrichtigung

Standard ist `notify_via: github_issue` in `config.yaml`: Bei Treffern legt der tägliche Lauf ein Issue
„X neue Jobs für dich – <Datum>“ an und weist es dir zu. Dafür braucht es **kein Secret** – der Workflow nutzt sein
eingebautes `GITHUB_TOKEN` (`permissions: issues: write`). GitHub schickt dir eine Mail, wenn dir ein Issue
zugewiesen wird. Falls keine ankommt: github.com → Settings → Notifications → „Participating, @mentions and custom“
→ Email aktivieren.

**Warum nicht direkt per Gmail?** Gmail blockiert SMTP-Anmeldungen von den Servern von GitHub Actions (getestet am
03.11.2026: Gmail bricht die Verbindung auch für ein frei erfundenes Konto ab). `notify_via: smtp` funktioniert
deshalb nur, wenn du `main.py` auf deinem eigenen Rechner laufen lässt – dafür ist der Abschnitt unten.

Test ohne Suche (ca. 1 Minute): Actions → *Daily job search* → *Run workflow* → `test_notification` anhaken.
Lokal: `python main.py --test-notification`.

## Gmail-App-Passwort (nur für `notify_via: smtp`, lokal)

Gmail akzeptiert dein normales Passwort nicht für SMTP. Du brauchst ein App-Passwort:

1. Im Google-Konto die **Bestätigung in zwei Schritten** aktivieren: <https://myaccount.google.com/signinoptions/twosv>
2. Ein App-Passwort erstellen: <https://myaccount.google.com/apppasswords>, Name z. B. „Jobfinder“.
3. Das 16-stellige Passwort (ohne Leerzeichen) als `SMTP_PASS` verwenden. `SMTP_USER` ist deine Gmail-Adresse.

Der Versand läuft über `smtp.gmail.com:465` (SSL). `MAIL_TO` kann dieselbe Adresse sein.

## GitHub Actions (täglich 7:00 Wiener Zeit)

Der Workflow `.github/workflows/daily.yml` läuft ohne eigenen Server.

1. **Secret anlegen**: Repo → *Settings* → *Secrets and variables* → *Actions* → *New repository secret*:
   `ANTHROPIC_API_KEY`. (`SMTP_USER`, `SMTP_PASS`, `MAIL_TO` werden nur für `notify_via: smtp` gebraucht.)
2. **`cv.md` ausfüllen und pushen.** Das Repo ist privat; der Lebenslauf liegt also nicht öffentlich.
3. **Testlauf**: *Actions* → *Daily job search* → *Run workflow* → `dry_run` anhaken.
   Ergebnis (`preview.html`, `jobs.csv`) liegt danach als Artefakt *dry-run-ergebnis* am Lauf.
4. **Echter Lauf**: noch einmal *Run workflow* ohne `dry_run`. Danach läuft der Workflow täglich automatisch.

**Uhrzeit:** GitHub-Cron kennt nur UTC. Deshalb sind zwei Zeiten eingetragen (05:00 und 06:00 UTC). Der Workflow
läuft weiter, sobald es in Wien 7 Uhr oder später ist, und `main.py` läuft pro Tag nur einmal. So passt es in
Sommer- und Winterzeit. GitHub startet geplante Läufe oft 5–30 Minuten verspätet; der Lauf dauert ca. 15–25 Minuten, die Benachrichtigung
kommt also meist zwischen 7:20 und 8:00.

**Wo liegt die Datenbank?** Auf dem eigenen Branch **`state`** (nur `jobs.db`), nicht im Actions-Cache:

- Ein Actions-Cache wird nach 7 Tagen ohne Zugriff oder bei Platzmangel gelöscht. Dann kämen alle Stellen noch einmal.
- Auf `state` ist die DB dauerhaft gespeichert und versioniert. `main` bleibt frei von täglichen Bot-Commits.
- Die DB wird auch nach einem Fehler gespeichert, damit schon bewertete Stellen nicht erneut Kosten verursachen.
- Zurücksetzen: Branch `state` löschen. Beim nächsten Lauf wird er leer neu angelegt.
- Lokal ansehen: `git fetch origin state && git show origin/state:jobs.db > jobs.db`, dann z. B. `sqlite3 jobs.db "select score, title, company from seen_jobs order by first_seen desc limit 20"`.

## Wie wird dedupliziert?

Eine Stelle gilt als bereits gesehen, wenn **einer** dieser Schlüssel schon in der DB steht:

- **URL-Schlüssel**: LinkedIn → Job-ID, Indeed → `jk`-Parameter, sonst die URL ohne Tracking-Parameter (`utm_*`, `trk`, `refId`, …).
- **Titel + Firma**: kleingeschrieben, Umlaute aufgelöst, Gender-Zusätze wie „(m/w/d)“ und Rechtsformen wie „GmbH“/„AG“ entfernt.
  Damit wird dieselbe Stelle auf LinkedIn und Indeed nur einmal bewertet.

Gespeichert werden alle bewerteten Stellen (auch mit Score < 7), Stellen mit Ausschlusswort und Stellen, deren Bewertung zweimal fehlschlug. Jede Stelle kostet also höchstens einmal LLM-Tokens.

## Kosten

Standardmodell ist `claude-haiku-5-5` (0,10 $ / 1M Input-Tokens, 0,50 $ / 1M Output-Tokens). Lebenslauf und Anweisungen
stehen im System-Prompt und werden per Prompt-Caching wiederverwendet. Bei ~60 neuen Stellen pro Tag mit je ~1.500 Tokens
Beschreibung kostet ein Lauf ungefähr 0,02–0,05 $ (unter 1,50 $ im Monat). Das Modell lässt sich in `config.yaml` (`model:`) ändern. `max_jobs_to_score`
deckelt die Anzahl pro Lauf; was darüber hinausgeht, wird beim nächsten Lauf bewertet.

GitHub Actions braucht pro Lauf etwa 5–10 Minuten; das passt in die 2.000 Freiminuten pro Monat für private Repos.

## Robustheit und Grenzen

- Blockt eine Börse (HTTP 429) oder wirft einen Fehler, wird einmal nach 20–35 s erneut versucht. Blockt sie weiter, wird sie
  für den Rest des Laufs übersprungen. Die anderen Börsen laufen normal weiter; alle Fehler stehen am Ende im Log.
- Zwischen Requests liegen 3–6 s zufällige Pause (`pause_seconds`).
- **Google Jobs** liefert über jobspy derzeit oft keine Ergebnisse. Nach zwei leeren Antworten wird Google für den Lauf ausgelassen.
- **Remote-Suche:** Die öffentliche LinkedIn-Suche hat keinen Remote-Filter (jobspy ignoriert `is_remote` für LinkedIn).
  Deshalb wird landesweit mit „remote“ im Suchbegriff gesucht; Stellen außerhalb von Wien kommen nur zum LLM, wenn die
  Anzeige vollständig remote erwähnt („100 % remote“, „ortsunabhängig“, „deutschlandweit“ …). Das ist eine Heuristik –
  einzelne Remote-Stellen können durchrutschen oder fehlen.
- LinkedIn begrenzt anonyme Abfragen. Werden es zu viele, `results_wanted` oder die Anzahl der Suchbegriffe reduzieren.
- Die Scores sind eine Vorauswahl. Vor einer Bewerbung die Stelle selbst lesen.
