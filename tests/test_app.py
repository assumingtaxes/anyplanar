"""The app's local server: access rules, the analyse flow, manual mode, and (when PrusaSlicer is
installed, as a stand-in for Bambu Studio) the whole make-it-smooth flow."""

import base64
import json
import shutil
import threading
import time
import urllib.error
import urllib.request

import numpy as np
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


def test_the_corrugated_sample_is_all_in_reach_without_turning(server):
    _, st = call(server, "/api/status")
    assert "corrugated" in {s["id"] for s in st["samples"]}
    code, job = call(server, "/api/samples/corrugated", "POST")
    assert code == 200
    task = wait(server, call(server, f"/api/jobs/{job['id']}/analyze", "POST", {"filament": "bambu_tpu_95a_hf"})[1])
    assert task["state"] == "done", task
    a = task["result"]["analysis"]
    # 0.6 mm deep waves 5 mm apart are 20.7 deg at the steepest: under the 21.8 deg the analysis
    # grid allows along X and Y, so they need no turning
    assert a["smooth_percent"] == 100 and a["rotation_deg"] == 0
    assert abs(a["top_relief_mm"] - 0.6) < 0.05 and a["max_slope_deg"] < 21.8


def test_size_scales_the_model_and_stays_with_it(server):
    # deeper waves to find the slope limit: only Z of the Corrugated sample, 0.6 -> 1.0 mm deep
    _, job = call(server, "/api/samples/corrugated", "POST")
    assert job["size_mm"] == [50.0, 30.0, 3.6]
    task = wait(server, call(server, f"/api/jobs/{job['id']}/analyze", "POST",
                             {"scale_z_percent": 166.7, "infill_percent": 10})[1])
    assert task["state"] == "done", task
    a, j = task["result"]["analysis"], task["result"]["job"]
    assert np.allclose(a["model_size_mm"], [50, 30, 6.0], atol=0.01)
    assert abs(a["top_relief_mm"] - 1.0) < 0.05 and 30 <= a["max_slope_deg"] <= 34
    assert j["options"]["scale_z_percent"] == 166.7 and j["scale_percent"] == [100, 100, 166.7]
    _, prev = call(server, f"/api/jobs/{job['id']}/preview")
    z = np.frombuffer(base64.b64decode(prev["positions"]), np.float32).reshape(-1, 3)[:, 2]
    assert abs(z.max() - 6.0) < 0.01  # the 3D view shows it at its new size
    # Make it smooth re-checks a size saved without checking (here: back to 100 %) before slicing
    call(server, f"/api/jobs/{job['id']}/options", "POST", {"scale_z_percent": 100})
    task = wait(server, call(server, f"/api/jobs/{job['id']}/prepare", "POST")[1])
    assert task["state"] == "done", task
    j = task["result"]["job"]
    assert j["scale_percent"] == [100, 100, 100] and abs(j["prepared"]["real_top_z"] - 3.6) < 0.01
    # the next model starts at its own size, with the other settings carried over
    _, ramp = call(server, "/api/samples/ramp", "POST")
    task = wait(server, call(server, f"/api/jobs/{ramp['id']}/analyze", "POST", {})[1])
    o = task["result"]["job"]["options"]
    assert (o["scale_x_percent"], o["scale_y_percent"], o["scale_z_percent"]) == (100, 100, 100)
    assert o["infill_percent"] == 10


def test_a_size_too_big_for_the_printer_says_so(server):
    _, job = call(server, "/api/samples/corrugated", "POST")
    assert wait(server, call(server, f"/api/jobs/{job['id']}/analyze", "POST", {})[1])["state"] == "done"
    task = wait(server, call(server, f"/api/jobs/{job['id']}/analyze", "POST",
                             {"scale_x_percent": 600, "scale_y_percent": 600, "scale_z_percent": 600})[1])
    assert task["state"] == "error" and task["code"] == "too_big" and "Size" in task["error"]
    task = wait(server, call(server, f"/api/jobs/{job['id']}/analyze", "POST", {"scale_z_percent": 8000})[1])
    assert task["state"] == "error" and task["code"] == "too_big" and "tall" in task["error"]
    # the model keeps the size it had
    _, j = call(server, f"/api/jobs/{job['id']}")
    assert j["options"]["scale_x_percent"] == 100 and j["analysis"]["model_size_mm"] == [50.0, 30.0, 3.6]


def test_the_3d_view_marks_orange_what_the_smooth_percent_leaves_out(server):
    # 1.2 mm deep waves (37 deg) are too steep in places even turned: about half is out of reach.
    # Up to 0.1.13 the view coloured only what was more than 0.08 mm out (the smooth % counts from
    # 0.05 mm), so a top 0.05 to 0.08 mm out showed green while the ring said it wasn't smooth
    _, job = call(server, "/api/samples/corrugated", "POST")
    task = wait(server, call(server, f"/api/jobs/{job['id']}/analyze", "POST", {"scale_z_percent": 200})[1])
    assert task["state"] == "done", task
    smooth = task["result"]["analysis"]["smooth_percent"]
    assert 40 <= smooth <= 70
    _, prev = call(server, f"/api/jobs/{job['id']}/preview")
    pos = np.frombuffer(base64.b64decode(prev["positions"]), np.float32).reshape(-1, 3)
    tri = pos[np.frombuffer(base64.b64decode(prev["indices"]), np.uint32).reshape(-1, 3)]
    cls = np.frombuffer(base64.b64decode(prev["classes"]), np.uint8)
    area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    orange = 100 * area[cls == 2].sum() / area[cls > 0].sum()
    assert abs(orange - (100 - smooth)) < 8, (orange, smooth)


def test_the_last_settings_carry_over_to_the_next_model(server):
    # a test series: tweak the ironing on one print, and the next model starts from the tweaks
    _, a = call(server, "/api/samples/ramp", "POST")
    assert wait(server, call(server, f"/api/jobs/{a['id']}/analyze", "POST", {"auto_rotate": False})[1])["state"] == "done"
    code, j = call(server, f"/api/jobs/{a['id']}/options", "POST", {"ironing": "smooth", "iron_spacing_mm": 0.1})
    assert code == 200 and j["options"]["ironing"] == "smooth"
    _, b = call(server, "/api/samples/dome", "POST")
    task = wait(server, call(server, f"/api/jobs/{b['id']}/analyze", "POST", {})[1])
    o = task["result"]["job"]["options"]
    assert o["ironing"] == "smooth" and o["iron_spacing_mm"] == 0.1 and o["auto_rotate"] is False


def test_each_filament_keeps_its_own_ironing_and_infill(server):
    # a PLA test series and a TPU one: switching filament brings back that filament's settings
    code, st = call(server, "/api/status")
    ids = [f["id"] for f in st["filaments"]]
    assert ids[0] == "bambu_pla_basic" and "generic_tpu" in ids
    _, a = call(server, "/api/samples/ramp", "POST")
    assert wait(server, call(server, f"/api/jobs/{a['id']}/analyze", "POST", {})[1])["state"] == "done"
    call(server, f"/api/jobs/{a['id']}/options", "POST", {"ironing": "smooth", "iron_speed_mm_s": 25})
    # first time on TPU: its starting values (slower, presses less)
    _, j = call(server, f"/api/jobs/{a['id']}/options", "POST", {"filament": "generic_tpu"})
    o = j["options"]
    assert o["filament"] == "generic_tpu" and o["ironing"] == "off"
    assert o["iron_speed_mm_s"] == 15 and o["iron_press_mm"] == 0.02 and o["iron_cool_min"] == 8
    _, j = call(server, f"/api/jobs/{a['id']}/options", "POST", {"ironing": "smooth", "infill_percent": 10})
    # back to PLA: the PLA tweaks; and to TPU again: the TPU ones
    _, j = call(server, f"/api/jobs/{a['id']}/options", "POST", {"filament": "bambu_pla_basic"})
    o = j["options"]
    assert o["ironing"] == "smooth" and o["iron_speed_mm_s"] == 25 and o["infill_percent"] == 15
    _, j = call(server, f"/api/jobs/{a['id']}/options", "POST", {"filament": "generic_tpu"})
    o = j["options"]
    assert o["ironing"] == "smooth" and o["iron_speed_mm_s"] == 15 and o["infill_percent"] == 10
    # an unknown filament (an old settings file, a typo) falls back to PLA
    _, j = call(server, f"/api/jobs/{a['id']}/options", "POST", {"filament": "nylon"})
    assert j["options"]["filament"] == "bambu_pla_basic"


def test_switching_to_a_filament_saved_before_a_setting_existed(monkeypatch):
    # TPU's settings saved by 0.1.10 have no cooling wait: the TPU's own starting value fills it
    from anyplanar import engine
    from anyplanar.app import server as srv

    old = {"ironing": "smooth", "iron_spacing_mm": 0.1, "iron_flow_percent": 10.0, "iron_speed_mm_s": 15.0,
           "iron_press_mm": 0.02, "infill_percent": 10}
    monkeypatch.setattr(srv, "load_settings", lambda: {"by_filament": {"bambu_tpu_95a_hf": old}})
    pla = engine.asdict(engine.Options(iron_cool_min=0.0))
    o = engine.Options.from_dict(srv.with_filament(pla, {"filament": "bambu_tpu_95a_hf"}))
    assert o.iron_cool_min == 8 and o.iron_spacing_mm == 0.1 and o.infill_percent == 10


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


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_flat_copy_to_compare(server, tmp_path):
    """The same model sliced the normal way: flat layers, saved next to the smooth print."""
    from anyplanar.io import gcode as G

    _, job = call(server, "/api/samples/ramp", "POST")
    assert wait(server, call(server, f"/api/jobs/{job['id']}/analyze", "POST", {})[1])["state"] == "done"
    task = wait(server, call(server, f"/api/jobs/{job['id']}/flat", "POST")[1])
    assert task["state"] == "done", task
    j = task["result"]["job"]
    assert j["flat_file"] == "Ramp_flat.gcode" and j["flat_current"] and j["status"] == "analyzed"
    out = tmp_path / "out" / "Ramp_flat.gcode"
    moves = [ln.move for ln in G.parse(out.read_text(encoding="utf-8")) if ln.move is not None]
    printing = [m for m in moves if m.e > 0 and m.xy_length > 0]
    assert printing and all(abs(m.z1 - m.z0) < 1e-6 for m in printing)  # every layer flat
    tops = sorted({round(m.z1, 3) for m in printing})
    assert len(tops) > 40 and max(np.diff(tops)) <= 0.2 + 1e-6
    code, data = call(server, f"/api/jobs/{job['id']}/download/flat")
    assert code == 200 and data == out.read_bytes()
    # once a setting it was sliced with changes, the copy no longer matches
    code, _ = call(server, f"/api/jobs/{job['id']}/options", "POST", {"infill_percent": 40})
    assert code == 200
    assert call(server, f"/api/jobs/{job['id']}")[1]["flat_current"] is False


def test_desktop_api_exposes_only_methods():
    # pywebview walks every public attribute of the js_api object into the page; a public window
    # reference made it crawl the native window, which froze the app on Windows
    from anyplanar.app.launcher import DesktopApi

    api = DesktopApi()
    api._window = object()
    public = [n for n in dir(api) if not n.startswith("_")]
    assert public and all(callable(getattr(api, n)) for n in public)


def test_second_launch_hands_over_to_the_open_window(server, tmp_path):
    from anyplanar.app import launcher

    assert not launcher._hand_over(None)  # nothing open yet
    focused = []
    server.on_focus = focused.append
    f = launcher._instance_file()
    f.write_text(json.dumps({"pid": 0, "port": server.port, "token": server.token}), encoding="utf-8")
    assert launcher._hand_over(None) and focused == [None]
    model = next(p for p in (paths.data_dir() / "models").rglob("*") if p.suffix.lower() in (".stl", ".3mf"))
    assert launcher._hand_over(str(model))
    assert (paths.jobs_dir() / focused[1] / "job.json").exists()
    # an instance without a window, a wrong token or a closed port: start normally instead
    server.on_focus = None
    assert not launcher._hand_over(None)
    server.on_focus = focused.append
    f.write_text(json.dumps({"pid": 0, "port": server.port, "token": "wrong"}), encoding="utf-8")
    assert not launcher._hand_over(None)
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    f.write_text(json.dumps({"pid": 0, "port": free, "token": server.token}), encoding="utf-8")
    assert not launcher._hand_over(None, timeout=2)
    # the file belongs to whoever wrote it: another instance's entry is left alone on exit
    launcher._release_instance()
    assert f.exists()
    launcher._claim_instance(server)
    launcher._release_instance()
    assert not f.exists()
