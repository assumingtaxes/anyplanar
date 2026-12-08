"""anyplanar command line.

    anyplanar inspect part.3mf                      # relief, slopes, what the P1S head can print conformally
    anyplanar plan part.3mf -o out/                 # layer field + warped mesh to hand to the slicer
    anyplanar unwarp out/warped.gcode.3mf --field out/field.npz -o part_nonplanar.gcode.3mf

The slice step in between is OrcaSlicer / Bambu Studio on out/warped.3mf with the P1S profile
(see anyplanar.slicer, docs/04-architecture.md). Everything here is v0: tested in simulation
only, never on a printer yet.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from .geometry.clearance import ToolheadModel, max_slope_from_flat, printable_envelope
from .geometry.heightfield import rasterize_upper_envelope
from .io import bambu
from .io import gcode as G
from .io.threemf import load_3mf, save_3mf
from .layers.field import ColumnRampField, build_field
from .planning.feed import limit_program
from .toolpath.warp import refine_mesh, unwarp_gcode, warp_mesh

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"


def _load_defaults() -> dict:
    return json.loads((DATA / "process" / "nonplanar_defaults.json").read_text(encoding="utf-8"))


def _head(path: str | None) -> ToolheadModel:
    return ToolheadModel.load(path or DATA / "toolheads" / "bambu_p1s_stock.json")


def cmd_inspect(a) -> int:
    d = _load_defaults()
    mesh = load_3mf(a.model)
    head = _head(a.head)
    res = a.res or d["collision_check_resolution_mm"]
    hf = rasterize_upper_envelope(mesh, res=res)
    T = printable_envelope(hf.z, res, head, layer_allowance=d["layer_allowance_mm"])
    clamp = hf.z - T
    slope = hf.slope_deg()
    rep = {
        "triangles": int(len(mesh.faces)),
        "bounds_mm": mesh.bounds.round(3).tolist(),
        "top_relief_mm": round(float(np.nanmax(hf.z) - np.nanmin(hf.z)), 3),
        "slope_deg_p50_p90_max": [round(float(np.nanpercentile(slope, q)), 1) for q in (50, 90, 100)],
        "tip_flat_slope_limit_deg": round(max_slope_from_flat(head, d["nominal_layer_height_mm"]), 1),
        "conformal_fraction_of_top": round(float(np.nanmean(clamp <= 0.05)), 3),
        "clamped_volume_mm3": round(float(np.nansum(clamp) * res * res), 1),
        "head_model": head.name,
    }
    print(json.dumps(rep, indent=2))
    return 0


def cmd_plan(a) -> int:
    d = _load_defaults()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mesh = load_3mf(a.model)
    head = _head(a.head)
    res = d["collision_check_resolution_mm"]
    hf = rasterize_upper_envelope(mesh, res=res)
    field = build_field(hf, head, d["layer_allowance_mm"], d["nominal_layer_height_mm"], d["min_layer_thickness_mm"],
                        d["max_layer_thickness_mm"], first_layer_h=d["first_layer_height_mm"],
                        smooth_sigma_mm=d["envelope_smoothing_sigma_mm"], max_passes=int(d.get("max_curved_passes", 2)),
                        skin_mm=a.top_skin)
    fine = (field.needs_detail, d.get("mesh_refine_detail_edge_mm", 0.25)) if field.passes > 1 else None
    refined = refine_mesh(mesh, d["mesh_refine_max_edge_mm"], z_range=(field.z_base, np.inf), fine=fine)
    warped = warp_mesh(refined, field)
    save_3mf(out / "warped.3mf", warped)
    field.save(out / "field.npz")
    (out / "plan.json").write_text(json.dumps({"field": field.report, "slicer_overrides":
                                               d["slicer_overrides_for_warped_slice"]}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(field.report, indent=2))
    if not field.report["feasible"]:
        print("WARNING: layer thickness bounds could not be met; see plan.json", file=sys.stderr)
    print(f"next: slice {out / 'warped.3mf'} with the P1S profile + overrides in plan.json, then `anyplanar unwarp`")
    return 0


def cmd_unwarp(a) -> int:
    d = _load_defaults()
    field = ColumnRampField.load(a.field)
    src = Path(a.sliced)
    text = bambu.read_plate_gcode(src) if src.suffix == ".3mf" else src.read_text(encoding="utf-8", errors="replace")
    lines = unwarp_gcode(G.parse(text), field, max_seg=d["unwarp_max_segment_mm"])
    fil = json.loads((DATA / "filaments" / f"{a.filament}.json").read_text(encoding="utf-8"))
    lines = limit_program(lines, vz_max=d["speeds_mm_s"]["z_max"], max_vol_speed=fil["max_volumetric_speed_mm3_s"])
    out_text = G.emit(lines)
    if src.suffix == ".3mf":
        bambu.write_gcode_3mf(src, out_text, a.output)
    else:
        Path(a.output).write_text(out_text, encoding="utf-8")
    print(f"wrote {a.output}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="anyplanar", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect", help="report what can be printed conformally")
    p.add_argument("model")
    p.add_argument("--head", help="toolhead JSON (default: data/toolheads/bambu_p1s_stock.json)")
    p.add_argument("--res", type=float)
    p.set_defaults(fn=cmd_inspect)
    p = sub.add_parser("plan", help="compute the layer field and the warped mesh")
    p.add_argument("model")
    p.add_argument("-o", "--out", default="out")
    p.add_argument("--head")
    p.add_argument("--top-skin", type=float, default=1.0, help="top skin printed in even 0.2 mm layers (mm)")
    p.set_defaults(fn=cmd_plan)
    p = sub.add_parser("unwarp", help="map sliced warped G-code back to real space")
    p.add_argument("sliced", help=".gcode or .gcode.3mf produced by slicing warped.3mf")
    p.add_argument("--field", required=True)
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--filament", default="bambu_pla_basic",
                   help="data/filaments/<id>.json whose melt-rate limit caps the speed (e.g. generic_tpu)")
    p.set_defaults(fn=cmd_unwarp)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
