"""Ironing on curved tops.

The slicer irons the squashed model's flat top like any flat top: a slow, low-flow pass with the
nozzle at the top layer's height, lines ~0.15 mm apart. Unwarping bends that pass onto the curved
top with everything else (:func:`anyplanar.toolpath.warp.unwarp_gcode` keeps its flow as the
slicer planned it). One thing differs from flat ironing: on a slope the flat of the nozzle tip
is tilted against the surface, so with its centre on the surface its uphill edge would dig in by
``r * tan(slope)`` (0.1 mm at 17 deg for the P1S's 0.3 mm flat) and plough plastic downhill.

:func:`lift_ironing` raises each ironing point just enough that no part of the flat presses more
than ``press`` into what is printed below it: the printed heights so far, dilated by a disc of the
flat's radius, minus ``press``. On flat tops that is the top layer's own height, as in normal
ironing; it never lowers a move.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from ..io.gcode import Line

IRONING_FEATURES = {"Ironing"}


def is_ironing(ln: Line) -> bool:
    return ln.move is not None and ln.move.feature in IRONING_FEATURES


def _disc(radius: float, res: float) -> tuple[np.ndarray, np.ndarray]:
    k = int(np.ceil(radius / res))
    dy, dx = np.mgrid[-k:k + 1, -k:k + 1]
    keep = np.hypot(dx, dy) * res <= radius + 0.5 * res
    return dy[keep], dx[keep]


def lift_ironing(lines: list[Line], tip_radius: float, press: float = 0.05, res: float = 0.1) -> tuple[list[Line], int]:
    """Raise ironing moves so the nozzle flat presses at most ``press`` into the printed top.

    Returns the new program and the number of ironing moves that were raised. Heights are taken
    in program order: each ironing run sees everything printed before it, not what comes later."""
    iron = [i for i, ln in enumerate(lines) if is_ironing(ln)]
    if not iron:
        return list(lines), 0
    ipts = np.array([(lines[i].move.x0, lines[i].move.y0, lines[i].move.x1, lines[i].move.y1) for i in iron], float)
    pad = tip_radius + 2 * res
    x0, y0 = ipts[:, [0, 2]].min() - pad, ipts[:, [1, 3]].min() - pad
    nx = int(np.ceil((ipts[:, [0, 2]].max() + pad - x0) / res)) + 1
    ny = int(np.ceil((ipts[:, [1, 3]].max() + pad - y0) / res)) + 1
    H = np.full((ny, nx), -np.inf, np.float32)  # printed height so far; -inf = nothing printed
    dy, dx = _disc(tip_radius, res)

    def deposit(rows: list[tuple]) -> None:
        if not rows:
            return
        a = np.array(rows, float)
        d = a[:, 3:] - a[:, :3]
        n = np.maximum(1, np.ceil(np.hypot(d[:, 0], d[:, 1]) / (0.5 * res))).astype(int)
        own = np.repeat(np.arange(len(a)), n + 1)
        t = np.concatenate([np.linspace(0.0, 1.0, k + 1) for k in n])
        p = a[own, :3] + d[own] * t[:, None]
        ix = np.floor((p[:, 0] - x0) / res).astype(int)
        iy = np.floor((p[:, 1] - y0) / res).astype(int)
        ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
        np.maximum.at(H, (iy[ok], ix[ok]), p[ok, 2].astype(np.float32))

    def need(px: np.ndarray, py: np.ndarray) -> np.ndarray:
        ix = np.floor((px - x0) / res).astype(int)
        iy = np.floor((py - y0) / res).astype(int)
        top = np.full(px.shape, -np.inf)
        for oy, ox in zip(dy, dx):
            jy, jx = np.clip(iy + oy, 0, ny - 1), np.clip(ix + ox, 0, nx - 1)
            top = np.maximum(top, H[jy, jx])
        return top - press

    out: list[Line] = []
    pending: list[tuple] = []
    raised = 0
    i, N = 0, len(lines)
    while i < N:
        ln = lines[i]
        if not is_ironing(ln):
            m = ln.move
            if m is not None and m.e > 0 and m.xy_length > 0:
                pending.append((m.x0, m.y0, m.z0, m.x1, m.y1, m.z1))
            out.append(ln)
            i += 1
            continue
        j = i  # one run of ironing moves (its own tiny extrusion doesn't count as printed top)
        while j < N and (is_ironing(lines[j]) or lines[j].move is None):
            j += 1
        deposit(pending)
        pending = []
        run = [k for k in range(i, j) if lines[k].move is not None]
        m = [lines[k].move for k in run]
        z0 = need(np.array([v.x0 for v in m]), np.array([v.y0 for v in m]))
        z1 = need(np.array([v.x1 for v in m]), np.array([v.y1 for v in m]))
        lift = dict(zip(run, zip(z0.tolist(), z1.tolist())))
        for k in range(i, j):
            ln = lines[k]
            if k not in lift:
                out.append(ln)
                continue
            v = ln.move
            a, b = max(v.z0, lift[k][0]), max(v.z1, lift[k][1])
            if a - v.z0 > 1e-4 or b - v.z1 > 1e-4:
                out.append(Line(ln.raw, replace(v, z0=a, z1=b), modified=True))
                raised += 1
            else:
                out.append(ln)
        i = j
    return out, raised
