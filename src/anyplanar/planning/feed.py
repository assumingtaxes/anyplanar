"""Feed-rate planning for non-planar moves.

Firmware treats the programmed F as the speed along the 3D path, and clamps the whole move so
no axis exceeds its own limit. On a P1S the Z axis is far slower than X/Y (see
data/printers/*.json, ``machine_max_speed_z``), so a sloped move silently slows to
``F_max = vz_max * L / |dz|``. We make that explicit (predictable print time, consistent
pressure-advance behaviour) and add two more caps:

* volumetric: thicker real layers (J > 1) push more plastic per mm -> scale F down so the
  melt rate stays under the filament's max volumetric speed;
* optional constant-volumetric mode: keep mm^3/s equal to what the slicer planned.
"""

from __future__ import annotations

import math
from dataclasses import replace

from ..io.gcode import Line, Move

FILAMENT_AREA_175 = math.pi * (1.75 / 2) ** 2  # mm^2


def limit_move(m: Move, vz_max: float, max_vol_speed: float | None = None,
               filament_area: float = FILAMENT_AREA_175) -> Move:
    """Return the move with F reduced to respect Z speed and volumetric limits (mm/s inputs)."""
    L = m.length
    if L <= 0 or m.f <= 0:
        return m
    f = m.f  # mm/min
    dz = abs(m.z1 - m.z0)
    if dz > 1e-9:
        f = min(f, vz_max * 60.0 * L / dz)
    if max_vol_speed and m.e > 0:
        vol_per_mm = m.e * filament_area / L  # mm^3 per mm of path
        f = min(f, max_vol_speed * 60.0 / vol_per_mm)
    return m if f >= m.f else replace(m, f=f)


def limit_program(lines: list[Line], vz_max: float, max_vol_speed: float | None = None) -> list[Line]:
    out = []
    for ln in lines:
        # ln.arc: a piece of a slicer arc nothing has bent. It is written back as the slicer's own
        # G2/G3; rewriting it here turned it into straight moves at stale heights.
        if ln.move is None or not ln.modified or ln.arc:
            out.append(ln)
            continue
        nm = limit_move(ln.move, vz_max, max_vol_speed)
        out.append(ln if nm is ln.move else Line(ln.raw, nm, modified=True))
    return out
