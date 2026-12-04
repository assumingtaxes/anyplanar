"""The app's local server: access rules, the analyse flow, manual mode, and (when PrusaSlicer is
installed, as a stand-in for Bambu Studio) the whole make-it-smooth flow."""

import json
import shutil
import threading
import time
import urllib.error
import urllib.request

import pytest

from anyplanar import paths


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("ANYPLANAR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ANYPLANAR_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setenv("ANYPLANAR_ALLOW_PRUSA", "1")
    from anyplanar.app.server import make_server

    srv, app = make_server(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield app
    srv.shutdown()


def call(app, path, method="GET", body=None, headers=None, token=True, host=None):
    h = dict(headers or {})
    if token:
        h["X-Anyplanar-Token"] = app.token
    if isinstance(body, dict):
        body = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(f"http://127.0.0.1:{app.port}{path}", data=body, method=method, headers=h)
    if host:
        req.add_unredirected_header("Host", host)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read()
            return r.status, (json.loads(data) if r.headers.get("Content-Type", "").startswith("application/json") else data)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def wait(app, task, limit=600):
    t0 = time.time()
    while task["state"] == "running":
        assert time.time() - t0 < limit
        time.sleep(0.2)
        _, task = call(app, f"/api/tasks/{task['id']}")
    return task


def test_access_rules(server):
    code, page = call(server, "/", token=False)
    assert code == 200 and server.token.encode() in page
    assert call(server, "/api/status", token=False)[0] == 403
    assert call(server, "/api/status", host="evil.example:80")[0] == 403
    assert call(server, "/../pyproject.toml", token=False)[0] == 404
    code, st = call(server, "/api/status")
    assert code == 200 and {s["id"] for s in st["samples"]} >= {"wave", "dome"}


def test_analyze_options_and_manual_mode(server):
    code, job = call(server, "/api/samples/wave", "POST")
    assert code == 200 and job["status"] == "new"
    task = wait(server, call(server, f"/api/jobs/{job['id']}/analyze", "POST", {"auto_rotate": False})[1])
    assert task["state"] == "done", task
    a = task["result"]["analysis"]
    assert a["verdict"] == "great" and a["smooth_percent"] >= 95
    code, prev = call(server, f"/api/jobs/{job['id']}/preview")
    assert code == 200 and prev["positions"] and prev["classes"]
    code, j = call(server, f"/api/jobs/{job['id']}/options", "POST", {"infill_percent": 30, "plate_type": "Cool Plate"})
    assert j["options"]["infill_percent"] == 30 and j["options"]["plate_type"] == "Cool Plate"
    # manual mode: prepare, download the squashed model
    task = wait(server, call(server, f"/api/jobs/{job['id']}/prepare", "POST")[1])
    assert task["state"] == "done"
    code, data = call(server, f"/api/jobs/{job['id']}/download/warped?t={server.token}", token=False)
    assert code == 200 and data[:2] == b"PK"
    # a model dropped where a sliced file is expected gets a helpful message
    code, err = call(server, f"/api/jobs/{job['id']}/import", "POST", b"PK..", {"X-Filename": "part.3mf"})
    assert code == 400 and "sliced" in err["error"]


def test_rejects_unknown_files(server):
    code, err = call(server, "/api/jobs", "POST", b"hello", {"X-Filename": "notes.txt"})
    assert code == 400 and "3MF" in err["error"]


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_make_it_smooth_end_to_end(server):
    _, job = call(server, "/api/samples/wave", "POST")
    assert wait(server, call(server, f"/api/jobs/{job['id']}/analyze", "POST", {})[1])["state"] == "done"
    task = wait(server, call(server, f"/api/jobs/{job['id']}/make", "POST")[1])
    assert task["state"] == "done", task
    j = task["result"]["job"]
    assert j["status"] == "done" and j["result"]["check"]["ok"] and j["result_exists"]
    code, tp = call(server, f"/api/jobs/{job['id']}/toolpaths")
    assert code == 200 and tp["count"] > 1000
    # the sliced file from this job, dropped on the start screen, finds its job again
    sliced = next((paths.jobs_dir() / job["id"] / "slice").glob("*.gcode"))
    task = wait(server, call(server, "/api/import", "POST", sliced.read_bytes(), {"X-Filename": "x.gcode"})[1])
    assert task["state"] == "done" and task["job"] == job["id"]
