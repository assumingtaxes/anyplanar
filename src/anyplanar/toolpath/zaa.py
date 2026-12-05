"""Z anti-aliasing (ZAA) post-pass: sub-layer Z offsets on top-surface / wall extrusions.

Song, Ray, Sokolov & Lefebvre, "Anti-aliasing for fused filament deposition" (CAD 2017) is the
origin; OrcaSlicer 2.4 ships it natively (``ContourZ.cpp``, by adob). This standalone pass
exists for the hybrid pipeline: after conformal layers handle the low-slope macro shape, ZAA
removes the residual sub-layer aliasing on whatever is left (steeper flanks, clamped regions).

Per extrusion point (moves resampled to ``step`` mm):
    s  = true surface height at (x, y)        (height field of the design or analytic surface)
    d  = s - z                                (how far the design surface is from the nozzle)
    only if -h < d < h  (we are in the topmost layer at this XY), apply
    dz = clamp(d, -h * max_frac, +h * max_frac);   dz = 0 if |dz| < min_dz
    E *= (h + dz) / h                         (the bead grows/shrinks with the gap below)
Perimeters are only lowered by default (raising an outer wall next to an already-printed
lower one is the classic ZAA collision; Orca does the same).

Because |dz| < h, the nozzle never dips below the previous layer: collision-safe by
construction, apart from the wall-raising case above.

The printer starts every move where the last one ended, whatever the move's own start says, so
:func:`apply_zaa` keeps the path joined up: a run of polished moves leaves the unpolished path
and comes back to it at its ends, and two polished moves meet at one height.
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from ..geometry.heightfield import HeightField
from ..io.gcode import Line, Move

DEFAULT_FEATURES = {"Top surface", "Outer wall", "Ironing"}
# walls are never raised (Bambu/Orca and PrusaSlicer feature names)
WALL_FEATURES = {"Outer wall", "Inner wall", "Overhang wall", "External perimeter", "Perimeter", "Overhang perimeter"}


def zaa_move(m: Move, surface: HeightField, layer_h: float, step: float = 0.2, max_frac: float = 0.5,
             min_dz: float = 0.02, allow_raise: bool = True) -> list[Move]:
    n = max(1, int(math.ceil(m.xy_length / step)))
    t = np.linspace(0, 1, n + 1)
    xs = m.x0 + (m.x1 - m.x0) * t
    ys = m.y0 + (m.y1 - m.y0) * t
    zs = m.z0 + (m.z1 - m.z0) * t
    s = np.asarray(surface.sample(xs, ys, order=1, fill=np.nan), float)
    d = s - zs
    use = np.isfinite(d) & (d > -layer_h) & (d < layer_h)
    dz = np.clip(np.where(use, d, 0.0), -layer_h * max_frac, layer_h * max_frac)
    if not allow_raise:
        dz = np.minimum(dz, 0.0)
    dz = np.where(np.abs(dz) < min_dz, 0.0, dz)
    if not np.any(dz):
        return [m]
    z_new = zs + dz
    out = []
    for k in range(n):
        scale = (layer_h + 0.5 * (dz[k] + dz[k + 1])) / layer_h
        out.append(replace(m, x0=xs[k], y0=ys[k], z0=z_new[k], x1=xs[k + 1], y1=ys[k + 1], z1=z_new[k + 1],
                           e=m.e / n * scale))
    return out


def apply_zaa(lines: list[Line], surface: HeightField, layer_h: float, features=DEFAULT_FEATURES,
              step: float = 0.2, max_frac: float = 0.5, min_dz: float = 0.02) -> list[Line]:
    """:func:`zaa_move` on every matching extrusion, with the surface sampled once for the whole
    program.

    Only moves that go somewhere are polished: lifting a deretraction (E only) would make the
    nozzle bob up and back down where the line starts."""
    from .warp import subdivide

    sel = [i for i, ln in enumerate(lines)
           if ln.move is not None and ln.move.e > 0 and ln.move.xy_length > 0 and ln.move.feature in features]
    if not sel:
        return list(lines)
    moves = [lines[i].move for i in sel]
    n, P, first = subdivide(moves, step)
    owner = np.repeat(np.arange(len(moves)), n + 1)
    h = np.array([m.layer_height if np.isfinite(m.layer_height) else layer_h for m in moves], float)[owner]
    raise_ok = np.array([m.feature not in WALL_FEATURES for m in moves], bool)[owner]
    s = np.asarray(surface.sample(P[:, 0], P[:, 1], order=1, fill=np.nan), float)
    d = s - P[:, 2]
    use = np.isfinite(d) & (d > -h) & (d < h)
    dz = np.clip(np.where(use, d, 0.0), -h * max_frac, h * max_frac)
    dz = np.where(raise_ok, dz, np.minimum(dz, 0.0))
    dz = np.where(np.abs(dz) < min_dz, 0.0, dz)
    # Join the path up. A polished move that carries straight on from the polished move before it
    # meets it at one height, the nearer the slicer's path of the two (a wall a top hands over to
    # is still never raised); any other starts where the nozzle is, on the unpolished path, and a
    # polished move that nothing polished carries on from ends there too.
    last = first + n
    prev_move = -1
    joined = np.zeros(len(moves), bool)
    k = 0
    for i, ln in enumerate(lines):
        if ln.move is None:
            continue
        if k < len(sel) and i == sel[k]:
            joined[k] = (k > 0 and prev_move == sel[k - 1]
                         and bool(np.all(np.abs(P[first[k]] - P[last[k - 1]]) < 1e-6)))
            k += 1
        prev_move = i
    dz[first[~joined]] = 0.0
    ends_run = np.ones(len(moves), bool)
    ends_run[:-1] = ~joined[1:]
    dz[last[ends_run]] = 0.0
    for k in np.flatnonzero(joined):
        a, b = dz[last[k - 1]], dz[first[k]]
        dz[last[k - 1]] = dz[first[k]] = a if abs(a) <= abs(b) else b
    changed = np.zeros(len(moves), bool)
    np.logical_or.at(changed, owner, dz != 0)
    X, Y, Z, DZ, H = P[:, 0].tolist(), P[:, 1].tolist(), (P[:, 2] + dz).tolist(), dz.tolist(), h.tolist()
    out: list[Line] = []
    j = 0
    for i, ln in enumerate(lines):
        if j >= len(sel) or i != sel[j]:
            out.append(ln)
            continue
        m, f, nj = moves[j], int(first[j]), int(n[j])
        if not changed[j]:
            out.append(ln)
        else:
            for k in range(nj):
                a, b = f + k, f + k + 1
                scale = (H[a] + 0.5 * (DZ[a] + DZ[b])) / H[a]
                sm = replace(m, x0=X[a], y0=Y[a], z0=Z[a], x1=X[b], y1=Y[b], z1=Z[b], e=m.e / nj * scale)
                out.append(Line(ln.raw if k == 0 else "", sm, modified=True))
        j += 1
    return out
