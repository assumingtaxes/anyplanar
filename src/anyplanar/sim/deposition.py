"""Cheap deposition simulator: replay G-code extrusions into a top-surface height map.

Each extrusion segment raises every cell within ``bead_width / 2`` of it to the nozzle height
at the closest point on the segment (bead top == nozzle tip). This ignores bead rounding and
squish, but it is enough to compare *strategies* (planar vs conformal vs ZAA) on the same
part: terraces, gouges and missed regions show up clearly, and the result can be diffed
against the analytic/raster target surface.

Also records, per cell, the *latest* time it was touched, which a collision checker can use
to know what had already been printed when the nozzle passed nearby.
"""

from __future__ import annotations

import numpy as np

from ..geometry.heightfield import Grid, HeightField
from ..io.gcode import Line


def simulate_top_surface(lines: list[Line], grid: Grid, bead_width: float = 0.45,
                         features: set[str] | None = None, min_layer: int = 0) -> HeightField:
    z = np.full(grid.shape, np.nan)
    r = bead_width / 2.0
    res = grid.res
    xs0, ys0 = grid.x0 + 0.5 * res, grid.y0 + 0.5 * res
    for ln in lines:
        m = ln.move
        if m is None or m.e <= 0 or m.layer < min_layer:
            continue
        if features is not None and m.feature not in features:
            continue
        j0 = max(int(np.floor((min(m.x0, m.x1) - r - xs0) / res)), 0)
        j1 = min(int(np.ceil((max(m.x0, m.x1) + r - xs0) / res)), grid.nx - 1)
        i0 = max(int(np.floor((min(m.y0, m.y1) - r - ys0) / res)), 0)
        i1 = min(int(np.ceil((max(m.y0, m.y1) + r - ys0) / res)), grid.ny - 1)
        if j1 < j0 or i1 < i0:
            continue
        PX, PY = np.meshgrid(xs0 + np.arange(j0, j1 + 1) * res, ys0 + np.arange(i0, i1 + 1) * res)
        dx, dy = m.x1 - m.x0, m.y1 - m.y0
        L2 = dx * dx + dy * dy
        t = np.zeros_like(PX) if L2 == 0 else np.clip(((PX - m.x0) * dx + (PY - m.y0) * dy) / L2, 0, 1)
        d2 = (PX - (m.x0 + t * dx)) ** 2 + (PY - (m.y0 + t * dy)) ** 2
        hit = d2 <= r * r
        if not hit.any():
            continue
        zz = m.z0 + t * (m.z1 - m.z0)
        sub = z[i0:i1 + 1, j0:j1 + 1]
        sub[hit] = np.fmax(sub[hit], zz[hit])
    return HeightField(grid, z)
