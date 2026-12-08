"""Working with the slicer the user already has: Bambu Studio (or OrcaSlicer).

Bambu Studio has no plugin API, so anyplanar connects to it in the three ways it does offer:

1. **Background slicing (main path).** Bambu Studio's executable doubles as a command-line
   slicer (``--slice``, ``--load-settings``, ``--export-3mf``; BambuStudio.cpp). anyplanar
   slices the squashed model with the stock P1S 0.4 profiles (PLA Basic, or the TPU chosen in
   the app), finishes the G-code, and hands back a ready-to-print ``.gcode.3mf``.
2. **Open in Bambu Studio.** The finished ``.gcode.3mf`` opens in Bambu Studio's preview,
   where the user presses Print / Send exactly as usual (cloud, LAN or SD card).
3. **Post-processing hook (editable project, beta).** Bambu Studio runs the commands listed in
   the process setting ``post_process`` after every slice and shows the processed G-code in its
   preview (BackgroundSlicingProcess::finalize_gcode). anyplanar writes a Bambu project 3MF
   whose settings already contain that hook, so the user can change infill, supports, colours
   etc. in Bambu Studio and the smoothing is applied whenever they press Slice.

None of this has been run against a real Bambu Studio install yet (see docs/09-app.md).
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import paths

FLATPAK_IDS = {"bambu": "com.bambulab.BambuStudio", "orca": "io.github.softfever.OrcaSlicer"}
LABELS = {"bambu": "Bambu Studio", "orca": "OrcaSlicer", "prusa": "PrusaSlicer (testing only)"}


@dataclass
class SlicerApp:
    kind: str  # bambu | orca | prusa
    cmd: list[str]  # command prefix (executable, or flatpak run …)
    path: str  # what to show the user
    bundle: str | None = None  # macOS .app bundle, for `open -a`

    @property
    def label(self) -> str:
        return LABELS.get(self.kind, self.kind)

    def as_dict(self) -> dict:
        return {"kind": self.kind, "label": self.label, "path": self.path}


def _kind_from_path(p: str) -> str:
    low = Path(p).name.lower()
    if "orca" in low:
        return "orca"
    if "prusa" in low:
        return "prusa"
    return "bambu"


def _app_from_path(p: str) -> SlicerApp | None:
    path = Path(p)
    if path.suffix == ".app" and path.is_dir():  # macOS bundle chosen in a file dialog
        exe = next((x for x in (path / "Contents" / "MacOS").glob("*") if x.is_file()), None)
        if exe is None:
            return None
        return SlicerApp(_kind_from_path(str(path)), [str(exe)], str(path), bundle=str(path))
    if path.is_file():
        bundle = next((str(q) for q in path.parents if q.suffix == ".app"), None)
        return SlicerApp(_kind_from_path(str(path)), [str(path)], str(path), bundle=bundle)
    return None


def find_slicers(configured: str | None = None, include_prusa: bool = False) -> list[SlicerApp]:
    """Installed slicers, best first. ``configured`` is a path the user picked in Settings."""
    found: list[SlicerApp] = []
    seen: set[str] = set()

    def add(app: SlicerApp | None):
        if app and app.path not in seen:
            seen.add(app.path)
            found.append(app)

    if configured:
        add(_app_from_path(configured))
    home = Path.home()
    if sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")]
        roots.append(str(Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local")) / "Programs"))
        for r in filter(None, roots):
            add(_app_from_path(str(Path(r) / "Bambu Studio" / "bambu-studio.exe")))
            add(_app_from_path(str(Path(r) / "BambuStudio" / "bambu-studio.exe")))
            add(_app_from_path(str(Path(r) / "OrcaSlicer" / "orca-slicer.exe")))
    elif sys.platform == "darwin":
        for base in (Path("/Applications"), home / "Applications"):
            add(_app_from_path(str(base / "BambuStudio.app")))
            add(_app_from_path(str(base / "Bambu Studio.app")))
            add(_app_from_path(str(base / "OrcaSlicer.app")))
    else:
        for exe in ("bambu-studio", "BambuStudio", "bambustudio", "orca-slicer", "OrcaSlicer"):
            w = shutil.which(exe)
            if w:
                add(SlicerApp(_kind_from_path(w), [w], w))
        for folder in (home / "Applications", home / "Downloads", home / "Desktop", home, Path("/opt")):
            if folder.is_dir():
                for img in sorted(folder.glob("*.AppImage")):
                    low = img.name.lower()
                    if "bambu" in low or "orca" in low:
                        add(SlicerApp(_kind_from_path(img.name), [str(img)], str(img)))
        if shutil.which("flatpak"):
            for kind, app_id in FLATPAK_IDS.items():
                try:
                    ok = subprocess.run(["flatpak", "info", app_id], capture_output=True, timeout=10).returncode == 0
                except (OSError, subprocess.SubprocessError):
                    ok = False
                if ok:
                    add(SlicerApp(kind, ["flatpak", "run", "--filesystem=home", app_id], f"flatpak {app_id}"))
    if include_prusa:
        w = shutil.which("prusa-slicer")
        if w:
            add(SlicerApp("prusa", [w], w))
    order = {"bambu": 0, "orca": 1, "prusa": 2}
    return sorted(found, key=lambda a: (a.path != configured, order.get(a.kind, 9)))


# ----------------------------------------------------------------------------------------------
# profiles
# ----------------------------------------------------------------------------------------------
def _vendor(kind: str) -> dict:
    return json.loads((paths.data_dir() / "vendor" / "bambustudio" / "flattened" / f"{kind}.json").read_text(encoding="utf-8"))


def _filament_profile(options) -> dict:
    """The Bambu Studio filament profile of the filament chosen in the app."""
    from ..engine import filament

    spec = filament(getattr(options, "filament", None))
    return json.loads((paths.data_dir() / "vendor" / "bambustudio" / "flattened" / spec["vendor_file"]).read_text(encoding="utf-8"))


def vendor_top_shell_layers() -> int:
    return int(_vendor("process").get("top_shell_layers", "5"))


def process_overrides(options, prepared: dict | None = None) -> dict[str, str]:
    """Settings for the squashed-model slice, as Bambu Studio string values. ``prepared`` is the
    job's ``meta["prepared"]``: the solid top layers for the thinnest curved layers
    (engine.top_shell_layers) and the fill direction that lays the top lines down the slope."""
    from ..engine import defaults, filament

    prepared = prepared or {}
    o = {k: str(v) for k, v in defaults()["slicer_overrides_for_warped_slice"].items() if not k.startswith("_")}
    # what the filament asks for (TPU: gyroid infill)
    o.update({k: str(v) for k, v in filament(getattr(options, "filament", None)).get("slicer_overrides", {}).items()
              if not k.startswith("_")})
    # exactly the solid top layers anyplanar counted for the bent layers (engine.top_shell_layers:
    # the top skin the user chose); the vendor's minimum top thickness counts slicer millimetres,
    # which mean nothing once the layers are bent, so it is off
    o["top_shell_layers"] = str(int(prepared.get("top_shell_layers") or o.get("top_shell_layers", "4")))
    o["top_shell_thickness"] = "0"
    if prepared.get("infill_direction") is not None:
        o["infill_direction"] = f"{float(prepared['infill_direction']):g}"
    o["sparse_infill_density"] = f"{int(options.infill_percent)}%"
    o["enable_support"] = "1" if options.supports else "0"
    if getattr(options, "ironing", "off") != "off":
        # every top surface; bending puts the pass on the curved top (smooth: anyplanar then
        # replaces it with its own lines over the same area)
        o["ironing_type"] = "top"
    return o


def flat_overrides(options, prepared: dict | None = None) -> dict[str, str]:
    """Settings for the flat copy to compare: the same model sliced the normal way, in flat
    layers. The vendor profile as Bambu Studio has it, changed only where the user chose something
    in anyplanar: the filament's needs (TPU: gyroid infill), infill, supports, a top skin as
    thick as theirs (``prepared["top_shell_layers"]``) and the slicer's own ironing if they
    picked any ironing. None of the squashed slice's settings: nothing gets bent here."""
    from ..engine import filament

    prepared = prepared or {}
    o = {k: str(v) for k, v in filament(getattr(options, "filament", None)).get("slicer_overrides", {}).items()
         if not k.startswith("_")}
    want = int(prepared.get("top_shell_layers") or 0)
    if want:  # the top skin the user chose, in flat layers (the vendor's minimum thickness off)
        o["top_shell_layers"] = str(want)
        o["top_shell_thickness"] = "0"
    o["sparse_infill_density"] = f"{int(options.infill_percent)}%"
    o["enable_support"] = "1" if options.supports else "0"
    o["ironing_type"] = "top" if getattr(options, "ironing", "off") != "off" else "no ironing"
    return o


def write_profiles(folder: Path, options, prepared: dict | None = None,
                   flat: bool = False) -> tuple[Path, Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    machine, process, fil = _vendor("machine"), _vendor("process"), _filament_profile(options)
    process.update(flat_overrides(options, prepared) if flat else process_overrides(options, prepared))
    out = []
    for name, data in (("machine", machine), ("process", process), ("filament", fil)):
        p = folder / f"{name}.json"
        p.write_text(json.dumps(data, indent=1), encoding="utf-8")
        out.append(p)
    return out[0], out[1], out[2]


# ----------------------------------------------------------------------------------------------
# background slicing
# ----------------------------------------------------------------------------------------------
class SliceError(Exception):
    pass


# Bambu Studio's command-line exit codes (src/libslic3r/Utils.hpp), the ones a user can act on
CLI_ERRORS = {
    -1: "it couldn't set itself up",
    -2: "it didn't accept the options anyplanar gave it. Your Bambu Studio version may be newer or "
        "older than the one anyplanar was written for",
    -3: "it couldn't find the model or settings files",
    -5: "it couldn't read the P1S settings anyplanar gave it",
    -6: "it couldn't read the model",
    -13: "it couldn't save the sliced file",
    -14: "it ran out of memory. Try a model with fewer triangles",
    -15: "it doesn't support the P1S settings",
    -16: "it doesn't support the P1S settings",
    -17: "the print settings don't fit the P1S",
    -50: "the model isn't on the plate",
    -51: "some slicing settings are invalid",
    -52: "the model sticks out over the edge of the plate",
    -59: "the model has too many triangles. Simplify it and try again",
    -61: "the filament doesn't suit the chosen plate",
    -100: "slicing failed",
    -101: "parts of the print would collide",
    -102: "some of the print is in an area the printer can't reach",
    -104: "some of the print is outside the plate",
}

# lines in Bambu Studio's output that say what went wrong (its help text is left out)
_ERROR_LINE = re.compile(r"invalid option|invalid value|need values|can not find|cannot find|failed|"
                         r"unsupported|unknown config|duplicate|error", re.I)


def describe_failure(label: str, code: int | None, log_text: str, detail: str = "") -> str:
    """A short message for a failed slice: Bambu Studio's own reason, without its help text."""
    if code is not None and code >= 2 ** 31:  # Windows reports negative exit codes as unsigned
        code -= 2 ** 32
    reason = CLI_ERRORS.get(code) if code is not None else None
    lines = [ln.strip() for ln in log_text.splitlines()]
    hits = [ln for ln in lines if _ERROR_LINE.search(ln) and ln != "setup params error"
            and not ln.startswith("--")][:3]
    msg = f"{label} couldn't slice the model"
    msg += f": {reason}." if reason else "."
    extra = detail or "; ".join(hits)
    if not extra and not reason:
        extra = "\n".join(lines[-6:]).strip()
    if extra:
        msg += f" {label} said: {extra}"[:700]
    if code is not None:
        msg += f" (code {code})"
    return msg


def _popen_kwargs() -> dict:
    if sys.platform == "win32":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def slice_command(app: SlicerApp, model: Path, outdir: Path, profiles: tuple[Path, Path, Path],
                  plate_type: str, iron: bool = False, prepared: dict | None = None,
                  filament: dict | None = None, supports: bool = False,
                  infill_percent: int | None = None) -> tuple[list[str], Path]:
    """The slicer's command line. ``filament`` is the app's filament spec (data/filaments): Bambu
    Studio reads it, the supports and the infill from the profile files; the PrusaSlicer stand-in
    gets them as flags."""
    machine, process, fil = profiles
    if app.kind == "prusa":
        out = outdir / "sliced.gcode"
        ini = paths.data_dir() / "process" / "prusaslicer_p1s_like.ini"
        # ironing like Bambu Studio's defaults (10 % flow, 0.15 mm apart, 30 mm/s)
        extra = ["--ironing", "--ironing-type", "top", "--ironing-flowrate", "10%",
                 "--ironing-spacing", "0.15", "--ironing-speed", "30"] if iron else []
        prepared = prepared or {}
        if prepared.get("top_shell_layers"):
            extra += ["--top-solid-layers", str(int(prepared["top_shell_layers"])), "--top-solid-min-thickness", "0"]
        if prepared.get("infill_direction") is not None:
            extra += ["--fill-angle", f"{float(prepared['infill_direction']):g}"]
        if filament and filament.get("kind") != "PLA":
            extra += ["--filament-max-volumetric-speed", f"{filament['max_volumetric_speed_mm3_s']:g}",
                      "--temperature", str(filament["nozzle_temp_c"]),
                      "--first-layer-temperature", str(filament["nozzle_temp_initial_layer_c"]),
                      "--retract-length", f"{filament['retraction_mm']:g}"]
            if filament.get("slicer_overrides", {}).get("sparse_infill_pattern") == "gyroid":
                extra += ["--fill-pattern", "gyroid"]
        if infill_percent is not None:
            extra += ["--fill-density", f"{int(infill_percent)}%"]
        if supports:
            # PrusaSlicer's defaults match Bambu Studio's where it matters here: 0.2 mm gap
            extra += ["--support-material", "--support-material-contact-distance", "0.2"]
        return app.cmd + ["--export-gcode", "--load", str(ini)] + extra + ["--output", str(out), str(model)], out
    out = outdir / "sliced.gcode.3mf"
    # --min-save leaves the (squashed) model out of the 3MF, like Bambu Studio's own "Export plate
    # sliced file". Bambu Studio opens a 3MF without a model straight on Preview with its G-code,
    # ready for "Print plate"; with the model in it, it opened as an unsliced project and re-sliced
    # the flat shape as soon as Preview was clicked.
    cmd = app.cmd + ["--slice", "1", "--arrange", "0", "--orient", "0",
                     "--load-settings", f"{machine};{process}", "--load-filaments", str(fil),
                     "--curr-bed-type", plate_type, "--min-save", "--outputdir", str(outdir),
                     "--export-3mf", out.name, str(model)]
    return cmd, out


TOP_FEATURES = {"Top surface", "Top solid infill"}


def top_line_direction(sliced: Path) -> tuple[float, float] | None:
    """Direction (deg, mod 180) of the topmost layer's top-surface lines in a sliced file, and how
    consistently they run that way (1 = all parallel)."""
    from ..io import bambu, gcode as G

    sliced = Path(sliced)
    if sliced.name.lower().endswith(".3mf"):
        plates = bambu.list_plates(sliced)
        if not plates:
            return None
        text = bambu.read_plate_gcode(sliced, plates[0])
    else:
        text = sliced.read_text(encoding="utf-8", errors="replace")
    return line_direction([ln.move for ln in G.parse(text) if ln.move is not None])


def line_direction(moves) -> tuple[float, float] | None:
    top = [m for m in moves if m.feature in TOP_FEATURES and m.e > 0 and m.xy_length > 1.0]
    if not top:
        return None
    layer = max(m.layer for m in top)
    top = [m for m in top if m.layer == layer]
    w = [m.xy_length for m in top]
    a = [2 * math.atan2(m.y1 - m.y0, m.x1 - m.x0) for m in top]
    c, s = sum(wi * math.cos(ai) for wi, ai in zip(w, a)), sum(wi * math.sin(ai) for wi, ai in zip(w, a))
    return math.degrees(0.5 * math.atan2(s, c)) % 180.0, math.hypot(c, s) / sum(w)


def angle_between(a: float, b: float) -> float:
    """Angle between two line directions in degrees (0-90)."""
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d)


def slice_model(app: SlicerApp, model: Path, workdir: Path, options, progress=None,
                timeout: float = 1800, prepared: dict | None = None, flat: bool = False) -> Path:
    """Slice ``model`` in the background and return the sliced file (.gcode.3mf or .gcode).
    ``prepared``: the job's ``meta["prepared"]`` (top layers, fill direction). ``flat``: a
    normal slice of the unsquashed model, for the flat copy to compare (flat_overrides).

    When the top lines should run down the slope (``prepared["top_line_deg"]``), the sliced top
    is measured, and sliced once more with the fill direction corrected if it came out more than
    10 deg off: slicers turn solid fill 90 deg every layer, and their angle conventions differ."""
    prepared = dict(prepared or {})
    out = _slice_once(app, model, workdir, options, progress, timeout, prepared, flat)
    want = prepared.get("top_line_deg")
    if flat or want is None or prepared.get("infill_direction") is None:
        return out
    got = top_line_direction(out)
    log = workdir / "top_lines.txt"
    if got is None or got[1] < 0.9 or angle_between(got[0], want) <= 10.0:
        log.write_text(f"wanted {want:.1f} deg, sliced {got and round(got[0], 1)} deg (coherence {got and round(got[1], 2)})\n", encoding="utf-8")
        return out
    first = float(prepared["infill_direction"])
    prepared["infill_direction"] = round((first + want - got[0]) % 180.0, 1)
    log.write_text(f"wanted {want:.1f} deg, sliced {got[0]:.1f} deg with fill direction {first:g}; "
                   f"slicing again with {prepared['infill_direction']:g}\n", encoding="utf-8")
    return _slice_once(app, model, workdir, options, progress, timeout, prepared)


def _slice_once(app, model, workdir, options, progress, timeout, prepared, flat=False) -> Path:
    outdir = workdir / "slice"
    if outdir.exists():
        shutil.rmtree(outdir)
    outdir.mkdir(parents=True)
    profiles = write_profiles(workdir / "profiles", options, prepared, flat=flat)
    from ..engine import filament

    cmd, out = slice_command(app, model, outdir, profiles, options.plate_type,
                             iron=getattr(options, "ironing", "off") != "off", prepared=prepared,
                             filament=filament(getattr(options, "filament", None)),
                             supports=bool(getattr(options, "supports", False)),
                             infill_percent=getattr(options, "infill_percent", None))
    (workdir / "slice_command.txt").write_text(" ".join(shlex.quote(c) for c in cmd), encoding="utf-8")
    log = open(workdir / "slice_log.txt", "w", encoding="utf-8", errors="replace")
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(outdir), **_popen_kwargs())
    except OSError as e:
        log.close()
        raise SliceError(f"Couldn't start {app.label}: {e}") from e
    try:
        while proc.poll() is None:
            el = time.time() - t0
            if el > timeout:
                proc.kill()
                raise SliceError(f"{app.label} took longer than {int(timeout // 60)} minutes and was stopped.")
            if progress:
                progress("slice", min(0.95, 1 - 0.5 ** (el / 20)), f"Slicing with {app.label} ({int(el)} s)")
            time.sleep(0.5)
    finally:
        log.close()
    result = outdir / "result.json"  # Bambu/Orca CLI write their exit reason here
    detail = ""
    if result.exists():
        try:
            r = json.loads(result.read_text(encoding="utf-8"))
            detail = r.get("error_string") or r.get("message") or ""
        except (ValueError, OSError):
            pass
    if proc.returncode != 0 or not out.exists():
        log_text = (workdir / "slice_log.txt").read_text(encoding="utf-8", errors="replace")
        raise SliceError(describe_failure(app.label, proc.returncode, log_text, detail))
    return out


# ----------------------------------------------------------------------------------------------
# opening files
# ----------------------------------------------------------------------------------------------
def open_in(app: SlicerApp | None, file: Path) -> None:
    file = Path(file)
    if app is not None and app.kind != "prusa":
        if sys.platform == "darwin" and app.bundle:
            subprocess.Popen(["open", "-a", app.bundle, str(file)])
        else:
            subprocess.Popen(app.cmd + [str(file)], **_popen_kwargs())
        return
    open_default(file)


def open_default(file: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(file))  # noqa: S606 - user's own file
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(file)])
    else:
        subprocess.Popen(["xdg-open", str(file)])


def reveal(file: Path) -> None:
    file = Path(file)
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(file)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(file)])
    else:
        subprocess.Popen(["xdg-open", str(file.parent)])


# ----------------------------------------------------------------------------------------------
# editable Bambu Studio project with the post-processing hook (beta)
# ----------------------------------------------------------------------------------------------
def hook_command(job_dir: Path) -> str:
    """The command Bambu Studio runs after slicing (it appends the G-code path)."""
    exe = sys.executable
    if paths.is_frozen():
        return f'"{exe}" --postprocess --job "{job_dir}"'
    return f'"{exe}" -m anyplanar.postprocess --job "{job_dir}"'


def project_settings(options, hook: str, prepared: dict | None = None) -> dict:
    machine, process, fil = _vendor("machine"), _vendor("process"), _filament_profile(options)
    process.update(process_overrides(options, prepared))
    cfg: dict = {}
    for d in (machine, process, fil):
        cfg.update({k: v for k, v in d.items() if k not in ("type", "name", "from", "inherits", "instantiation")})
    cfg.update({
        "printer_settings_id": machine["name"], "print_settings_id": process["name"],
        "filament_settings_id": [fil["name"]], "curr_bed_type": options.plate_type,
        "post_process": [hook], "from": "project", "name": "project_settings",
        "version": "02.00.00.00",
    })
    return cfg


def _model_settings(name: str) -> str:
    from xml.sax.saxutils import quoteattr

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<config>
  <object id="1">
    <metadata key="name" value={quoteattr(name)}/>
    <metadata key="extruder" value="1"/>
    <part id="1" subtype="normal_part">
      <metadata key="name" value={quoteattr(name)}/>
    </part>
  </object>
  <plate>
    <metadata key="plater_id" value="1"/>
    <metadata key="plater_name" value=""/>
    <metadata key="locked" value="false"/>
    <model_instance>
      <metadata key="object_id" value="1"/>
      <metadata key="instance_id" value="0"/>
      <metadata key="identify_id" value="1"/>
    </model_instance>
  </plate>
</config>
"""


def make_project(job, out: Path) -> Path:
    """A Bambu Studio project: the squashed model on plate 1 + P1S settings + the anyplanar hook."""
    from ..io.threemf import load_3mf, save_3mf

    warped = load_3mf(job.dir / "warped.3mf", merge=True)
    name = f"{job.name} (smoothed by anyplanar)"
    warped.name = name
    cfg = project_settings(job.options, hook_command(job.dir), job.meta.get("prepared"))
    save_3mf(out, warped,
             metadata={"Application": "BambuStudio-02.00.00.00", "BambuStudio:3mfVersion": "1",
                       "Title": name, "Description": "Made by anyplanar. The top looks squashed on purpose: "
                       "it is bent back into curves when you press Slice."},
             extra_files={"Metadata/project_settings.config": json.dumps(cfg, indent=1),
                          "Metadata/model_settings.config": _model_settings(name)})
    return out
