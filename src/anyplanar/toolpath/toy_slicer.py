"""Raster-only "slicer" for height-field solids — for simulation and tests ONLY.

Real toolpaths (perimeters, infill patterns, seams, Bambu headers) come from OrcaSlicer /
Bambu Studio run on the warped mesh. This toy exists so the warp -> slice -> unwarp ->
simulate loop can be exercised end-to-end in CI without a slicer binary.

It fills each slicer-space layer ``z'_k`` with straight raster lines wherever the (warped)
solid reaches that layer, alternating X/Y direction per layer, and writes Bambu-style
annotations (``; CHANGE_LAYER``, ``; Z_HEIGHT:``, ``; LAYER_HEIGHT:``, ``; FEATURE:``).
"""

from __future__ import annotations

import math

import numpy as np

from ..geometry.heightfield import HeightField

FIL_AREA = math.pi * (1.75 / 2) ** 2


def _runs(mask_row: np.ndarray) -> list[tuple[int, int]]:
    m = np.r_[False, mask_row, False].astype(np.int8)
    d = np.diff(m)
    starts, ends = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
    return list(zip(starts, ends))


def raster_gcode(top_slicer: HeightField, layer_h: float = 0.2, first_layer_h: float = 0.2,
                 line_w: float = 0.45, feed: float = 3000.0, top_feature_layers: int = 3) -> str:
    """``top_slicer``: the solid's top surface expressed in slicer space (i.e. already warped)."""
    g = top_slicer.grid
    S = top_slicer.z
    zmax = np.nanmax(S)
    out = ["; toy raster slicer (simulation only)", "G90", "M83"]
    z = first_layer_h
    k = 0
    xs = g.x0 + (np.arange(g.nx) + 0.5) * g.res
    ys = g.y0 + (np.arange(g.ny) + 0.5) * g.res
    while z <= zmax + 1e-9:
        h = first_layer_h if k == 0 else layer_h
        mask = np.nan_to_num(S, nan=-1.0) >= z - 1e-6
        # top layers: material ends within the next few layers in this column
        remaining = np.nan_to_num(S, nan=-1.0) - z
        is_top = mask & (remaining < top_feature_layers * layer_h)
        out += ["; CHANGE_LAYER", f"; Z_HEIGHT: {z:.4f}", f"; LAYER_HEIGHT: {h:.4f}"]
        e_per_mm = line_w * h / FIL_AREA
        along_x = (k % 2 == 0)
        n_rows = g.ny if along_x else g.nx
        step = max(1, int(round(line_w / g.res)))
        feature_now = None
        flip = False
        for i in range(0, n_rows, step):
            row = mask[i, :] if along_x else mask[:, i]
            trow = is_top[i, :] if along_x else is_top[:, i]
            runs = _runs(row)
            if flip:
                runs = runs[::-1]
            for a, b in runs:
                feat = "Top surface" if trow[a:b].mean() > 0.5 else "Internal solid infill"
                if feat != feature_now:
                    out.append(f"; FEATURE: {feat}")
                    feature_now = feat
                if along_x:
                    p0, p1 = (xs[a], ys[i]), (xs[b - 1], ys[i])
                else:
                    p0, p1 = (xs[i], ys[a]), (xs[i], ys[b - 1])
                if flip:
                    p0, p1 = p1, p0
                L = math.dist(p0, p1)
                out.append(f"G1 X{p0[0]:.3f} Y{p0[1]:.3f} Z{z:.4f} F12000")
                if L > 0:
                    out.append(f"G1 X{p1[0]:.3f} Y{p1[1]:.3f} E{L * e_per_mm:.5f} F{feed:.0f}")
            flip = not flip
        k += 1
        z = round(z + layer_h, 6)
    return "\n".join(out) + "\n"
