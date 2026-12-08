#!/usr/bin/env python3
"""Run the v0 pipeline on the parametric test parts and write figures + numbers for the docs.

    python scripts/demo_report.py            # -> docs/img/*.png, docs/img/demo_results.json

SIMULATION ONLY: toolpaths come from the toy raster slicer and a bead-top deposition model.
Numbers compare strategies on equal footing; they are not print-quality predictions.
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from anyplanar import testmodels  # noqa: E402
from anyplanar.geometry.clearance import ToolheadModel, max_slope_from_flat, printable_envelope  # noqa: E402
from anyplanar.geometry.heightfield import HeightField, rasterize_upper_envelope  # noqa: E402
from anyplanar.io import gcode as G  # noqa: E402
from anyplanar.io.threemf import Mesh  # noqa: E402
from anyplanar.layers.field import build_column_ramp  # noqa: E402
from anyplanar.sim.deposition import simulate_top_surface  # noqa: E402
from anyplanar.sim.metrics import cusp_height, rms, terrace_spacing  # noqa: E402
from anyplanar.toolpath.toy_slicer import raster_gcode  # noqa: E402
from anyplanar.toolpath.warp import unwarp_gcode  # noqa: E402

IMG = ROOT / "docs" / "img"
RES = 0.25
H = 0.2


def rotate(mesh: Mesh, deg: float) -> Mesh:
    a = math.radians(deg)
    R = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    return Mesh(mesh.vertices @ R.T, mesh.faces.copy(), mesh.name)


def run_part(name: str, mesh: Mesh, head: ToolheadModel, simulate: bool = True) -> dict:
    t0 = time.time()
    hf = rasterize_upper_envelope(mesh, res=RES)
    T = printable_envelope(hf.z, RES, head, layer_allowance=H)
    clamp = hf.z - T
    f = build_column_ramp(HeightField(hf.grid, T), H, 0.08, 0.28)
    out = dict(
        part=name, tris=int(len(mesh.faces)),
        relief_mm=float(np.nanmax(hf.z) - np.nanmin(hf.z)),
        max_slope_deg=float(np.nanmax(hf.slope_deg())),
        clamped_fraction=float(np.nanmean(clamp > 0.05)),
        clamped_max_mm=float(np.nanmax(clamp)),
        clamped_volume_mm3=float(np.nansum(clamp) * RES * RES),
        field=f.report,
    )
    if simulate:
        X, Y = hf.grid.centers()
        Sw = np.where(np.isnan(hf.z), np.nan, f.to_slicer(X, Y, np.nan_to_num(hf.z, nan=-1)))
        planar = simulate_top_surface(G.parse(raster_gcode(hf, H, line_w=0.5)), hf.grid, bead_width=0.55)
        warped = unwarp_gcode(G.parse(raster_gcode(HeightField(hf.grid, Sw), H, line_w=0.5)), f, max_seg=0.5)
        nonplanar = simulate_top_surface(warped, hf.grid, bead_width=0.55)
        inner = np.zeros_like(hf.z, bool)
        inner[8:-8, 8:-8] = True
        # stay away from the vertical side walls, where both strategies are identical
        from scipy.ndimage import binary_erosion
        inner &= binary_erosion(~np.isnan(hf.z), iterations=int(1.5 / RES))
        out["rms_error_planar_mm"] = rms(np.where(inner, hf.z - planar.z, np.nan))
        out["rms_error_nonplanar_mm"] = rms(np.where(inner, hf.z - nonplanar.z, np.nan))
        out["_arrays"] = (hf, T, planar, nonplanar, f)
    out["seconds"] = round(time.time() - t0, 1)
    return out


def fig_cross_section(res_dome: dict):
    hf, T, planar, nonplanar, f = res_dome["_arrays"]
    g = hf.grid
    iy = g.ny // 2
    xs = g.x0 + (np.arange(g.nx) + 0.5) * g.res
    S = hf.z[iy]
    fig, axes = plt.subplots(2, 1, figsize=(10, 6.5), sharex=True)
    for ax, title in zip(axes, ["planar slicing (stock)", "anyplanar warp: planar core + conformal band"]):
        ax.fill_between(xs, 0, np.nan_to_num(S, nan=0), color="#dfe6ee", label="part")
        ax.plot(xs, S, color="k", lw=1.2, label="design surface")
        ax.set_title(title, loc="left", fontsize=11)
        ax.set_ylabel("z (mm)")
    zl = np.arange(0.2, np.nanmax(S) + 1e-6, H)
    for z in zl:
        axes[0].plot(xs, np.where(S >= z - 1e-6, z, np.nan), color="#3b6ea5", lw=0.5)
    zs_levels = np.arange(0.2, f.z_top_slicer + 1e-6, H)
    for zs in zs_levels:
        zr = f.to_real(xs, np.full_like(xs, g.y0 + (iy + 0.5) * g.res), np.full_like(xs, zs))
        axes[1].plot(xs, np.where(zr <= np.nan_to_num(S, nan=-1) + 1e-6, zr, np.nan),
                     color="#c0392b" if zs > f.z_base else "#3b6ea5", lw=0.5)
    axes[1].plot(xs, T[iy], color="#c0392b", lw=1.0, ls="--", label="printable envelope T (P1S head)")
    axes[1].legend(loc="upper right", fontsize=8)
    axes[1].set_xlabel("x (mm)")
    for ax in axes:
        ax.set_ylim(0, np.nanmax(S) + 1)
    fig.tight_layout()
    fig.savefig(IMG / "cross_section_dome.png", dpi=150)
    plt.close(fig)


def fig_error_maps(res_wave: dict):
    hf, T, planar, nonplanar, f = res_wave["_arrays"]
    e1, e2 = hf.z - planar.z, hf.z - nonplanar.z
    ext = [hf.grid.x0, hf.grid.x0 + hf.grid.nx * RES, hf.grid.y0, hf.grid.y0 + hf.grid.ny * RES]
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.4))
    im0 = axes[0].imshow(hf.z, origin="lower", extent=ext, cmap="viridis")
    axes[0].set_title("design top surface z (mm)")
    fig.colorbar(im0, ax=axes[0], shrink=0.8)
    for ax, e, t in [(axes[1], e1, f"planar  RMS {res_wave['rms_error_planar_mm']:.3f} mm"),
                     (axes[2], e2, f"warped  RMS {res_wave['rms_error_nonplanar_mm']:.3f} mm")]:
        im = ax.imshow(e, origin="lower", extent=ext, cmap="RdBu_r", vmin=-0.25, vmax=0.25)
        ax.set_title("surface error, " + t)
        fig.colorbar(im, ax=ax, shrink=0.8)
    for ax in axes:
        ax.set_xlabel("x (mm)")
    fig.tight_layout()
    fig.savefig(IMG / "error_maps_wave.png", dpi=90)
    plt.close(fig)


def fig_head(head: ToolheadModel):
    xs = np.arange(-40, 40.01, 0.25)
    X, Y = np.meshgrid(xs, xs)
    C = head.clearance(X, Y)
    fig, ax = plt.subplots(figsize=(6.4, 5.4))
    im = ax.imshow(np.where(np.isfinite(C), C, np.nan), origin="lower", extent=[-40, 40, -40, 40],
                   cmap="magma_r", vmin=0, vmax=20)
    ax.set_title("P1S toolhead clearance C(dx, dy), mm above tip\n(estimate, margin applied; white = open)")
    ax.set_xlabel("dx (mm, machine +X)")
    ax.set_ylabel("dy (mm, machine +Y = rear)")
    fig.colorbar(im, ax=ax, shrink=0.85)
    fig.tight_layout()
    fig.savefig(IMG / "p1s_clearance_map.png", dpi=150)
    plt.close(fig)


def fig_stairstep(head: ToolheadModel):
    phi = np.linspace(0.5, 89.5, 300)
    fig, ax1 = plt.subplots(figsize=(8, 4.2))
    ax1.plot(phi, cusp_height(H, phi), color="#3b6ea5", label="cusp height h·cos φ (mm)")
    ax1.set_xlabel("surface slope φ from horizontal (deg)")
    ax1.set_ylabel("cusp height (mm)")
    ax2 = ax1.twinx()
    ax2.plot(phi, terrace_spacing(H, phi), color="#c0392b", label="terrace spacing h/tan φ (mm)")
    ax2.set_ylabel("terrace spacing (mm)")
    ax2.set_yscale("log")
    flat = max_slope_from_flat(head, H)
    ax1.axvspan(0, 11, color="#2ecc71", alpha=0.18, label="conformal on stock P1S (≈11–12°, X-direction)")
    ax1.axvspan(11, flat, color="#f1c40f", alpha=0.15, label=f"conformal only along open directions (≤{flat:.0f}° tip-flat limit)")
    ax1.axvspan(flat, 75, color="#95a5a6", alpha=0.12, label="ZAA territory (|dz| < h)")
    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax1.legend(h1 + h2, l1 + l2, fontsize=7.5, loc="upper right")
    ax1.set_title(f"Planar stair-stepping at h = {H} mm vs what each technique can fix", loc="left", fontsize=11)
    fig.tight_layout()
    fig.savefig(IMG / "stairstep_vs_slope.png", dpi=150)
    plt.close(fig)


def main():
    IMG.mkdir(parents=True, exist_ok=True)
    head = ToolheadModel.load(ROOT / "data/toolheads/bambu_p1s_stock.json")
    keepout = ToolheadModel.load(ROOT / "data/toolheads/bambu_keepout_cylinder.json")
    parts = {"dome": testmodels.dome(), "wave": testmodels.wave(), "rim": testmodels.rim(),
             "slope_steps": testmodels.slope_steps()}
    results = {}
    for name, mesh in parts.items():
        r = run_part(name, mesh, head, simulate=name in ("dome", "wave", "rim"))
        rk = run_part(name, mesh, keepout, simulate=False)
        r["clamped_volume_mm3_bambu_keepout"] = rk["clamped_volume_mm3"]
        results[name] = r
        print(name, {k: v for k, v in r.items() if k not in ("_arrays", "field")})
    parts["ramp"] = testmodels.ramp(angle_deg=14.0)
    rot = {}
    for name in ("ramp", "rim"):
        rot[name] = {}
        for a in (0, 30, 60, 90):
            r = run_part(f"{name}@{a}", rotate(parts[name], a), head, simulate=False)
            rot[name][a] = r["clamped_volume_mm3"]
        print("rotation", name, rot[name])
    fig_cross_section(results["dome"])
    fig_error_maps(results["wave"])
    fig_head(head)
    fig_stairstep(head)
    clean = {k: {kk: vv for kk, vv in v.items() if kk != "_arrays"} for k, v in results.items()}
    (IMG / "demo_results.json").write_text(json.dumps({"parts": clean, "rotation_clamped_volume_mm3": rot,
                                                       "grid_res_mm": RES, "layer_h_mm": H}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
