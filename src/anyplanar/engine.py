"""The anyplanar job engine — one place that the app, the command line and the Bambu Studio
post-processing hook all use.

A *job* is a folder (``paths.jobs_dir()/<id>``) holding the imported model, the analysis, the
layer field, the squashed ("warped") model handed to the slicer, and job.json. Steps:

    create  -> copy + read the model (3MF / STL / OBJ)
    analyze -> choose rotation, put it on the plate, compute what the P1S head can follow,
               build the layer field, colour the preview
    prepare -> refine + warp the mesh, write warped.3mf (what the slicer sees)
    [slice] -> Bambu Studio / OrcaSlicer in the background (integrations.bambu_studio),
               or the user slices warped.3mf themselves, or Bambu Studio's post-processing
               hook hands us the G-code
    finish  -> align with the slicer's placement, bend layers back, polish edges (ZAA on what
               the curved layers could not reach), lift ironing on slopes (toolpath.ironing),
               cap Z-speed / flow, safety check, write <name>_smooth.gcode.3mf
"""

from __future__ import annotations

import base64
import json
import math
import re
import secrets
import shutil
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Callable

import numpy as np

from . import paths
from .geometry.clearance import ToolheadModel, printable_envelope
from .geometry.heightfield import Grid, HeightField, rasterize_upper_envelope
from .io import bambu
from .io import gcode as G
from .io.meshio import load_mesh, unit_warning
from .io.threemf import Mesh, save_3mf
from .layers.field import ColumnRampField, build_field
from .planning.feed import limit_program
from .safety import check_program
from .toolpath import ironing, zaa
from .toolpath.warp import refine_mesh, unwarp_gcode, warp_mesh

PLATE_SIZE = (256.0, 256.0)
MAX_HEIGHT = 250.0  # the P1S's build height
PLATE_TYPES = ["Textured PEI Plate", "Cool Plate", "Engineering Plate", "High Temp Plate"]
SAFETY_MARGIN_MM = {"careful": 1.0, "standard": 0.5}
ANALYSIS_RES = 0.25
ROTATION_RES = 0.5

# slicer feature names (Bambu/Orca, Prusa) used to find the part's outline and for edge polish
OUTLINE_FEATURES = {"Outer wall", "External perimeter", "Overhang wall", "Overhang perimeter"}
NON_PART_FEATURES = {"", "Custom", "Skirt", "Brim", "Skirt/Brim", "Prime tower", "Wipe tower", "Support",
                     "Support interface", "Support transition", "Support material",
                     "Support material interface", "Purge"}
POLISH_FEATURES = {"Top surface", "Top solid infill", "Ironing", "Outer wall", "External perimeter"}

Progress = Callable[[str, float, str], None]


def _noop(step: str, frac: float, msg: str) -> None:
    pass


class EngineError(Exception):
    """An error with a message meant for the user (``code``: its kind, for the page)."""

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.code = code


# ----------------------------------------------------------------------------------------------
# options & bundled data
# ----------------------------------------------------------------------------------------------
@dataclass
class Options:
    safety: str = "careful"  # careful | standard (head clearance margin)
    auto_rotate: bool = True
    rotation_deg: float | None = None  # manual override (degrees about Z)
    polish_edges: bool = True  # Z anti-aliasing on what curved layers cannot reach
    plate_type: str = "Textured PEI Plate"
    infill_percent: int = 15
    supports: bool = False
    top_skin_mm: float = 1.0  # thinnest the solid top may get where curved layers are thin
    # experimental: lay the top surface's lines down the slope where it has one direction
    align_top_lines: bool = False
    # ironing the curved top: off | grip (the slicer's pass, bent) | smooth (anyplanar's own
    # lines along the slope; the iron_* settings below tune it)
    ironing: str = "off"
    iron_spacing_mm: float = 0.12
    iron_flow_percent: float = 10.0
    iron_speed_mm_s: float = 20.0
    iron_press_mm: float = 0.05
    # minutes to wait beside the part before each run of Smooth ironing, so the top printed just
    # before it firms up (TPU ironed warm comes out rough; the TPU filaments start at 8)
    iron_cool_min: float = 0.0
    # data/filaments/<id>.json: its Bambu Studio profile, melt-rate limit and starting values
    filament: str = "bambu_pla_basic"
    # this model's size along its own X, Y and Z, in % of the file's: belongs to the model (not
    # carried over to the next one, like the rotation) and changes the analysis
    scale_x_percent: float = 100.0
    scale_y_percent: float = 100.0
    scale_z_percent: float = 100.0

    @property
    def scale(self) -> tuple[float, float, float]:
        return (self.scale_x_percent, self.scale_y_percent, self.scale_z_percent)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Options":
        d = dict(d or {})
        if "ironing" not in d and d.get("iron_top"):  # saved by 0.1.5
            d["ironing"] = "grip"
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        o = cls(**known)
        if o.ironing not in IRONING_MODES:
            o.ironing = "off"
        if o.filament not in filaments():
            o.filament = cls.filament
        # a filament's own settings that weren't saved (by an older anyplanar): its starting values
        missing = [k for k in FILAMENT_OPTION_KEYS if k not in d]
        if missing:
            start = filament_option_defaults(o.filament)
            for k in missing:
                setattr(o, k, start[k])
        for k, (lo, hi) in OPTION_RANGES.items():
            try:
                setattr(o, k, float(min(hi, max(lo, float(getattr(o, k))))))
            except (TypeError, ValueError):
                setattr(o, k, cls.__dataclass_fields__[k].default)
        if o.safety not in SAFETY_MARGIN_MM:
            o.safety = "careful"
        if o.plate_type not in PLATE_TYPES:
            o.plate_type = PLATE_TYPES[0]
        o.infill_percent = int(min(100, max(0, int(o.infill_percent))))
        if o.rotation_deg is not None:
            o.rotation_deg = float(o.rotation_deg) % 360.0
        return o


IRONING_MODES = ("off", "grip", "smooth")
# the curved layers count as reaching the top where they end at most this far under it: from here
# on edge polishing lifts the top's lines (zaa.min_z_offset_mm). The smooth % and the 3D view's
# orange both use it (up to 0.1.13 the view used 0.08 mm, so a top 0.05 to 0.08 mm out of reach
# counted against the smooth % but showed green)
REACH_TOL_MM = 0.05
# allowed ranges of the number settings (the app's sliders use the same)
OPTION_RANGES = {"top_skin_mm": (0.4, 3.0), "iron_spacing_mm": (0.05, 0.3), "iron_flow_percent": (0.0, 30.0),
                 "iron_speed_mm_s": (5.0, 60.0), "iron_press_mm": (0.0, 0.15), "iron_cool_min": (0.0, 20.0),
                 "scale_x_percent": (1.0, 10000.0), "scale_y_percent": (1.0, 10000.0),
                 "scale_z_percent": (1.0, 10000.0)}
SCALE_KEYS = ("scale_x_percent", "scale_y_percent", "scale_z_percent")
# settings that belong to one model: a new model starts without them
MODEL_OPTION_KEYS = ("rotation_deg",) + SCALE_KEYS


def defaults() -> dict:
    return json.loads((paths.data_dir() / "process" / "nonplanar_defaults.json").read_text(encoding="utf-8"))


FILAMENT_ORDER = ("bambu_pla_basic", "generic_tpu", "bambu_tpu_95a_hf", "bambu_tpu_90a")
# settings that belong to a filament as much as to the part: switching filament brings back the
# ones last used with it (or its starting values), so PLA and TPU test series don't mix
FILAMENT_OPTION_KEYS = ("ironing", "iron_spacing_mm", "iron_flow_percent", "iron_speed_mm_s", "iron_press_mm",
                        "iron_cool_min", "infill_percent")


def filaments() -> dict[str, dict]:
    """The filaments the app offers, PLA first: id -> spec (data/filaments/<id>.json)."""
    folder = paths.data_dir() / "filaments"
    found = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("*.json")}
    order = {k: i for i, k in enumerate(FILAMENT_ORDER)}
    return dict(sorted(found.items(), key=lambda kv: (order.get(kv[0], len(order)), kv[0])))


def filament(fid: str | None = None) -> dict:
    specs = filaments()
    return specs.get(fid or "bambu_pla_basic") or specs["bambu_pla_basic"]


def filament_option_defaults(fid: str) -> dict:
    """The starting values of FILAMENT_OPTION_KEYS for a filament."""
    base = asdict(Options())
    out = {k: base[k] for k in FILAMENT_OPTION_KEYS}
    out.update({k: v for k, v in filament(fid).get("ironing_defaults", {}).items() if k in FILAMENT_OPTION_KEYS})
    return out


def head_model(safety: str = "careful") -> ToolheadModel:
    head = ToolheadModel.load(paths.data_dir() / "toolheads" / "bambu_p1s_stock.json")
    return replace(head, margin=SAFETY_MARGIN_MM.get(safety, 1.0))


# ----------------------------------------------------------------------------------------------
# geometry helpers
# ----------------------------------------------------------------------------------------------
def scale_mesh(mesh: Mesh, percent) -> Mesh:
    """The model resized along its own X, Y and Z (``percent`` of the file's size, per axis)."""
    f = np.asarray(percent, float) / 100.0
    if np.allclose(f, 1.0):
        return mesh
    return Mesh(mesh.vertices * f, mesh.faces, name=mesh.name)


def same_scale(a, b) -> bool:
    return bool(np.allclose(np.asarray(a, float), np.asarray(b, float), rtol=0.0, atol=1e-6))


def scale_tag(percent) -> str:
    """For file names, so the prints of a test series at different sizes stay apart: '' at the
    file's size, else the axes that differ, e.g. '_z150', '_x80z150', or '_xyz80' for all three."""
    v = [round(float(p), 1) for p in percent]
    if all(abs(p - 100.0) < 1e-9 for p in v):
        return ""
    if v[0] == v[1] == v[2]:
        return f"_xyz{v[0]:g}"
    return "_" + "".join(f"{a}{p:g}" for a, p in zip("xyz", v) if abs(p - 100.0) > 1e-9)


def rotate_z(mesh: Mesh, deg: float) -> Mesh:
    if not deg:
        return mesh
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    v = mesh.vertices.copy()
    ctr = 0.5 * (v[:, :2].min(0) + v[:, :2].max(0))
    x, y = v[:, 0] - ctr[0], v[:, 1] - ctr[1]
    v[:, 0], v[:, 1] = ctr[0] + c * x - s * y, ctr[1] + s * x + c * y
    return Mesh(v, mesh.faces, name=mesh.name)


def place_on_plate(mesh: Mesh) -> Mesh:
    """Centre on the P1S plate and set it down on the bed (what Bambu Studio does on import)."""
    v = mesh.vertices.copy()
    lo, hi = v.min(0), v.max(0)
    v[:, 0] += PLATE_SIZE[0] / 2 - 0.5 * (lo[0] + hi[0])
    v[:, 1] += PLATE_SIZE[1] / 2 - 0.5 * (lo[1] + hi[1])
    v[:, 2] -= lo[2]
    return Mesh(v, mesh.faces, name=mesh.name)


def clamped_volume(mesh: Mesh, head: ToolheadModel, res: float, allowance: float) -> float:
    hf = rasterize_upper_envelope(mesh, res, upward_only=True)
    T = printable_envelope(hf.z, res, head, allowance)
    return float(np.nansum(hf.z - T) * res * res)


def choose_rotation(mesh: Mesh, head: ToolheadModel, allowance: float, step: int = 15,
                    progress: Progress = _noop) -> tuple[float, dict]:
    """Rotate about Z so that rises run where the P1S head has the most room (front-to-back).
    Keeps the user's orientation unless another angle is clearly better."""
    scores = {}
    angles = list(range(0, 180, step))
    for i, a in enumerate(angles):
        scores[a] = clamped_volume(place_on_plate(rotate_z(mesh, a)), head, ROTATION_RES, allowance)
        progress("analyze", 0.1 + 0.4 * (i + 1) / len(angles), "Trying rotations for the smoothest result")
    best = min(scores, key=scores.get)
    if scores[0] - scores[best] < max(5.0, 0.05 * scores[0]):
        best = 0
    return float(best), {str(k): round(v, 1) for k, v in scores.items()}


def shift_field(field: ColumnRampField, dx: float, dy: float) -> ColumnRampField:
    g = field.target.grid
    tg = HeightField(Grid(g.x0 + dx, g.y0 + dy, g.res, g.nx, g.ny), field.target.z)
    return ColumnRampField(tg, field.z_base, field.z_top_slicer, field.nominal_h, field.report, stages=field.stages,
                           skin=field.skin, jmin=field.jmin, jmax=field.jmax)


def _b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode("ascii")


def _fmt_time(seconds: float) -> str:
    seconds = int(round(seconds))
    h, m = divmod(seconds // 60, 60)
    return f"{h} h {m} min" if h else f"{m} min"


# ----------------------------------------------------------------------------------------------
# job
# ----------------------------------------------------------------------------------------------
class Job:
    def __init__(self, folder: Path):
        self.dir = Path(folder)
        self.meta: dict = json.loads((self.dir / "job.json").read_text(encoding="utf-8")) if (self.dir / "job.json").exists() else {}

    # --- lifecycle ----------------------------------------------------------------------------
    @classmethod
    def create(cls, source: bytes | str | Path, filename: str | None = None, root: Path | None = None) -> "Job":
        if not isinstance(source, (bytes, bytearray)):
            filename = filename or Path(source).name
            source = Path(source).read_bytes()
        if not filename:
            raise EngineError("A file name is needed to know the file type.")
        ext = Path(filename).suffix.lower()
        try:
            mesh = load_mesh(bytes(source), filename)
        except Exception as e:  # noqa: BLE001 - shown to the user
            raise EngineError(f"Couldn't read {filename}: {e}") from e
        if len(mesh.faces) == 0:
            raise EngineError(f"{filename} has no triangles.")
        job_id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        folder = (root or paths.jobs_dir()) / job_id
        folder.mkdir(parents=True)
        (folder / f"source{ext}").write_bytes(source)
        np.savez_compressed(folder / "mesh.npz", vertices=mesh.vertices, faces=mesh.faces)
        name = re.sub(r"[^\w\- ]+", "_", Path(filename).stem).strip() or "part"
        job = cls(folder)
        size = (mesh.bounds[1] - mesh.bounds[0]).tolist()
        job.meta = {"id": job_id, "name": name, "filename": filename, "created": time.time(),
                    "triangles": int(len(mesh.faces)), "size_mm": [round(s, 2) for s in size],
                    "unit_warning": unit_warning(mesh), "status": "new"}
        job.save()
        return job

    @classmethod
    def open(cls, job_id: str, root: Path | None = None) -> "Job":
        if not re.fullmatch(r"[\w\-]+", job_id):
            raise EngineError("bad job id")
        folder = (root or paths.jobs_dir()) / job_id
        if not (folder / "job.json").exists():
            raise EngineError("That job no longer exists.")
        return cls(folder)

    def save(self) -> None:
        tmp = self.dir / "job.json.tmp"
        tmp.write_text(json.dumps(self.meta, indent=2, default=float), encoding="utf-8")
        tmp.replace(self.dir / "job.json")

    @property
    def id(self) -> str:
        return self.meta["id"]

    @property
    def name(self) -> str:
        return self.meta["name"]

    @property
    def options(self) -> Options:
        return Options.from_dict(self.meta.get("options"))

    def base_mesh(self) -> Mesh:
        """The model as in its file."""
        d = np.load(self.dir / "mesh.npz")
        return Mesh(d["vertices"], d["faces"], name=self.name)

    @property
    def scale(self) -> tuple[float, float, float]:
        """The size it was last analysed at, in % of the file's along X, Y and Z."""
        return tuple(float(v) for v in (self.meta.get("scale_percent") or (100.0, 100.0, 100.0)))

    def file_stem(self, kind: str) -> str:
        """Name of a file made for this model, e.g. 'Corrugated_z150_smooth'."""
        return f"{self.name}{scale_tag(self.scale)}_{kind}"

    def placed_mesh(self) -> Mesh:
        """As analysed: at its size, turned, on the middle of the plate."""
        return place_on_plate(rotate_z(scale_mesh(self.base_mesh(), self.scale), self.meta.get("rotation_deg", 0.0)))

    def surface(self) -> HeightField:
        d = np.load(self.dir / "analysis.npz")
        x0, y0, res, nx, ny = d["grid"]
        return HeightField(Grid(float(x0), float(y0), float(res), int(nx), int(ny)), d["S"])

    def field(self) -> ColumnRampField:
        f = ColumnRampField.load(self.dir / "field.npz")
        f.report = self.meta.get("field", {})
        return f


# ----------------------------------------------------------------------------------------------
# analyze
# ----------------------------------------------------------------------------------------------
def analyze(job: Job, options: Options | None = None, progress: Progress = _noop) -> dict:
    options = options or job.options
    d = defaults()
    head = head_model(options.safety)
    allowance = d["layer_allowance_mm"]
    base = scale_mesh(job.base_mesh(), options.scale)
    size = base.bounds[1] - base.bounds[0]
    if size[2] > MAX_HEIGHT:
        raise EngineError(f"At this size the part is {size[2]:.0f} mm tall, more than the P1S can print "
                          f"({MAX_HEIGHT:.0f} mm). Make it smaller under Size.", code="too_big")
    progress("analyze", 0.05, "Checking what the print head can reach")
    rotation_scores = None
    if options.rotation_deg is not None:
        angle = options.rotation_deg
    elif options.auto_rotate:
        angle, rotation_scores = choose_rotation(base, head, allowance, progress=progress)
    else:
        angle = 0.0
    mesh = place_on_plate(rotate_z(base, angle))
    size = mesh.bounds[1] - mesh.bounds[0]
    if size[0] > PLATE_SIZE[0] or size[1] > PLATE_SIZE[1]:
        raise EngineError(f"At this size the part ({size[0]:.0f} × {size[1]:.0f} mm on the plate) doesn't fit on "
                          f"the P1S plate (256 × 256 mm). Make it smaller under Size.", code="too_big")
    progress("analyze", 0.6, "Mapping the top surface")
    hf = rasterize_upper_envelope(mesh, ANALYSIS_RES, upward_only=True)
    progress("analyze", 0.7, "Planning curved layers")
    # curved layers over the whole part, then (where the print head can't reach the middle while
    # the rest is printed) more curved layers over the middle alone, printed after the rest
    field = build_field(hf, head, allowance, d["nominal_layer_height_mm"], d["min_layer_thickness_mm"],
                        d["max_layer_thickness_mm"], first_layer_h=d["first_layer_height_mm"],
                        smooth_sigma_mm=d["envelope_smoothing_sigma_mm"], max_passes=int(d.get("max_curved_passes", 2)),
                        skin_mm=options.top_skin_mm)
    T = field.top.z  # the top the curved layers reach in the end
    valid = ~np.isnan(hf.z)
    clamp = np.where(valid, hf.z - T, np.nan)
    slope = hf.slope_deg()
    curved = valid & (np.nan_to_num(slope) > 0.75)
    reach = valid & (np.nan_to_num(clamp) <= REACH_TOL_MM)
    cell = ANALYSIS_RES ** 2
    curved_area = float(curved.sum() * cell)
    smooth_curved = float((curved & reach).sum() * cell)
    smooth_share = smooth_curved / curved_area if curved_area > 0 else 1.0
    g = hf.grid
    np.savez_compressed(job.dir / "analysis.npz", S=hf.z, T=T, grid=np.array([g.x0, g.y0, g.res, g.nx, g.ny], float))
    field.save(job.dir / "field.npz")

    if curved_area < 1.0:
        verdict, headline = "flat", "The top of this part is flat"
        detail = ("Flat tops already print perfectly smooth, so there's nothing for anyplanar to improve. "
                  "Print it normally in Bambu Studio.")
    elif smooth_share >= 0.95:
        verdict, headline = "great", "The whole curved top can print smooth"
        detail = "The nozzle can follow every curved area of the top surface, so the stair-steps disappear."
    elif smooth_share >= 0.6:
        verdict, headline = "good", "Most of the curved top can print smooth"
        detail = ("Curved layers can't reach the orange areas without the P1S print head (its fan ducts sit "
                  "low) touching the part. "
                  + ("They get edge polishing instead, which makes the steps much finer." if options.polish_edges
                     else "They keep normal layers (turn on edge polishing to soften them)."))
    else:
        verdict, headline = "limited", "Only part of the curved top can print smooth"
        detail = ("Much of this top is too steep or too tall for curved layers: the P1S print head would "
                  "touch the part. Edge polishing still softens the steps there. Try tilting the part in your "
                  "CAD so the curved surface faces up more.")
    notes = []
    if field.passes > 1 and curved_area >= 1.0:
        notes.append("The middle of the top is printed last, in its own set of curved layers: while the "
                     "rest is printed the print head's fan ducts would touch it, so it waits until the "
                     "rest is done.")
    if not field.report.get("feasible", True):
        notes.append("This part is thin compared with how much its top curves, so a few layers will be "
                     "slightly thicker or thinner than ideal.")
    warning = unit_warning(base)  # at the size asked for (a model in centimetres, scaled up, is fine)
    if warning:
        notes.insert(0, warning)

    summary = {
        "verdict": verdict, "headline": headline, "detail": detail, "notes": notes,
        "smooth_percent": int(round(100 * smooth_share)),
        "curved_area_cm2": round(curved_area / 100, 1),
        "top_relief_mm": round(float(np.nanmax(hf.z) - np.nanmin(hf.z)), 1) if valid.any() else 0.0,
        "max_slope_deg": round(float(np.nanmax(slope)), 0) if valid.any() else 0.0,
        "rotation_deg": angle, "rotation_scores": rotation_scores,
        "layers_bent": int(field.report.get("layers_total", field.report.get("band_layers", 0))),
        "curved_passes": field.passes,
        "size_mm": [round(float(s), 1) for s in size],
        # along its own X, Y and Z (before turning), at the size asked for
        "model_size_mm": [round(float(s), 2) for s in base.bounds[1] - base.bounds[0]],
    }
    job.meta.update({"options": asdict(options), "rotation_deg": angle, "analysis": summary,
                     "scale_percent": list(options.scale), "unit_warning": warning,
                     "field": field.report, "status": "analyzed"})
    for k in ("prepared", "result", "error"):
        job.meta.pop(k, None)
    job.save()
    progress("analyze", 1.0, "Done")
    return summary


def preview(job: Job) -> dict:
    """Mesh + per-face category for the 3D view: 0 printed normally (walls, underside),
    1 smooth (curved layers or flat), 2 edge-polished / out of reach."""
    mesh = job.placed_mesh()
    S = job.surface()
    d = np.load(job.dir / "analysis.npz")
    clamp = HeightField(S.grid, d["S"] - d["T"])
    tri = mesh.triangles()
    c = tri.mean(axis=1)
    n = mesh.face_normals()
    s_at = S.sample(c[:, 0], c[:, 1], order=1, fill=np.nan)
    cl_at = clamp.sample(c[:, 0], c[:, 1], order=1, fill=0.0)
    top = (n[:, 2] > 0.05) & np.isfinite(s_at) & (np.abs(np.nan_to_num(s_at, nan=-1e9) - c[:, 2]) < 0.4)
    cls = np.zeros(len(tri), np.uint8)
    cls[top] = 1
    cls[top & (np.nan_to_num(cl_at) > REACH_TOL_MM)] = 2  # the same areas the smooth % leaves out
    return {"positions": _b64(mesh.vertices.astype(np.float32)), "indices": _b64(mesh.faces.astype(np.uint32)),
            "classes": _b64(cls), "bounds": mesh.bounds.round(3).tolist(), "plate": list(PLATE_SIZE)}


# ----------------------------------------------------------------------------------------------
# prepare (warp)
# ----------------------------------------------------------------------------------------------
MAX_TOP_SHELL_LAYERS = 40
MIN_FALL_LINE_COHERENCE = 0.5  # below this the slopes point too many ways (a dome) to follow one


def fall_line(field) -> tuple[float | None, float]:
    """The curved top's main fall-line direction (deg, mod 180) and how much of the slope runs
    that way (1: one direction, like a ramp; ~0: every way, like a dome). Weighted by slope; tops
    flatter than 3 deg don't count."""
    T = field.top
    gy, gx = np.gradient(T.z, T.grid.res)
    slope = np.hypot(gx, gy)
    w = np.where(np.isfinite(slope) & (slope > math.tan(math.radians(3.0))), slope, 0.0)
    if w.sum() <= 0:
        return None, 0.0
    th = 2.0 * np.arctan2(np.where(w > 0, gy, 0.0), np.where(w > 0, gx, 1.0))
    c, s = float((w * np.cos(th)).sum()), float((w * np.sin(th)).sum())
    return math.degrees(0.5 * math.atan2(s, c)) % 180.0, math.hypot(c, s) / float(w.sum())


THIN_SKIN_SHARE, THIN_SKIN_MIN_MM = 0.4, 0.4  # the solid top where the even skin can't be held


def top_shell_layers(field, skin_mm: float, layer_h: float) -> int:
    """Solid top layers for the squashed slice. The slicer makes the same number everywhere, and
    bent layers keep their count but not their thickness, so the count comes from the layer map:
    in every column, how many slicer layers under its top reach how deep in real space.

    Where the top holds the even skin (``skin_mm`` in layers of exactly ``layer_h``) that is
    ``skin_mm / layer_h``, and the solid top is just ``skin_mm`` thick: before the even skin the
    count had to cover the thinnest layers anywhere (the Dome: 13, 1 to 3.5 mm of solid; the ramp
    turned on the plate: 29, up to 6 mm), which made curved tops far stiffer than the rest of the
    part (TPU prints).
    Where it can't be held (a later pass's thin rim, a part too thin for the skin) the count
    reaches at least ``THIN_SKIN_SHARE`` of the skin, and ``THIN_SKIN_MIN_MM``: five 0.04 mm
    layers there let the infill show through (first ramp print). At most MAX_TOP_SHELL_LAYERS."""
    even = max(1, int(math.ceil(skin_mm / layer_h - 1e-6)))
    ok = np.isfinite(field.target.z)
    if not ok.any() or field.z_top_slicer <= field.z_base:
        return even
    X, Y = field.target.grid.centers()
    x, y = X[ok], Y[ok]
    R, S = field._chain(x, y)
    top, ztop = R[-1], S[-1]
    thin = min(skin_mm, max(THIN_SKIN_MIN_MM, THIN_SKIN_SHARE * skin_mm))
    want = np.where(top - field.to_real(x, y, ztop - even * layer_h) >= skin_mm - 1e-6, 0.0, thin)
    left = want > 0
    n = even
    while left.any() and n < MAX_TOP_SHELL_LAYERS:
        idx = np.flatnonzero(left)
        reached = top[idx] - field.to_real(x[idx], y[idx], ztop[idx] - n * layer_h) >= want[idx] - 1e-6
        left[idx[reached]] = False
        if left.any():
            n += 1
    return int(min(MAX_TOP_SHELL_LAYERS, n))


def prepare(job: Job, progress: Progress = _noop) -> Path:
    if job.meta.get("status") not in ("analyzed", "prepared", "done", "failed") or not (job.dir / "field.npz").exists():
        raise EngineError("Analyse the model first.")
    planned = job.meta.get("field", {}).get("skin_target_mm")
    if (planned is None or abs(float(planned) - job.options.top_skin_mm) > 1e-9
            or not same_scale(job.options.scale, job.scale)):
        # the even top skin is part of the layer plan (and jobs from before it have none), and a
        # new size is a new model: plan the layers again for the skin and size asked for
        analyze(job, job.options, progress)
    d = defaults()
    field = job.field()
    progress("plan", 0.2, "Planning curved layers")
    mesh = job.placed_mesh()
    # short edges where a later pass ends, so the warped mesh doesn't cut its corners
    fine = (field.needs_detail, d.get("mesh_refine_detail_edge_mm", 0.25)) if field.passes > 1 else None
    refined = refine_mesh(mesh, d["mesh_refine_max_edge_mm"], z_range=(field.z_base, np.inf), fine=fine)
    progress("plan", 0.6, "Squashing the curved top flat for the slicer")
    warped = warp_mesh(refined, field)
    warped.name = f"{job.name} (anyplanar)"
    out = job.dir / "warped.3mf"
    save_3mf(out, warped)
    b = warped.bounds
    job.meta["prepared"] = {"footprint": [float(b[0, 0]), float(b[0, 1]), float(b[1, 0]), float(b[1, 1])],
                            "slicer_top_z": float(b[1, 2]), "real_top_z": float(mesh.bounds[1, 2]),
                            "warped": out.name, "time": time.time(),
                            "top_shell_layers": top_shell_layers(field, job.options.top_skin_mm,
                                                                 d["nominal_layer_height_mm"])}
    fall, coherence = fall_line(field)
    job.meta["prepared"]["fall_line"] = {"deg": None if fall is None else round(fall, 1),
                                         "coherence": round(coherence, 2)}
    if job.options.align_top_lines and fall is not None and coherence >= MIN_FALL_LINE_COHERENCE:
        # solid fill turns 90 deg every layer (FillBase::_layer_angle in Bambu Studio and
        # PrusaSlicer), so the topmost layer's parity decides the fill direction to ask for;
        # slice_model measures the result and corrects it if a slicer does otherwise
        h, h0 = d["nominal_layer_height_mm"], d["first_layer_height_mm"]
        top_index = int(round((float(b[1, 2]) - h0) / h))
        job.meta["prepared"]["top_line_deg"] = round(fall, 1)
        job.meta["prepared"]["infill_direction"] = round((fall - 90.0 * (top_index % 2)) % 180.0, 1)
    job.meta["status"] = "prepared"
    job.save()
    progress("plan", 1.0, "Done")
    return out


# ----------------------------------------------------------------------------------------------
# finish (unwarp + polish + checks)
# ----------------------------------------------------------------------------------------------
def outline_bbox(lines: list[G.Line]) -> tuple[np.ndarray, float] | None:
    """XY bounding box of the part's outer walls in the sliced G-code and its top Z."""
    pts, zmax, fallback = [], 0.0, []
    for ln in lines:
        m = ln.move
        if m is None or m.e <= 0 or m.xy_length <= 0:
            continue
        if m.feature in OUTLINE_FEATURES:
            pts.append((m.x0, m.y0))
            pts.append((m.x1, m.y1))
            zmax = max(zmax, m.z1)
        elif m.feature not in NON_PART_FEATURES and m.layer >= 1:
            fallback.append((m.x0, m.y0))
            fallback.append((m.x1, m.y1))
            zmax = max(zmax, m.z1)
    p = np.array(pts or fallback, float)
    if len(p) == 0:
        return None
    return np.array([p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()]), zmax


def body_range(lines: list[G.Line]) -> tuple[int, int]:
    """Indices of the printed body: from the first layer change to the last extrusion of the
    part. The machine start sequence before it and the end sequence after it are not bent."""
    start = next((i for i, ln in enumerate(lines) if ln.move is not None and ln.move.layer >= 1), None)
    end = None
    for i in range(len(lines) - 1, -1, -1):
        m = lines[i].move
        if m is not None and m.e > 0 and m.xy_length > 0 and m.feature not in NON_PART_FEATURES:
            end = i
            break
    if start is None or end is None or end < start:
        raise EngineError("Couldn't find the printed layers in the sliced file.")
    return start, end


# comments that open the printer's end G-code (Bambu Studio / OrcaSlicer, PrusaSlicer, others)
END_GCODE_MARKERS = ("MACHINE_END_GCODE_START", "FEATURE: CUSTOM", "TYPE:CUSTOM", "END GCODE", "END_GCODE",
                     "END_PRINT")


def tail_end(lines: list[G.Line], last: int, top_z: float, window: float = 1.0) -> int:
    """Index of the last line of the print's tail: the wipe, retract and lift right after the last
    extrusion (`last`) and before the printer's end G-code. Those moves still hover over the part
    at the top layer's squashed height, so they are bent with the print: left alone, Bambu
    Studio's wipe and spiral lift ("G3 Z.. P1") ran half a millimetre inside the curved top.

    The tail stops at the end G-code's opening comment, at relative positioning, at any
    extrusion, and at a move more than `window` above the top layer (a park lift), and never
    splits an arc."""
    end, arc_start = last, None
    for i in range(last + 1, len(lines)):
        ln = lines[i]
        code = ln.raw.split(";", 1)[0].strip().upper()
        if ln.raw.lstrip().startswith(";") and any(k in ln.raw.upper() for k in END_GCODE_MARKERS):
            break
        if code.startswith(("G91", "G28", "G29")):
            break
        m = ln.move
        if m is None:
            continue
        if ln.arc and ln.raw:
            arc_start = i
        if (m.e > 0 and m.xy_length > 0) or max(m.z0, m.z1) > top_z + window:
            if ln.arc and arc_start is not None:
                end = arc_start - 1  # leave the whole arc to the end section
            break
        end = i
    return end


def raise_end_section(lines: list[G.Line], lift: float, z_base: float) -> list[G.Line]:
    """After the last printed layer the slicer's end sequence still uses squashed heights
    (e.g. Bambu's "G1 Z{max_layer_z + 0.5}"), which could drive the nozzle into the real,
    taller curved top. Raise every absolute Z above the bent band by the height difference."""
    if lift <= 1e-6:
        return lines
    out, absolute = [], True
    for ln in lines:
        code = ln.raw.split(";", 1)[0].strip().upper()
        head = code.split()[0] if code else ""
        if head == "G91":
            absolute = False
        elif head == "G90":
            absolute = True
        if absolute and head in ("G0", "G1", "G2", "G3") and " Z" in f" {code}":
            words = ln.raw.split(";", 1)
            parts = words[0].split()
            for k, w in enumerate(parts):
                if w[:1] in "Zz":
                    try:
                        z = float(w[1:])
                    except ValueError:
                        continue
                    if z > z_base:
                        parts[k] = f"Z{z + lift:.3f}"
            raw = " ".join(parts) + ((" ;" + words[1]) if len(words) > 1 else "")
            out.append(replace(ln, raw=raw, modified=False))
        else:
            out.append(ln)
    return out


def match_score(prep: dict, bbox: np.ndarray, top_z: float) -> float | None:
    """How well a sliced part matches a prepared job (None = no match). Lower is better."""
    fp = np.array(prep["footprint"])
    size_exp = fp[2:] - fp[:2]
    size_got = bbox[2:] - bbox[:2]
    ds = size_got - size_exp  # outer-wall centre lines sit ~half a line width inside the model
    if np.any(ds > 0.6) or np.any(ds < -2.5):
        return None
    dz = abs(top_z - prep["slicer_top_z"])
    if dz > 0.75:
        return None
    return float(np.abs(ds + 0.45).sum() + dz)


def finish_text(job: Job, text: str, progress: Progress = _noop) -> tuple[str, dict]:
    if "prepared" not in job.meta:
        raise EngineError("This job hasn't been prepared for slicing yet.")
    d = defaults()
    options = job.options
    fil = filament(options.filament)
    prep = job.meta["prepared"]
    progress("finish", 0.05, "Reading the sliced file")
    lines = G.parse(text)
    top_vs_fall = _top_lines_vs_fall_line(lines, prep)  # bending doesn't move anything in XY
    ob = outline_bbox(lines)
    if ob is None:
        raise EngineError("The sliced file contains no part (no walls found).")
    bbox, top_z = ob
    if match_score(prep, bbox, top_z) is None:
        raise EngineError(
            "The sliced part doesn't match the prepared model. Slice the squashed model exactly as "
            "anyplanar made it: don't rotate or scale it, and keep it alone on the plate.")
    fp = np.array(prep["footprint"])
    dx = float(0.5 * (bbox[0] + bbox[2]) - 0.5 * (fp[0] + fp[2]))
    dy = float(0.5 * (bbox[1] + bbox[3]) - 0.5 * (fp[1] + fp[3]))
    # Bambu Studio (--arrange 0) and PrusaSlicer keep the part exactly where anyplanar put it;
    # small apparent offsets come from the outline estimate itself (wall inset at corners).
    if abs(dx) < 0.75 and abs(dy) < 0.75:
        dx = dy = 0.0
    field = shift_field(job.field(), dx, dy)
    progress("finish", 0.2, "Bending the layers back into curves")
    a, b = body_range(lines)
    b = tail_end(lines, b, top_z)
    body = unwarp_gcode(lines[a:b + 1], field, max_seg=d["unwarp_max_segment_mm"], plate=PLATE_SIZE)
    lift = max(0.0, prep["real_top_z"] - prep["slicer_top_z"])
    lines = lines[:a] + body + raise_end_section(lines[b + 1:], lift, field.z_base)
    polished = 0
    if options.polish_edges:
        progress("finish", 0.5, "Polishing edges the curved layers can't reach")
        S = job.surface()
        S = HeightField(Grid(S.grid.x0 + dx, S.grid.y0 + dy, S.grid.res, S.grid.nx, S.grid.ny), S.z)
        before = sum(1 for ln in lines if ln.modified)
        lines = zaa.apply_zaa(lines, S, d["nominal_layer_height_mm"], features=POLISH_FEATURES,
                              max_frac=d["zaa"]["max_offset_fraction_of_layer"], min_dz=d["zaa"]["min_z_offset_mm"])
        polished = sum(1 for ln in lines if ln.modified) - before
    ironing_moves = sum(1 for ln in lines if ironing.is_ironing(ln))
    ironing_lifted, smooth = 0, None
    tip_r = head_model(options.safety).tip_flat_radius
    if ironing_moves and options.ironing == "smooth":
        progress("finish", 0.6, "Ironing the curved top along its slopes")
        cfg = ironing.SmoothSettings(spacing=options.iron_spacing_mm, flow=options.iron_flow_percent / 100.0,
                                     speed=options.iron_speed_mm_s, press=options.iron_press_mm,
                                     layer_h=d["nominal_layer_height_mm"], filament_d=fil["diameter_mm"],
                                     retract=_retraction(text, fil.get("retraction_mm")),
                                     z_speed=d["speeds_mm_s"]["z_max"], cool_s=60.0 * options.iron_cool_min)
        # the last run also irons the whole of a later pass, its stepped rim included, and blends
        # into the run before it across a band around it
        lines, smooth = ironing.smooth_ironing(lines, tip_r, surface=lambda x, y: field.top_at(x, y), cfg=cfg,
                                               blend=field.later_passes_blend(), plate=PLATE_SIZE)
        ironing_moves = smooth["moves"]
    elif ironing_moves:  # grip, or a file the user sliced with ironing on
        progress("finish", 0.6, "Ironing the curved top")
        lines, ironing_lifted = ironing.lift_ironing(lines, tip_r, press=d["ironing"]["max_press_mm"])
    progress("finish", 0.65, "Limiting Z speed and flow")
    # each move from where the nozzle really is, so the flow limit and the check measure the path
    # the printer takes
    lines = G.rechain(lines)
    lines = limit_program(lines, vz_max=d["speeds_mm_s"]["z_max"], max_vol_speed=fil["max_volumetric_speed_mm3_s"])
    progress("check", 0.7, "Safety check: making sure the print head never touches the part")
    chk = check_program(lines, head_model(options.safety), expected_max_z=prep["real_top_z"],
                        max_slope_deg=float(job.meta.get("analysis", {}).get("max_slope_deg", 35.0)))
    if not chk.ok:
        raise EngineError("Safety check failed, so no print file was made: " + " ".join(chk.problems))
    progress("package", 0.9, "Writing the print file")
    out = G.emit(lines)
    report = {"offset_mm": [round(dx, 2), round(dy, 2)], "polished_moves": polished, "check": chk.as_dict(),
              "top_lines_vs_fall_line_deg": top_vs_fall,
              "bent_moves": sum(1 for ln in lines if ln.modified),
              "ironing_moves": ironing_moves, "ironing_lifted_moves": ironing_lifted, "ironing": options.ironing}
    if smooth is not None:
        report["smooth_ironing"] = smooth
    return out, report


def _top_lines_vs_fall_line(lines: list[G.Line], prep: dict) -> float | None:
    """How far (deg) the topmost layer's lines run from the fall line, when the top has one."""
    from .integrations.bambu_studio import angle_between, line_direction

    fl = (prep.get("fall_line") or {})
    if fl.get("deg") is None or fl.get("coherence", 0) < MIN_FALL_LINE_COHERENCE:
        return None
    got = line_direction([ln.move for ln in lines if ln.move is not None])
    return None if got is None else round(angle_between(got[0], fl["deg"]), 1)


_RETRACT_RE = re.compile(r"^;\s*retract(?:ion)?_length\s*=\s*([\d.]+)", re.MULTILINE)
_FIL_RETRACT_RE = re.compile(r"^;\s*filament_retract(?:ion)?_length\s*=\s*([\d.]+)", re.MULTILINE)


def _retraction(text: str, fallback: float | None = None) -> float:
    """The retraction length (mm of filament) the slicer used: the filament's own where its
    profile sets one (TPU: 0.4-0.8 mm; flexible filament jams on long retractions), else the
    printer's, from the settings block."""
    m = _FIL_RETRACT_RE.search(text) or _RETRACT_RE.search(text)
    if m:
        return float(m.group(1))
    return float(fallback) if fallback else 0.8


_TIME_RE = re.compile(r";\s*(?:model printing time|estimated printing time \(normal mode\)|total estimated time)"
                      r"\s*[:=]\s*([^;\n]+)", re.IGNORECASE)


def _print_time(text: str) -> str | None:
    m = _TIME_RE.search(text[:20000]) or _TIME_RE.search(text[-20000:])
    return m.group(1).strip() if m else None


def unique_path(folder: Path, stem: str, suffix: str) -> Path:
    p = folder / f"{stem}{suffix}"
    k = 2
    while p.exists():
        p = folder / f"{stem} ({k}){suffix}"
        k += 1
    return p


def finish(job: Job, sliced: str | Path, out_dir: Path | None = None, progress: Progress = _noop) -> Path:
    """Finish a sliced file (.gcode.3mf from Bambu Studio / OrcaSlicer, or plain .gcode)."""
    sliced = Path(sliced)
    is_3mf = sliced.name.lower().endswith(".3mf")
    try:
        if is_3mf:
            plates = bambu.list_plates(sliced)
            if not plates:
                raise EngineError("This 3MF has no sliced plate in it. In Bambu Studio use "
                                  "File → Export → Export plate sliced file.")
            text = bambu.read_plate_gcode(sliced, plates[0])
        else:
            text = sliced.read_text(encoding="utf-8", errors="replace")
        out_text, report = finish_text(job, text, progress)
        out_dir = Path(out_dir or paths.output_dir())
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise EngineError(f"Couldn't save the print file in {out_dir} ({e.strerror or e}). "
                              "Choose another folder in Settings.") from e
        if is_3mf:
            out = unique_path(out_dir, job.file_stem("smooth"), ".gcode.3mf")
            bambu.write_gcode_3mf(sliced, out_text, out, plate=plates[0])
        else:
            out = unique_path(out_dir, job.file_stem("smooth"), ".gcode")
            out.write_text(out_text, encoding="utf-8")
        shutil.copy2(out, job.dir / ("result.gcode.3mf" if is_3mf else "result.gcode"))
    except EngineError as e:
        job.meta.update({"status": "failed", "error": str(e)})
        job.save()
        raise
    t = _print_time(text)
    sm = report.get("smooth_ironing")
    if t and sm:  # the slicer's estimate counts its own ironing, not anyplanar's
        extra = round((sm["time_s"] - sm["slicer_time_s"]) / 60.0)
        if extra:
            t = f"{t} {'+' if extra > 0 else '−'} {abs(extra)} min ironing"
        cool = round(sm.get("cool_s", 0.0) / 60.0)
        if cool:
            t = f"{t} + {cool} min cooling"
    report.update({"output": str(out), "print_time": t, "time": time.time()})
    job.meta.update({"status": "done", "result": report})
    job.meta.pop("error", None)
    job.save()
    progress("package", 1.0, "Done")
    return out


# ----------------------------------------------------------------------------------------------
# flat copy to compare
# ----------------------------------------------------------------------------------------------
def flat_model(job: Job) -> tuple[Path, dict]:
    """The model as it sits on the plate for the smooth print (same turn, same spot), saved for a
    normal slice in flat layers: the flat copy to compare, so the stair-steps anyplanar smooths
    away can be seen side by side. Returns the 3MF and the slice's settings: a top skin as thick
    as the smooth print's (``top_skin_mm`` in flat 0.2 mm layers)."""
    mesh = job.placed_mesh()
    mesh.name = job.name
    folder = job.dir / "flat"
    folder.mkdir(exist_ok=True)
    out = folder / "flat.3mf"
    save_3mf(out, mesh)
    h = defaults()["nominal_layer_height_mm"]
    return out, {"top_shell_layers": int(math.ceil(job.options.top_skin_mm / h - 1e-6))}


def flat_key(job: Job) -> dict:
    """What the flat copy depends on: once any of it changes, an older copy no longer matches."""
    o = job.options
    return {"filament": o.filament, "plate_type": o.plate_type, "infill_percent": o.infill_percent,
            "supports": o.supports, "top_skin_mm": o.top_skin_mm, "ironing": o.ironing != "off",
            "rotation_deg": float(job.meta.get("rotation_deg", 0.0)), "scale_percent": list(job.scale)}


def finish_flat(job: Job, sliced: str | Path, out_dir: Path | None = None) -> Path:
    """Save the flat copy's sliced file next to the smooth one, as the slicer made it (nothing
    to bend or check: it is the slicer's own print)."""
    sliced = Path(sliced)
    is_3mf = sliced.name.lower().endswith(".3mf")
    if is_3mf:
        plates = bambu.list_plates(sliced)
        if not plates:
            raise EngineError("The slicer saved a file without a sliced plate in it.")
        text = bambu.read_plate_gcode(sliced, plates[0])
    else:
        text = sliced.read_text(encoding="utf-8", errors="replace")
    out_dir = Path(out_dir or paths.output_dir())
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise EngineError(f"Couldn't save the print file in {out_dir} ({e.strerror or e}). "
                          "Choose another folder in Settings.") from e
    suffix = ".gcode.3mf" if is_3mf else ".gcode"
    out = unique_path(out_dir, job.file_stem("flat"), suffix)
    shutil.copy2(sliced, out)
    for old in job.dir.glob("flat/flat.gcode*"):
        old.unlink()
    shutil.copy2(out, job.dir / "flat" / f"flat{suffix}")
    rec = {"output": str(out), "print_time": _print_time(text), "time": time.time(), "key": flat_key(job)}
    job.meta = Job(job.dir).meta  # what was saved while it sliced (the settings it was sliced with are in the key)
    job.meta["flat"] = rec
    job.save()
    return out


def toolpaths(job: Job, max_segments: int = 250_000) -> dict:
    """The bent layers of the finished file, for the 3D view (line segments + layer index)."""
    res = job.dir / "result.gcode.3mf"
    if res.exists():
        text = bambu.read_plate_gcode(res, bambu.list_plates(res)[0])
    elif (job.dir / "result.gcode").exists():
        text = (job.dir / "result.gcode").read_text(encoding="utf-8", errors="replace")
    else:
        raise EngineError("No finished file yet.")
    zb = job.meta.get("field", {}).get("z_base", 0.0)
    segs, lay = [], []
    for m in G.moves(G.parse(text)):
        if m.e > 0 and m.xy_length > 0 and max(m.z0, m.z1) > zb and m.feature not in NON_PART_FEATURES:
            segs.append((m.x0, m.y0, m.z0, m.x1, m.y1, m.z1))
            lay.append(m.layer)
    a = np.array(segs, np.float32).reshape(-1, 6)
    l = np.array(lay, np.int32)
    if len(a) > max_segments:  # keep the topmost layers
        keep = np.argsort(-l, kind="stable")[:max_segments]
        keep.sort()
        a, l = a[keep], l[keep]
    lmin = int(l.min()) if len(l) else 0
    return {"segments": _b64(a), "layers": _b64((l - lmin).astype(np.uint16)), "count": int(len(a)),
            "layer_count": int(l.max() - lmin + 1) if len(l) else 0}


# ----------------------------------------------------------------------------------------------
# find the job that a sliced G-code belongs to (Bambu Studio post-processing hook)
# ----------------------------------------------------------------------------------------------
def find_job_for_gcode(lines: list[G.Line], root: Path | None = None, max_age_days: float = 60) -> Job | None:
    ob = outline_bbox(lines)
    if ob is None:
        return None
    bbox, top_z = ob
    best, best_score = None, None
    now = time.time()
    for folder in sorted((root or paths.jobs_dir()).glob("*/job.json"), reverse=True)[:200]:
        try:
            job = Job(folder.parent)
        except (OSError, ValueError):
            continue
        prep = job.meta.get("prepared")
        if not prep or now - prep.get("time", 0) > max_age_days * 86400:
            continue
        sc = match_score(prep, bbox, top_z)
        if sc is not None and (best_score is None or sc < best_score - 1e-9):
            best, best_score = job, sc
    return best
