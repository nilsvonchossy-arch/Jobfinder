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
