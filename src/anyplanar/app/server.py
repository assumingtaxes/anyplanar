"""Local web server behind the anyplanar window.

Only listens on 127.0.0.1, on a random port. Every API call must carry the session token (in
the ``X-Anyplanar-Token`` header, or ``?t=`` for plain links such as downloads), and the Host
header must be the loopback address: other web pages open in the user's browser can't drive it.

Long steps (analyse, make, finish an imported file) run as background *tasks*; the page polls
``GET /api/tasks/<id>`` for progress.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import shutil
import threading
import time
import traceback
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .. import __version__, engine, paths
from ..integrations import bambu_studio as bs
from ..io import bambu
from ..io import gcode as G

MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GB
SAMPLES = {  # file stem -> (label, one-line description)
    "wave": ("Wave", "Gentle ripples, prints 100% smooth"),
    "dome": ("Dome", "A rounded cap"),
    "rim": ("Lens rim", "Steep curved band, the hard case"),
    "ramp": ("Ramp", "A long slope that normally shows stair-steps"),
    "slope_steps": ("Slope steps", "Six ramps from 2° to 30°: how steep curved layers can go"),
    "corrugated": ("Corrugated", "Ten small waves, 5 mm apart: a fine texture"),
}
MODEL_EXT = (".3mf", ".stl", ".obj")
SLICED_EXT = (".gcode", ".gcode.3mf")


# ----------------------------------------------------------------------------------------------
# settings
# ----------------------------------------------------------------------------------------------
def load_settings() -> dict:
    try:
        return json.loads(paths.settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(s: dict) -> None:
    f = paths.settings_file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    tmp.replace(f)


def remember_options(opts: "engine.Options") -> None:
    """The settings last used become the starting point for the next model (a test series of
    small prints keeps its tweaks). The rotation and the size belong to one model and aren't
    carried over."""
    s = load_settings()
    s["last_options"] = {k: v for k, v in engine.asdict(opts).items() if k not in engine.MODEL_OPTION_KEYS}
    # and, per filament, the settings that go with it (ironing, infill): see with_filament
    s.setdefault("by_filament", {})[opts.filament] = {k: getattr(opts, k) for k in engine.FILAMENT_OPTION_KEYS}
    save_settings(s)


def with_filament(current: dict, change: dict) -> dict:
    """The options after ``change``. Switching filament brings back the ironing and infill last
    used with that filament, or its starting values (TPU irons slower and presses less than
    PLA), so a PLA test series and a TPU one each keep their own tweaks."""
    new = change.get("filament")
    if not new or new == current.get("filament", engine.Options.filament):
        return {**current, **change}
    # (its starting values for any setting not saved with it: added since, like iron_cool_min)
    kept = {**engine.filament_option_defaults(new), **(load_settings().get("by_filament", {}).get(new) or {})}
    return {**current, **{k: v for k, v in kept.items() if k in engine.FILAMENT_OPTION_KEYS}, **change}


def starting_options(job: "engine.Job") -> dict:
    return dict(job.meta.get("options") or load_settings().get("last_options") or {})


def output_dir() -> Path:
    custom = load_settings().get("output_dir")
    if custom:
        try:
            p = Path(custom).expanduser()
            p.mkdir(parents=True, exist_ok=True)
            return p
        except OSError:
            pass
    return paths.output_dir()


def slicers() -> list[bs.SlicerApp]:
    allow_test = os.environ.get("ANYPLANAR_ALLOW_PRUSA") == "1"  # development only
    return bs.find_slicers(load_settings().get("slicer_path") or None, include_prusa=allow_test)


def slicer() -> bs.SlicerApp | None:
    found = slicers()
    return found[0] if found else None


# ----------------------------------------------------------------------------------------------
# background tasks
# ----------------------------------------------------------------------------------------------
# overall progress bar: each engine step fills its own slice of the bar
STEP_SPAN = {"analyze": (0.0, 1.0), "plan": (0.0, 0.1), "slice": (0.1, 0.45),
             "finish": (0.45, 1.0), "check": (0.45, 1.0), "package": (0.45, 1.0)}
# the flat copy is almost all slicing
FLAT_SPAN = {"plan": (0.0, 0.05), "slice": (0.05, 0.95), "package": (0.95, 1.0)}


class Task:
    def __init__(self, kind: str, job_id: str | None):
        self.id = secrets.token_hex(6)
        self.kind = kind
        self.job_id = job_id
        self.state = "running"
        self.step, self.frac, self.message = "", 0.0, "Starting"
        self.overall = 0.0
        self.result: dict | None = None
        self.error: str | None = None
        self.code: str | None = None  # machine-readable error kind for the page
        self.started = time.time()

    def progress(self, step: str, frac: float, msg: str) -> None:
        lo, hi = (FLAT_SPAN if self.kind == "flat" else STEP_SPAN).get(step, (0.0, 1.0))
        if self.kind == "import" and step in ("finish", "check", "package"):
            lo = 0.0
        self.step, self.frac, self.message = step, float(frac), msg
        self.overall = max(self.overall, lo + (hi - lo) * float(frac))

    def as_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "job": self.job_id, "state": self.state, "step": self.step,
                "frac": round(self.frac, 3), "overall": round(self.overall, 3), "message": self.message,
                "result": self.result, "error": self.error, "code": self.code,
                "elapsed": round(time.time() - self.started, 1)}


class App:
    """State shared by all request threads."""

    def __init__(self):
        self.token = secrets.token_urlsafe(24)
        self.tasks: dict[str, Task] = {}
        self.lock = threading.Lock()
        self.last_seen = time.time()
        self.port = 0
        # set by the launcher: bring this instance's window forward, optionally opening a job
        self.on_focus = None

    def run(self, kind: str, job_id: str | None, fn) -> Task:
        t = Task(kind, job_id)
        with self.lock:
            self.tasks[t.id] = t

        def work():
            try:
                t.result = fn(t)
                t.state = "done"
                t.overall = 1.0
            except engine.EngineError as e:
                t.error, t.code, t.state = str(e), e.code, "error"
            except bs.SliceError as e:
                t.error, t.code, t.state = str(e), "slice_failed", "error"
            except NoSlicer:
                t.error, t.code, t.state = ("Bambu Studio wasn't found on this computer. Choose it in Settings, "
                                            "or slice the model yourself."), "no_slicer", "error"
            except Exception as e:  # noqa: BLE001 - reported to the page
                traceback.print_exc()
                t.error, t.state = f"Something went wrong: {e}", "error"

        threading.Thread(target=work, daemon=True, name=f"task-{kind}").start()
        return t

    def busy(self) -> bool:
        return any(t.state == "running" for t in self.tasks.values())


class NoSlicer(Exception):
    pass


# ----------------------------------------------------------------------------------------------
# job helpers
# ----------------------------------------------------------------------------------------------
def job_view(job: engine.Job) -> dict:
    m = dict(job.meta)
    if "options" in m:  # every setting, also for jobs saved by an older anyplanar
        m["options"] = engine.asdict(job.options)
    res = m.get("result") or {}
    if res.get("output"):
        m["result_file"] = Path(res["output"]).name
        m["result_exists"] = Path(res["output"]).exists()
    flat = m.get("flat") or {}
    if flat.get("output"):
        m["flat_file"] = Path(flat["output"]).name
        # made with the settings the job has now (an older one shows a print it no longer matches)
        m["flat_current"] = flat.get("key") == engine.flat_key(job)
    return m


def recent_jobs(limit: int = 8) -> list[dict]:
    out = []
    for f in sorted(paths.jobs_dir().glob("*/job.json"), reverse=True):
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if m.get("status") in ("new",):
            continue
        out.append({"id": m["id"], "name": m["name"], "status": m.get("status"),
                    "created": m.get("created"), "smooth_percent": (m.get("analysis") or {}).get("smooth_percent")})
        if len(out) >= limit:
            break
    return out


FILE_KINDS = ("result", "flat")  # the smooth print, the flat copy to compare


def result_path(job: engine.Job, kind: str = "result") -> Path:
    """A job's finished file: the smooth print or the flat copy. The one in the output folder, or
    the job's own copy if that one was moved or deleted."""
    rec = job.meta.get(kind) or {}
    p = Path(rec.get("output", ""))
    if rec.get("output") and p.exists():
        return p
    keep = job.dir if kind == "result" else job.dir / "flat"
    for name in (f"{kind}.gcode.3mf", f"{kind}.gcode"):
        if (keep / name).exists():
            return keep / name
    raise engine.EngineError("There's no finished file for this model yet." if kind == "result"
                             else "There's no flat copy of this model yet.")


def download_name(job: engine.Job, f: Path, kind: str = "result") -> str:
    """The file's own name, or for the job's copy the name it had in the output folder."""
    if f.parent not in (job.dir, job.dir / "flat"):
        return f.name
    return f"{job.name}_{'flat' if kind == 'flat' else 'smooth'}{''.join(f.suffixes)}"


def read_sliced_text(path: Path) -> str:
    if path.name.lower().endswith(".3mf"):
        plates = bambu.list_plates(path)
        if not plates:
            raise engine.EngineError("This 3MF has no sliced plate in it. In Bambu Studio use "
                                     "File → Export → Export plate sliced file.")
        return bambu.read_plate_gcode(path, plates[0])
    return path.read_text(encoding="utf-8", errors="replace")


def safe_name(name: str) -> str:
    base = Path(name.replace("\\", "/")).name
    return re.sub(r"[^\w\-. ()]+", "_", base)[:120] or "model"


# ----------------------------------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "anyplanar"
    app: App  # set on the subclass made by make_server

    def log_message(self, fmt, *args):  # keep the console quiet
        if os.environ.get("ANYPLANAR_DEBUG"):
            super().log_message(fmt, *args)

    # --- plumbing ------------------------------------------------------------------------------
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, default=str).encode(), "application/json")

    def fail(self, msg: str, code: int = 400, kind: str | None = None) -> None:
        self.json({"error": msg, "code": kind}, code)

    def body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_UPLOAD:
            raise engine.EngineError("That file is too big (over 1 GB).")
        return self.rfile.read(n) if n else b""

    def body_json(self) -> dict:
        raw = self.body()
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            return {}

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in (f"127.0.0.1:{self.app.port}", f"localhost:{self.app.port}")

    def _token_ok(self, query: dict) -> bool:
        tok = self.headers.get("X-Anyplanar-Token") or (query.get("t") or [""])[0]
        return secrets.compare_digest(tok, self.app.token)

    # --- routing -------------------------------------------------------------------------------
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        path = url.path
        if not self._host_ok():
            return self.fail("forbidden", 403)
        try:
            if not path.startswith("/api/"):
                return self.static(path)
            if not self._token_ok(query):
                return self.fail("forbidden", 403)
            self.app.last_seen = time.time()
            for pattern, meth, fn in ROUTES:
                m = re.fullmatch(pattern, path)
                if m and meth == method:
                    return fn(self, *m.groups(), query=query)
            return self.fail("not found", 404)
        except engine.EngineError as e:
            return self.fail(str(e), 400)
        except BrokenPipeError:
            return None
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self.fail(f"Something went wrong: {e}", 500)

    # --- static files --------------------------------------------------------------------------
    def static(self, path: str) -> None:
        web = paths.web_dir().resolve()
        rel = "index.html" if path in ("/", "/index.html") else urllib.parse.unquote(path.lstrip("/"))
        f = (web / rel).resolve()
        if not f.is_relative_to(web) or not f.is_file():
            return self.fail("not found", 404)
        data = f.read_bytes()
        if f.name == "index.html":
            data = data.replace(b"__TOKEN__", self.app.token.encode())
            data = data.replace(b"__VERSION__", __version__.encode())
        ctype = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
                 ".html": "text/html; charset=utf-8", ".svg": "image/svg+xml"}.get(
            f.suffix, mimetypes.guess_type(f.name)[0] or "application/octet-stream")
        self._send(200, data, ctype, {"Content-Security-Policy":
                                      "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                                      "script-src 'self'; connect-src 'self'; frame-ancestors 'none'"})

    def send_file(self, f: Path, download_name: str) -> None:
        data = f.read_bytes()
        q = urllib.parse.quote(download_name)
        self._send(200, data, "application/octet-stream",
                   {"Content-Disposition": f"attachment; filename=\"{safe_name(download_name)}\"; filename*=UTF-8''{q}"})


# ----------------------------------------------------------------------------------------------
# API
# ----------------------------------------------------------------------------------------------
def api_status(h: Handler, query):
    found = slicers()
    h.json({"version": __version__, "slicers": [a.as_dict() for a in found],
            "slicer": found[0].as_dict() if found else None, "output_dir": str(output_dir()),
            "samples": [{"id": k, "label": v[0], "description": v[1]} for k, v in SAMPLES.items()
                        if (paths.data_dir() / "models" / f"{k}.3mf").exists()],
            "recent": recent_jobs(), "busy": h.app.busy(), "plate_types": engine.PLATE_TYPES,
            "defaults": engine.asdict(engine.Options()), "desktop": bool(os.environ.get("ANYPLANAR_DESKTOP")),
            "filaments": [{"id": k, "label": f["label"], "kind": f["kind"], "help": f.get("help", ""),
                           "max_volumetric_speed": f["max_volumetric_speed_mm3_s"], "ams": f.get("ams", True),
                           "defaults": engine.filament_option_defaults(k)}
                          for k, f in engine.filaments().items()]})


def api_heartbeat(h: Handler, query):
    h.json({"ok": True, "busy": h.app.busy()})


def api_settings_get(h: Handler, query):
    s = load_settings()
    h.json({"slicer_path": s.get("slicer_path", ""), "output_dir": s.get("output_dir", ""),
            "effective_output_dir": str(output_dir()), "slicers": [a.as_dict() for a in slicers()]})


def api_settings_post(h: Handler, query):
    d = h.body_json()
    s = load_settings()
    for k in ("slicer_path", "output_dir"):
        if k in d:
            v = str(d[k] or "").strip().strip('"')
            if k == "slicer_path" and v and bs._app_from_path(v) is None:
                return h.fail("That slicer couldn't be found. Pick the Bambu Studio program itself.")
            if k == "output_dir" and v:
                try:
                    Path(v).expanduser().mkdir(parents=True, exist_ok=True)
                except OSError:
                    return h.fail("That folder can't be used. Pick another one.")
            s[k] = v
    save_settings(s)
    api_settings_get(h, query)


def _new_job(data: bytes, filename: str) -> engine.Job:
    if not filename.lower().endswith(MODEL_EXT):
        raise engine.EngineError("anyplanar opens 3MF, STL and OBJ models. "
                                 "(Sliced files go in after “Make it smooth” or in manual mode.)")
    if not data:
        raise engine.EngineError("That file is empty.")
    return engine.Job.create(data, safe_name(filename))


def api_jobs_create(h: Handler, query):
    name = urllib.parse.unquote(h.headers.get("X-Filename") or "")
    job = _new_job(h.body(), name)
    h.json(job_view(job))


def api_sample(h: Handler, name: str, query):
    f = paths.data_dir() / "models" / f"{name}.3mf"
    if name not in SAMPLES or not f.exists():
        return h.fail("unknown sample", 404)
    job = engine.Job.create(f, f"{SAMPLES[name][0]}.3mf")
    h.json(job_view(job))


def api_job(h: Handler, jid: str, query):
    h.json(job_view(engine.Job.open(jid)))


def api_preview(h: Handler, jid: str, query):
    h.json(engine.preview(engine.Job.open(jid)))


def api_toolpaths(h: Handler, jid: str, query):
    h.json(engine.toolpaths(engine.Job.open(jid)))


def api_analyze(h: Handler, jid: str, query):
    job = engine.Job.open(jid)
    opts = engine.Options.from_dict({**starting_options(job), **h.body_json()})
    remember_options(opts)

    def fn(t: Task):
        summary = engine.analyze(job, opts, t.progress)
        return {"analysis": summary, "job": job_view(job)}

    h.json(h.app.run("analyze", jid, fn).as_dict())


def api_options(h: Handler, jid: str, query):
    """Options that don't change the analysis (polish, ironing, plate, infill, supports) are just
    saved; Make it smooth prepares and slices again with them. (The top skin is part of the layer
    plan: the app analyses again when it changes, and prepare plans again if it was saved here.)"""
    job = engine.Job.open(jid)
    opts = engine.Options.from_dict(with_filament(starting_options(job), h.body_json()))
    job.meta["options"] = engine.asdict(opts)
    job.save()
    remember_options(opts)
    h.json(job_view(job))


def api_make(h: Handler, jid: str, query):
    job = engine.Job.open(jid)

    def fn(t: Task):
        app = slicer()
        if app is None:
            raise NoSlicer()
        warped = engine.prepare(job, t.progress)
        sliced = bs.slice_model(app, warped, job.dir, job.options, t.progress, prepared=job.meta["prepared"])
        out = engine.finish(job, sliced, output_dir(), t.progress)
        return {"output": str(out), "job": job_view(job)}

    h.json(h.app.run("make", jid, fn).as_dict())


def api_flat(h: Handler, jid: str, query):
    """The flat copy to compare: the same model sliced the normal way, in flat layers."""
    job = engine.Job.open(jid)

    def fn(t: Task):
        app = slicer()
        if app is None:
            raise NoSlicer()
        t.progress("plan", 0.5, "Placing the model as for the smooth print")
        model, prepared = engine.flat_model(job)
        sliced = bs.slice_model(app, model, job.dir / "flat", job.options, t.progress, prepared=prepared, flat=True)
        t.progress("package", 0.5, "Saving the print file")
        out = engine.finish_flat(job, sliced, output_dir())
        return {"output": str(out), "job": job_view(job)}

    h.json(h.app.run("flat", jid, fn).as_dict())


def api_prepare(h: Handler, jid: str, query):
    job = engine.Job.open(jid)

    def fn(t: Task):
        engine.prepare(job, t.progress)
        return {"job": job_view(job)}

    h.json(h.app.run("prepare", jid, fn).as_dict())


def _import(h: Handler, job: engine.Job | None, data: bytes, filename: str):
    low = filename.lower()
    if not low.endswith(SLICED_EXT):
        if low.endswith(".3mf"):
            raise engine.EngineError("This looks like a model, not a sliced file. In Bambu Studio, slice it and use "
                                     "File → Export → Export plate sliced file (.gcode.3mf).")
        raise engine.EngineError("Drop a sliced file here (.gcode.3mf or .gcode).")
    suffix = ".gcode.3mf" if low.endswith(".gcode.3mf") else ".gcode"
    tmpdir = paths.app_home() / "imports"
    tmpdir.mkdir(exist_ok=True)
    f = tmpdir / f"{secrets.token_hex(4)}{suffix}"
    f.write_bytes(data)
    if job is None:
        job = engine.find_job_for_gcode(G.parse(read_sliced_text(f)))
        if job is None:
            f.unlink(missing_ok=True)
            raise engine.EngineError("This sliced file doesn't match any model prepared in anyplanar. Open the model, "
                                     "use “Slice it myself”, and slice the squashed model it gives you.")
    dest = job.dir / f"imported{suffix}"
    shutil.move(str(f), dest)

    def fn(t: Task):
        out = engine.finish(job, dest, output_dir(), t.progress)
        return {"output": str(out), "job": job_view(job)}

    h.json(h.app.run("import", job.id, fn).as_dict())


def api_import_job(h: Handler, jid: str, query):
    job = engine.Job.open(jid)
    if "prepared" not in job.meta:
        raise engine.EngineError("Download the squashed model first, slice it, then drop the sliced file here.")
    _import(h, job, h.body(), urllib.parse.unquote(h.headers.get("X-Filename") or ""))


def api_import_any(h: Handler, query):
    _import(h, None, h.body(), urllib.parse.unquote(h.headers.get("X-Filename") or ""))


def api_task(h: Handler, tid: str, query):
    t = h.app.tasks.get(tid)
    if t is None:
        return h.fail("unknown task", 404)
    h.json(t.as_dict())


def api_download(h: Handler, jid: str, kind: str, query):
    job = engine.Job.open(jid)
    if kind == "warped":
        f = job.dir / "warped.3mf"
        if not f.exists():
            raise engine.EngineError("The squashed model hasn't been made yet.")
        return h.send_file(f, f"{job.name}_for_slicing.3mf")
    if kind in FILE_KINDS:
        f = result_path(job, kind)
        return h.send_file(f, download_name(job, f, kind))
    return h.fail("not found", 404)


def api_open(h: Handler, jid: str, query):
    job = engine.Job.open(jid)
    what = h.body_json().get("what", "result")
    app = slicer()
    if what in FILE_KINDS:
        f = result_path(job, what)
        bs.open_in(app, f)
        return h.json({"opened": str(f), "with": app.label if app else "default app"})
    if what == "project":
        if app is None or app.kind == "prusa":
            raise engine.EngineError("Editing in Bambu Studio needs Bambu Studio installed (see Settings).")
        if "prepared" not in job.meta:
            engine.prepare(job)
        out = engine.unique_path(output_dir(), job.file_stem("editable"), ".3mf")
        bs.make_project(job, out)
        bs.open_in(app, out)
        return h.json({"opened": str(out), "with": app.label})
    return h.fail("not found", 404)


def api_open_output(h: Handler, query):
    bs.open_default(output_dir())
    h.json({"opened": str(output_dir())})


def api_focus(h: Handler, query):
    """Another launch of anyplanar hands over to this one: bring the window forward and open the
    model it was given, if any. The caller waits for the answer, so a window that can't come forward
    (a frozen one) makes it start a fresh instance instead."""
    model = h.body_json().get("model")
    job_id, error = None, None
    if model:
        try:
            job_id = engine.Job.create(Path(model)).id
        except (engine.EngineError, OSError) as e:
            error = str(e)
    if h.app.on_focus is None:
        return h.fail("no window to bring forward", 409)
    h.app.on_focus(job_id)
    h.json({"focused": True, "job": job_id, "error": error})


def api_reveal(h: Handler, jid: str, query):
    what = h.body_json().get("what", "result")
    if what not in FILE_KINDS:
        return h.fail("not found", 404)
    f = result_path(engine.Job.open(jid), what)
    bs.reveal(f)
    h.json({"revealed": str(f)})


ROUTES = [
    (r"/api/status", "GET", api_status),
    (r"/api/heartbeat", "POST", api_heartbeat),
    (r"/api/settings", "GET", api_settings_get),
    (r"/api/settings", "POST", api_settings_post),
    (r"/api/jobs", "POST", api_jobs_create),
    (r"/api/samples/(\w+)", "POST", api_sample),
    (r"/api/import", "POST", api_import_any),
    (r"/api/open-output", "POST", api_open_output),
    (r"/api/focus", "POST", api_focus),
    (r"/api/tasks/(\w+)", "GET", api_task),
    (r"/api/jobs/([\w\-]+)", "GET", api_job),
    (r"/api/jobs/([\w\-]+)/preview", "GET", api_preview),
    (r"/api/jobs/([\w\-]+)/toolpaths", "GET", api_toolpaths),
    (r"/api/jobs/([\w\-]+)/analyze", "POST", api_analyze),
    (r"/api/jobs/([\w\-]+)/options", "POST", api_options),
    (r"/api/jobs/([\w\-]+)/make", "POST", api_make),
    (r"/api/jobs/([\w\-]+)/flat", "POST", api_flat),
    (r"/api/jobs/([\w\-]+)/prepare", "POST", api_prepare),
    (r"/api/jobs/([\w\-]+)/import", "POST", api_import_job),
    (r"/api/jobs/([\w\-]+)/download/(\w+)", "GET", api_download),
    (r"/api/jobs/([\w\-]+)/open", "POST", api_open),
    (r"/api/jobs/([\w\-]+)/reveal", "POST", api_reveal),
]


def make_server(port: int = 0) -> tuple[ThreadingHTTPServer, App]:
    app = App()
    handler = type("BoundHandler", (Handler,), {"app": app})
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.daemon_threads = True
    app.port = srv.server_address[1]
    return srv, app
