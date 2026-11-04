"""Lokales Job-Dashboard – kleiner Webserver nur mit der Python-Standardbibliothek.

Start:  python dashboard.py            (öffnet http://localhost:8501 im Browser)
        python dashboard.py --port 9000 --no-browser
"""
from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
from urllib.parse import parse_qs, urlsplit

from src.config import load_config
from src.dashboard_data import STATUSES, StatusStore, job_to_dict, last_run, load_jobs, sync_from_github

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
MAX_BODY = 64 * 1024
MAX_NOTE = 2000


class App:
    """Zustand des Servers: Pfade + Status-Speicher (thread-sicher)."""

    def __init__(self, root: Path = ROOT, db_path: Path | None = None, status_path: Path | None = None):
        cfg = load_config(root / "config.yaml")
        self.root = root
        self.min_score = cfg.min_score
        self.db_path = db_path or root / cfg.db_path
        self.status = StatusStore(status_path or root / "data" / "meine_status.db")
        self.lock = threading.Lock()
        # Sitzungs-Token für Aktionen per GET (die Codespaces-Weiterleitung blockiert POST an private Ports).
        # Nur die eigene Seite kann es über /api/jobs lesen – fremde Webseiten nicht (Same-Origin-Policy).
        self.token = secrets.token_urlsafe(24)

    def token_ok(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(token, self.token)

    def jobs_payload(self) -> dict:
        with self.lock:
            jobs = self.status.apply(load_jobs(self.db_path))
        return {
            "jobs": [job_to_dict(j) for j in jobs],
            "statuses": STATUSES,
            "min_score": self.min_score,
            "last_run": last_run(self.db_path),
            "db_exists": self.db_path.exists(),
            "token": self.token,
        }

    def set_status(self, data: dict) -> dict:
        job_id = data.get("id")
        status, note = data.get("status"), data.get("note")
        if not isinstance(job_id, str) or not job_id:
            raise ValueError("id fehlt")
        if status is not None and status not in STATUSES:
            raise ValueError(f"Unbekannter Status: {status}")
        if note is not None and (not isinstance(note, str) or len(note) > MAX_NOTE):
            raise ValueError("Notiz ungültig oder zu lang")
        with self.lock:
            self.status.set(job_id, status=status, note=note)
        return {"ok": True}

    def sync(self) -> dict:
        with self.lock:
            return {"message": sync_from_github(self.root, self.db_path)}


LOCAL_HOSTS = ("localhost", "127.0.0.1")


def codespace_host(port: int, env=os.environ) -> str | None:
    """Private Weiterleitungs-Adresse, wenn das Dashboard in einem GitHub Codespace läuft (z. B. fürs iPad)."""
    name, domain = env.get("CODESPACE_NAME"), env.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN")
    return f"{name}-{port}.{domain}".lower() if name and domain else None


def request_allowed(host_header: str, origin: str | None, port: int, codespace: str | None) -> bool:
    """Nur Aufrufe an localhost bzw. die eigene Codespace-Adresse annehmen (Schutz gegen DNS-Rebinding und
    Anfragen fremder Webseiten)."""
    host = (host_header or "").split(":")[0].lower()
    if host not in LOCAL_HOSTS and not (codespace and host == codespace):
        return False
    if origin:
        o = urlsplit(origin)
        if o.hostname in LOCAL_HOSTS and o.port == port:
            return True
        return bool(codespace and o.hostname == codespace and o.scheme == "https")
    return True


def make_handler(app: App, port_ref: list[int]):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Jobfinder"

        def log_message(self, fmt, *args):  # ruhige Konsole
            pass

        # --- Hilfen -------------------------------------------------------
        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data: dict) -> None:
            self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def _host_ok(self) -> bool:
            port = port_ref[0]
            return request_allowed(self.headers.get("Host") or "", self.headers.get("Origin"), port,
                                   codespace_host(port))

        # --- Routen -------------------------------------------------------
        def do_GET(self) -> None:
            if not self._host_ok():
                return self._json(403, {"error": "forbidden"})
            parts = urlsplit(self.path)
            path = parts.path
            if path == "/api/jobs":
                return self._json(200, app.jobs_payload())
            if path in ("/api/status", "/api/sync"):
                q = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
                if not app.token_ok(q.pop("t", None)):
                    return self._json(403, {"error": "Sitzung abgelaufen – Seite neu laden"})
                try:
                    if path == "/api/status":
                        return self._json(200, app.set_status(q))
                    return self._json(200, app.sync())
                except ValueError as exc:
                    return self._json(400, {"error": str(exc)})
                except RuntimeError as exc:
                    return self._json(502, {"error": str(exc)})
            if path == "/":
                path = "/index.html"
            file = (WEB_DIR / path.lstrip("/")).resolve()
            if not file.is_relative_to(WEB_DIR.resolve()) or not file.is_file():
                return self._json(404, {"error": "not found"})
            ctype = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript",):
                ctype += "; charset=utf-8"
            self._send(200, file.read_bytes(), ctype)

        def do_POST(self) -> None:
            if not self._host_ok():
                return self._json(403, {"error": "forbidden"})
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._json(415, {"error": "JSON erwartet"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._json(413, {"error": "zu groß"})
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._json(400, {"error": "ungültiges JSON"})
            path = urlsplit(self.path).path
            try:
                if path == "/api/status":
                    return self._json(200, app.set_status(data if isinstance(data, dict) else {}))
                if path == "/api/sync":
                    return self._json(200, app.sync())
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            except RuntimeError as exc:  # Sync-Fehler mit verständlicher Meldung
                return self._json(502, {"error": str(exc)})
            return self._json(404, {"error": "not found"})

    return Handler


def serve(app: App, port: int, open_browser: bool = True) -> None:
    port_ref = [port]
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app, port_ref))
    port_ref[0] = server.server_address[1]
    cs = codespace_host(port_ref[0])
    url = f"https://{cs}" if cs else f"http://localhost:{port_ref[0]}"
    print(f"Jobfinder-Dashboard läuft auf {url}  (Beenden mit Strg+C)", flush=True)
    if open_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBeendet.")
    finally:
        server.server_close()


def main() -> None:
    p = argparse.ArgumentParser(description="Lokales Job-Dashboard")
    p.add_argument("--port", type=int, default=8501)
    p.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    p.add_argument("--sync", action="store_true", help="Beim Start die neuesten Jobs von GitHub laden")
    args = p.parse_args()
    app = App()
    if args.sync:
        try:
            print(app.sync()["message"], flush=True)
        except RuntimeError as exc:
            print(f"Jobs konnten nicht geladen werden: {exc}", flush=True)
    serve(app, args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
