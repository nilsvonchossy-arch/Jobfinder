import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

import dashboard
from src.db import JobDB
from src.models import Job, ScoreResult


@pytest.fixture
def server(tmp_path):
    (tmp_path / "config.yaml").write_text("search_terms: [x]\nmin_score: 7\n")
    db_path = tmp_path / "jobs.db"
    with JobDB(db_path) as db:
        j = Job("Werkstudent KI", "ACME", "Wien", "https://www.linkedin.com/jobs/view/42", "linkedin")
        j.score = ScoreResult(score=9, begruendung="passt", arbeitsmodell="remote")
        db.mark_seen(j, status="scored", notified=True)
        db.record_run("2026-11-03", 10, 5, 4, 1)
    app = dashboard.App(root=tmp_path, db_path=db_path, status_path=tmp_path / "status.db")
    port_ref = [0]
    srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.make_handler(app, port_ref))
    port_ref[0] = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield port_ref[0]
    srv.shutdown()
    srv.server_close()


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Host": f"localhost:{port}", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=data, headers=h)
    res = conn.getresponse()
    raw = res.read()
    conn.close()
    try:
        return res.status, json.loads(raw)
    except json.JSONDecodeError:
        return res.status, raw


def test_jobs_payload(server):
    code, data = request(server, "GET", "/api/jobs")
    assert code == 200
    assert data["min_score"] == 7 and data["db_exists"] is True
    assert data["last_run"] == {"date": "2026-11-03", "new": 5, "scored": 4, "hits": 1}
    (job,) = data["jobs"]
    assert job["id"] == "linkedin:42" and job["arbeitsmodell"] == "remote" and job["status"] == "Neu"


def test_set_status_and_note_persist(server):
    assert request(server, "POST", "/api/status", {"id": "linkedin:42", "status": "Gemerkt"})[0] == 200
    assert request(server, "POST", "/api/status", {"id": "linkedin:42", "note": "Anschreiben bis Fr"})[0] == 200
    (job,) = request(server, "GET", "/api/jobs")[1]["jobs"]
    assert job["status"] == "Gemerkt" and job["note"] == "Anschreiben bis Fr"


@pytest.mark.parametrize("body", [
    {"id": "linkedin:42", "status": "Quatsch"}, {"status": "Neu"}, {"id": "linkedin:42", "note": "x" * 3000},
])
def test_invalid_status_requests(server, body):
    assert request(server, "POST", "/api/status", body)[0] == 400


def test_rejects_foreign_host_and_origin(server):
    assert request(server, "GET", "/api/jobs", headers={"Host": "evil.example"})[0] == 403
    code, _ = request(server, "POST", "/api/status", {"id": "linkedin:42", "status": "Neu"},
                      headers={"Origin": "https://evil.example"})
    assert code == 403


def test_requires_json_content_type(server):
    code, _ = request(server, "POST", "/api/status", {"id": "x"}, headers={"Content-Type": "text/plain"})
    assert code == 415


def test_static_files_and_traversal(server):
    code, body = request(server, "GET", "/")
    assert code == 200 and b"<title>Jobfinder</title>" in body
    assert request(server, "GET", "/app.js")[0] == 200
    assert request(server, "GET", "/../config.yaml")[0] == 404
    assert request(server, "GET", "/%2e%2e/config.yaml")[0] == 404


def test_request_allowed_local_and_codespace():
    from dashboard import codespace_host, request_allowed
    cs = codespace_host(8501, {"CODESPACE_NAME": "nils-abc", "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN": "app.github.dev"})
    assert cs == "nils-abc-8501.app.github.dev"
    assert codespace_host(8501, {}) is None
    # lokal
    assert request_allowed("localhost:8501", None, 8501, None)
    assert request_allowed("127.0.0.1:8501", "http://localhost:8501", 8501, None)
    assert not request_allowed("evil.example", None, 8501, None)
    assert not request_allowed("localhost:8501", "http://localhost:9999", 8501, None)
    # Codespace
    assert request_allowed(cs, f"https://{cs}", 8501, cs)
    assert not request_allowed(cs, None, 8501, None)                      # ohne Codespace-Umgebung gesperrt
    assert not request_allowed(cs, f"http://{cs}", 8501, cs)              # nur https
    assert not request_allowed("other-8501.app.github.dev", None, 8501, cs)
    assert not request_allowed(cs, "https://evil.example", 8501, cs)


def test_get_actions_require_session_token(server):
    from urllib.parse import urlencode
    token = request(server, "GET", "/api/jobs")[1]["token"]
    assert len(token) >= 24
    ok = request(server, "GET", "/api/status?" + urlencode({"id": "linkedin:42", "status": "Gemerkt", "t": token}))
    assert ok[0] == 200
    assert request(server, "GET", "/api/status?" + urlencode({"id": "linkedin:42", "note": "", "t": token}))[0] == 200
    (job,) = request(server, "GET", "/api/jobs")[1]["jobs"]
    assert job["status"] == "Gemerkt" and job["note"] == ""
    # ohne / mit falschem Token -> abgewiesen, nichts geändert
    assert request(server, "GET", "/api/status?" + urlencode({"id": "linkedin:42", "status": "Absage"}))[0] == 403
    assert request(server, "GET", "/api/status?" + urlencode({"id": "linkedin:42", "status": "Absage", "t": "x"}))[0] == 403
    assert request(server, "GET", "/api/sync?t=falsch")[0] == 403
    assert request(server, "GET", "/api/jobs")[1]["jobs"][0]["status"] == "Gemerkt"
    # ungültiger Status mit gültigem Token -> 400
    assert request(server, "GET", "/api/status?" + urlencode({"id": "linkedin:42", "status": "Quatsch", "t": token}))[0] == 400
