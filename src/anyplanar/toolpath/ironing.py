"""Ironing on curved tops.

The slicer irons the squashed model's flat top like any flat top: a slow, low-flow pass with the
nozzle at the top layer's height, lines ~0.15 mm apart. Unwarping bends that pass onto the curved
top with everything else (:func:`anyplanar.toolpath.warp.unwarp_gcode` keeps its flow as the
slicer planned it). One thing differs from flat ironing: on a slope the flat of the nozzle tip
is tilted against the surface, so with its centre on the surface its uphill edge would dig in by
``r * tan(slope)`` (0.1 mm at 17 deg for the P1S's 0.3 mm flat) and plough plastic downhill.

Two ways to iron, chosen in the app:

*Grip* (:func:`lift_ironing`): the slicer's pass, bent, raised at each point just enough that no
part of the flat presses more than ``press`` into what is printed below it: the printed heights so
far, dilated by a disc of the flat's radius, minus ``press``. On flat tops that is the top layer's
own height, as in normal ironing; it never lowers a move. The slicer's lines run in one direction
whatever the slope does, and where they cross a slope the level flat of the tip leaves a tiny step
at every line: ``spacing * tan(slope)`` high (0.03 mm every 0.15 mm on the ramp). That reads as a
fine, grippy texture.

*Smooth* (:func:`smooth_ironing`): replaces each slicer ironing run with anyplanar's own lines
over the same area, laid along the fall line (straight up and down the slope). Moving along the
slope, the tip's uphill edge passes over every point at the same depth, so no steps are left
between lines. Where the top slopes one way (a ramp) the lines are straight. Where it curves
every way (a wave, a dome) they bend with the slope, evenly spaced (:func:`_streamlines`), so the
direction of the ironing changes smoothly: splitting such a top into areas of straight lines, one
per slope direction (0.1.6), printed as a patchwork of petals, each catching the light its own
way. Spacing, flow, speed and pressing depth are settings.

Where the slope holds the nozzle off the surface (only the uphill edge of the flat touches), the
ironing plastic comes out above the surface. Going uphill nothing presses it afterwards (the
touching edge is ahead of the opening), and it sets as fine grains; going downhill, the touching
edge trails the opening and smooths it in. On a ramp, whose straight lines go down and up in turn,
the plastic is laid on the downhill strokes (up to twice the flow, none uphill), moving over
gradually as the slope holds the tip off; the total stays the same. On curved tops the lines can't
take turns like that (they start and end all over), and lines next to each other often went the
same way: the Dome's ironing laid its plastic in bands a few lines wide, from half to one and a
half times the setting, which could be felt as ridges running down the slope (TPU Dome print,
0.1.9). So there every line is ironed downhill, and the nozzle glides back up, just clear of the
top, along the next line before ironing it (:func:`_downhill_pieces`, :func:`_downhill_order`).

Where the top is nearly flat, the fall line turns quickly from point to point, and lines along
it all run into the highest point: on the Dome's crown they bunched up and stopped there in a
star, with a patch of straight lines in the middle. Below a slope of a few degrees the lines turn
to one direction instead (the slicer's), blending smoothly into the fall line as the slope grows
(:data:`CROWN_SLOPE`).

A later pass of curved layers (the Dome's middle, printed last) is ironed by the last run, which
also goes over a band of the top around it; its plastic fades out across the band while the
earlier run's fades in, so the two blend instead of meeting at an edge.

The slicer irons a top right after printing it. TPU is still soft then: on the TPU Dome (0.1.10)
each run swept round the dome, and what it ironed in its first 6 to 7 minutes came out rough,
crumpled and streaked, the rest smooth (half of the middle, a quarter of the outer part). So
before each run Smooth can wait, parked beside the part with the fans on full and the nozzle a
little cooler so it doesn't ooze (:attr:`SmoothSettings.cool_s`; the TPU filaments start at 8 min),
unless the run irons only a few square millimetres (:attr:`SmoothSettings.cool_area`).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

import numpy as np
from scipy import ndimage

from ..io.gcode import Line, Move

IRONING_FEATURES = {"Ironing"}
# Bambu Studio brackets every ironing path with these (GCode.cpp: M1031 S1 before an ironing path,
# S0 after it), which the P1S's firmware reads; Smooth brackets each of its own paths the same way
IRONING_ON = "M1031 S1 ;IRONING_EXTRUSIONS_START"
IRONING_OFF = "M1031 S0 ;IRONING_EXTRUSIONS_END"


def _is_marker(ln: Line) -> bool:
    return ln.move is None and ln.raw.lstrip().upper().startswith("M1031")


def is_ironing(ln: Line) -> bool:
    return ln.move is not None and ln.move.feature in IRONING_FEATURES


def _prints(m: Move | None) -> bool:
    return m is not None and m.e > 0 and m.xy_length > 0


def _disc(radius: float, res: float) -> tuple[np.ndarray, np.ndarray]:
    k = int(np.ceil(radius / res))
    dy, dx = np.mgrid[-k:k + 1, -k:k + 1]
    keep = np.hypot(dx, dy) * res <= radius + 0.5 * res
    return dy[keep], dx[keep]


class _Heights:
    """Printed height so far on a grid (-inf where nothing is printed), and what the nozzle's flat
    tip needs to clear it."""

    def __init__(self, x0: float, y0: float, x1: float, y1: float, tip_radius: float, res: float = 0.1,
                 bead_half_width: float = 0.21):
        pad = tip_radius + 2 * res
        self.x0, self.y0, self.res = x0 - pad, y0 - pad, res
        self.nx = int(np.ceil((x1 + pad - self.x0) / res)) + 1
        self.ny = int(np.ceil((y1 + pad - self.y0) / res)) + 1
        self.H = np.full((self.ny, self.nx), -np.inf, np.float32)
        self.dy, self.dx = _disc(tip_radius, res)
        k = int(np.ceil(bead_half_width / (0.5 * res)))
        self.across = np.linspace(-bead_half_width, bead_half_width, 2 * k + 1)

    def deposit(self, rows: list[tuple]) -> None:
        """Add extrusion segments (x0, y0, z0, x1, y1, z1), each a bead as wide as a line (the
        lines of a top layer are 0.42 mm apart: their centres alone leave gaps the flat misses)."""
        if not rows:
            return
        a = np.array(rows, float)
        d = a[:, 3:] - a[:, :3]
        L = np.hypot(d[:, 0], d[:, 1])
        n = np.maximum(1, np.ceil(L / (0.5 * self.res))).astype(int)
        own = np.repeat(np.arange(len(a)), n + 1)
        t = np.concatenate([np.linspace(0.0, 1.0, k + 1) for k in n])
        p = a[own, :3] + d[own] * t[:, None]
        nx_, ny_ = -d[own, 1] / L[own], d[own, 0] / L[own]  # unit normal in XY
        px = (p[:, 0, None] + nx_[:, None] * self.across[None, :]).ravel()
        py = (p[:, 1, None] + ny_[:, None] * self.across[None, :]).ravel()
        pz = np.repeat(p[:, 2], self.across.size)
        ix = np.floor((px - self.x0) / self.res).astype(int)
        iy = np.floor((py - self.y0) / self.res).astype(int)
        ok = (ix >= 0) & (ix < self.nx) & (iy >= 0) & (iy < self.ny)
        np.maximum.at(self.H, (iy[ok], ix[ok]), pz[ok].astype(np.float32))

    def _cells(self, px, py):
        ix = np.clip(np.floor((np.asarray(px) - self.x0) / self.res).astype(int), 0, self.nx - 1)
        iy = np.clip(np.floor((np.asarray(py) - self.y0) / self.res).astype(int), 0, self.ny - 1)
        return iy, ix

    def at(self, px, py) -> np.ndarray:
        iy, ix = self._cells(px, py)
        return self.H[iy, ix].astype(float)

    def under_flat(self, px, py) -> np.ndarray:
        """Highest printed point anywhere under the tip's flat centred at (px, py)."""
        iy, ix = self._cells(px, py)
        top = np.full(np.shape(iy), -np.inf)
        for oy, ox in zip(self.dy, self.dx):
            top = np.maximum(top, self.H[np.clip(iy + oy, 0, self.ny - 1), np.clip(ix + ox, 0, self.nx - 1)])
        return top


def lift_ironing(lines: list[Line], tip_radius: float, press: float = 0.05, res: float = 0.1) -> tuple[list[Line], int]:
    """Raise ironing moves so the nozzle flat presses at most ``press`` into the printed top.

    Returns the new program and the number of ironing moves that were raised. Heights are taken
    in program order: each ironing run sees everything printed before it, not what comes later."""
    iron = [i for i, ln in enumerate(lines) if is_ironing(ln)]
    if not iron:
        return list(lines), 0
    ipts = np.array([(lines[i].move.x0, lines[i].move.y0, lines[i].move.x1, lines[i].move.y1) for i in iron], float)
    hts = _Heights(ipts[:, [0, 2]].min(), ipts[:, [1, 3]].min(), ipts[:, [0, 2]].max(), ipts[:, [1, 3]].max(),
                   tip_radius, res)

    out: list[Line] = []
    pending: list[tuple] = []
    raised = 0
    i, N = 0, len(lines)
    while i < N:
        ln = lines[i]
        if not is_ironing(ln):
            m = ln.move
            if _prints(m):
                pending.append((m.x0, m.y0, m.z0, m.x1, m.y1, m.z1))
            out.append(ln)
            i += 1
            continue
        j = i  # one run of ironing moves (its own tiny extrusion doesn't count as printed top)
        while j < N and (is_ironing(lines[j]) or lines[j].move is None):
            j += 1
        hts.deposit(pending)
        pending = []
        run = [k for k in range(i, j) if lines[k].move is not None]
        m = [lines[k].move for k in run]
        z0 = hts.under_flat(np.array([v.x0 for v in m]), np.array([v.y0 for v in m])) - press
        z1 = hts.under_flat(np.array([v.x1 for v in m]), np.array([v.y1 for v in m])) - press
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


# ----------------------------------------------------------------------------------------------
# smooth ironing: anyplanar's own lines along the fall line
# ----------------------------------------------------------------------------------------------
@dataclass
class SmoothSettings:
    spacing: float = 0.12  # mm between lines
    flow: float = 0.10  # plastic per area, as a fraction of a normal layer (Bambu's "ironing flow")
    speed: float = 20.0  # mm/s
    press: float = 0.05  # how deep the tip's uphill edge may press into the printed top
    layer_h: float = 0.2  # normal layer height the flow is relative to
    filament_d: float = 1.75
    retract: float = 0.8  # mm of filament, for travels between areas
    hop: float = 0.4  # lift for travels between areas
    travel_speed: float = 200.0
    piece: float = 0.25  # longest straight piece along a line (the top curves under it)
    z_speed: float = 20.0  # the printer's fastest Z (mm/s): gliding up a slope is no faster
    glide: float = 0.1  # how high the nozzle glides over the top back up to the next line
    cool_s: float = 0.0  # wait before each run, parked beside the part, so the top firms up
    # only before runs that iron at least this much (mm²): the rim sample's top is 22 runs of up
    # to 76 mm² each (steps along its steep crown, 17 of them on one layer), which would wait
    # for hours over a few square millimetres; the Dome's, the ramp's and the wave's are 890 and up
    cool_area: float = 200.0


# the wait before a run (cool_s): where the nozzle waits and how
PARK_SIDE = 10.0  # mm beside the footprint of what is printed, so an ooze drips onto the plate
PARK_LIFT = 1.0  # mm above everything printed (2.5 x the slicer's hop; the safety check allows 2)
STANDBY_DROP = 60.0  # °C cooler while waiting: TPU at 230 °C oozes, at 170 °C it doesn't
REHEAT_S = 60  # s before the end of the wait the nozzle heats back up (the P1S needs ~20)
WAIT_STEP_S = 60  # one Bambu wait (M400 S<s>, as in Bambu's own G-code) per minute at most
_WORD = re.compile(r"([A-Z])\s*([-+]?\d*\.?\d+)")


class _Printed:
    """What the program written so far has printed and set: the footprint and the top of the
    part's printing moves (its layers, not the purge line before them), the nozzle temperature
    and the fans (Bambu: M106 P1 part cooling, P2 the auxiliary fan; S 0 to 255)."""

    def __init__(self):
        self.n = 0
        self.box: list[float] | None = None  # x0, y0, x1, y1 of the part's layers
        self.any_box: list[float] | None = None  # of any printing move (G-code without layers)
        self.top = -math.inf
        self.temp: float | None = None
        self.fans: dict[int, float] = {}

    def read(self, out: list[Line]) -> "_Printed":
        for ln in out[self.n:]:
            m = ln.move
            if m is None:
                code = ln.raw.split(";", 1)[0].strip().upper()
                if not code.startswith(("M104", "M109", "M106", "M107")):
                    continue
                head = code.split()[0]
                w = {k: float(v) for k, v in _WORD.findall(code[len(head):])}
                if head in ("M104", "M109") and "S" in w and "T" not in w:
                    self.temp = w["S"]
                elif head == "M106":
                    self.fans[int(w.get("P", 1))] = w.get("S", 255.0)
                elif head == "M107":
                    self.fans[int(w.get("P", 1))] = 0.0
            elif _prints(m):
                for name in ("box", "any_box") if m.layer >= 0 else ("any_box",):
                    b = getattr(self, name)
                    lo_x, hi_x = min(m.x0, m.x1), max(m.x0, m.x1)
                    lo_y, hi_y = min(m.y0, m.y1), max(m.y0, m.y1)
                    setattr(self, name, [lo_x, lo_y, hi_x, hi_y] if b is None else
                            [min(b[0], lo_x), min(b[1], lo_y), max(b[2], hi_x), max(b[3], hi_y)])
                self.top = max(self.top, m.z0, m.z1)
        self.n = len(out)
        return self


def ironing_runs(lines: list[Line]) -> list[tuple[int, int]]:
    """(first, last) index of each run of the slicer's ironing: from its first printing ironing
    move to its last, within one layer and with no other printing in between."""
    runs: list[tuple[int, int]] = []
    start = last = layer = None
    for i, ln in enumerate(lines):
        m = ln.move
        if m is None:
            continue
        if is_ironing(ln) and _prints(m):
            if start is not None and m.layer != layer:
                runs.append((start, last))
                start = None
            if start is None:
                start, layer = i, m.layer
            last = i
        elif start is not None and (_prints(m) or m.layer != layer):
            runs.append((start, last))
            start = None
    if start is not None:
        runs.append((start, last))
    return runs


def _area_mask(moves: list[Move], res: float, close_r: float):
    """The area the slicer ironed: its lines on a grid, gaps between them closed."""
    a = np.array([(m.x0, m.y0, m.x1, m.y1) for m in moves], float)
    pad = close_r + 4 * res
    x0, y0 = a[:, [0, 2]].min() - pad, a[:, [1, 3]].min() - pad
    nx = int(np.ceil((a[:, [0, 2]].max() + pad - x0) / res)) + 1
    ny = int(np.ceil((a[:, [1, 3]].max() + pad - y0) / res)) + 1
    raster = np.zeros((ny, nx), bool)
    d = a[:, 2:] - a[:, :2]
    n = np.maximum(1, np.ceil(np.hypot(d[:, 0], d[:, 1]) / (0.5 * res))).astype(int)
    own = np.repeat(np.arange(len(a)), n + 1)
    t = np.concatenate([np.linspace(0.0, 1.0, k + 1) for k in n])
    p = a[own, :2] + d[own] * t[:, None]
    raster[np.floor((p[:, 1] - y0) / res).astype(int), np.floor((p[:, 0] - x0) / res).astype(int)] = True
    k = int(np.ceil(close_r / res))
    yy, xx = np.mgrid[-k:k + 1, -k:k + 1]
    mask = ndimage.binary_closing(raster, structure=xx * xx + yy * yy <= k * k + 0.5, border_value=0)
    return mask | raster, x0, y0


def _add_area(mask, x0: float, y0: float, res: float, area):
    """``mask`` (cells of ``res`` from ``(x0, y0)``) grown to take in ``area = (in_area(x, y),
    (x0, y0, x1, y1))`` as well, on the same cell grid."""
    fn, (bx0, by0, bx1, by1) = area
    ny, nx = mask.shape
    cx = max(0, int(math.ceil((x0 - (bx0 - 2 * res)) / res)))
    cy = max(0, int(math.ceil((y0 - (by0 - 2 * res)) / res)))
    ox, oy = x0 - cx * res, y0 - cy * res
    NX = max(cx + nx, int(math.ceil((bx1 + 2 * res - ox) / res)) + 1)
    NY = max(cy + ny, int(math.ceil((by1 + 2 * res - oy) / res)) + 1)
    out = np.zeros((NY, NX), bool)
    out[cy:cy + ny, cx:cx + nx] = mask
    X, Y = np.meshgrid(ox + (np.arange(NX) + 0.5) * res, oy + (np.arange(NY) + 0.5) * res)
    return out | np.asarray(fn(X, Y), bool), ox, oy


def _directions(mask, x0, y0, res, surface, nbins: int = 8, flat_slope: float = 0.05):
    """Fall-line direction class per mask cell, and the line angle (radians) of each class."""
    cres = 0.5  # the layer field is smooth; sample its slope coarsely
    step = max(1, int(round(cres / res)))
    ys = y0 + (np.arange(0, mask.shape[0], step) + 0.5) * res
    xs = x0 + (np.arange(0, mask.shape[1], step) + 0.5) * res
    X, Y = np.meshgrid(xs, ys)
    Z = np.asarray(surface(X.ravel(), Y.ravel()), float).reshape(X.shape)
    Z = np.where(np.isfinite(Z), Z, np.nanmean(Z) if np.isfinite(Z).any() else 0.0)
    gy, gx = np.gradient(Z, step * res)
    slope = np.hypot(gx, gy)
    ang = np.mod(np.arctan2(gy, gx), np.pi)  # fall-line orientation (a line, so mod 180)
    width = np.pi / nbins
    cls = np.floor((ang + 0.5 * width) / width).astype(int) % nbins
    cmask = mask[::step, ::step][:Z.shape[0], :Z.shape[1]]
    sloped = (slope >= flat_slope) & cmask
    w = np.where(sloped, slope, 0.0)
    # majority by slope within ~1.5 mm, so tiny patches don't get their own direction
    votes = np.stack([ndimage.uniform_filter(np.where(cls == b, w, 0.0), size=3, mode="nearest")
                      for b in range(nbins)])
    if sloped.any():
        main = int(np.argmax(votes.sum(axis=(1, 2))))
        cls = np.where(votes.max(axis=0) > 0, np.argmax(votes, axis=0), main)
    else:
        cls = np.zeros_like(cls)
    fine = np.repeat(np.repeat(cls, step, axis=0), step, axis=1)[:mask.shape[0], :mask.shape[1]]
    pad_y, pad_x = mask.shape[0] - fine.shape[0], mask.shape[1] - fine.shape[1]
    if pad_y or pad_x:
        fine = np.pad(fine, ((0, pad_y), (0, pad_x)), mode="edge")
    angles = {}
    for b in np.unique(fine[mask]):
        sel = (cls == b) & sloped
        if sel.any():  # slope-weighted mean orientation (doubled angles, so 0 and 180 agree)
            c, s = (w[sel] * np.cos(2 * ang[sel])).sum(), (w[sel] * np.sin(2 * ang[sel])).sum()
            angles[int(b)] = 0.5 * math.atan2(s, c)
        else:  # flat: any direction irons the same
            angles[int(b)] = math.radians(45.0)
    return fine, angles


def _segments(inside, x0, y0, res, angle: float, spacing: float, min_len: float = 0.3):
    """Straight segments at ``angle``, ``spacing`` apart, covering the cells where ``inside`` is
    true, in back-and-forth order: list of ((xa, ya), (xb, yb), line number)."""
    iy, ix = np.nonzero(inside)
    if iy.size == 0:
        return []
    cx, cy = x0 + (ix + 0.5) * res, y0 + (iy + 0.5) * res
    c, s = math.cos(angle), math.sin(angle)
    u, v = cx * c + cy * s, -cx * s + cy * c
    ks = np.arange(math.ceil(v.min() / spacing - 0.5), math.floor(v.max() / spacing + 0.5) + 1)
    du = 0.5 * res
    us = np.arange(u.min() - res, u.max() + res, du)
    V, U = np.meshgrid(ks * spacing, us, indexing="ij")
    X, Y = U * c - V * s, U * s + V * c
    jx = np.floor((X - x0) / res).astype(int)
    jy = np.floor((Y - y0) / res).astype(int)
    ok = (jx >= 0) & (jx < inside.shape[1]) & (jy >= 0) & (jy < inside.shape[0])
    hit = np.zeros(X.shape, bool)
    hit[ok] = inside[jy[ok], jx[ok]]
    out = []
    for r, k in enumerate(ks):
        row = hit[r].astype(np.int8)
        edges = np.flatnonzero(np.diff(np.concatenate([[0], row, [0]])))
        pieces = [(us[a], us[b - 1]) for a, b in zip(edges[::2], edges[1::2]) if us[b - 1] - us[a] >= min_len]
        if r % 2:
            pieces = [(b, a) for a, b in reversed(pieces)]
        vk = k * spacing
        for a, b in pieces:
            out.append(((a * c - vk * s, a * s + vk * c), (b * c - vk * s, b * s + vk * c), int(k)))
    return out


ONE_WAY = 0.9  # how much the top's fall lines agree (0 to 1) for straight ironing lines


def _slope_field(mask, x0, y0, res, surface, gres: float = 0.25):
    """The top's slope (dz/dx, dz/dy) on a coarse grid covering the mask: origin, cell, gx, gy."""
    step = max(1, int(round(gres / res)))
    g = step * res
    xs = x0 + np.arange(0, mask.shape[1] + 2 * step, step) * res
    ys = y0 + np.arange(0, mask.shape[0] + 2 * step, step) * res
    X, Y = np.meshgrid(xs, ys)
    Z = np.asarray(surface(X.ravel(), Y.ravel()), float).reshape(X.shape)
    bad = ~np.isfinite(Z)
    if bad.all():
        Z = np.zeros_like(Z)
    elif bad.any():  # off the part: the nearest height on it (no false slope at the edge)
        Z = Z[tuple(ndimage.distance_transform_edt(bad, return_distances=False, return_indices=True))]
    gy, gx = np.gradient(Z, g)
    return float(xs[0]), float(ys[0]), g, gx, gy


def _one_way(mask, x0, y0, res, surface, flat_slope: float = 0.05) -> float:
    """How much the fall lines over the mask agree, slope-weighted: 1 for a ramp or a roof, near
    0 for a dome or a wave."""
    fx0, fy0, g, gx, gy = _slope_field(mask, x0, y0, res, surface, gres=0.5)
    X = fx0 + np.arange(gx.shape[1]) * g
    Y = fy0 + np.arange(gx.shape[0]) * g
    ix = np.clip(((X - x0) / res).astype(int), 0, mask.shape[1] - 1)
    iy = np.clip(((Y - y0) / res).astype(int), 0, mask.shape[0] - 1)
    on = mask[np.ix_(iy, ix)]
    slope = np.hypot(gx, gy)
    w = np.where(on & (slope >= flat_slope), slope, 0.0)
    if w.sum() == 0:
        return 1.0
    a = 2 * np.arctan2(gy, gx)
    return float(math.hypot((w * np.cos(a)).sum(), (w * np.sin(a)).sum()) / w.sum())


CROWN_SLOPE = (math.tan(math.radians(1.5)), math.tan(math.radians(6.0)))  # one direction below, fall line above


def _main_direction(moves) -> float:
    """The slicer's ironing direction (radians, mod pi): the length-weighted mean in doubled
    angles, so lines going either way agree."""
    c = s = 0.0
    for m in moves:
        dx, dy = m.x1 - m.x0, m.y1 - m.y0
        L = math.hypot(dx, dy)
        if L > 0:
            a = 2.0 * math.atan2(dy, dx)
            c, s = c + L * math.cos(a), s + L * math.sin(a)
    return 0.5 * math.atan2(s, c) if (c or s) else math.radians(45.0)


def _streamlines(mask, x0, y0, res, surface, spacing: float, step: float = 0.1, flat_slope: float = 0.03,
                 min_len: float = 0.6, test: float = 2 / 3, keep_every: int = 2, phi0: float | None = None,
                 crown: tuple[float, float] = CROWN_SLOPE) -> list[np.ndarray]:
    """Evenly spaced lines along the fall line over the mask (Jobard & Lefer's streamlines).

    Each line follows the slope both ways from its seed until it leaves the area, turns sharply,
    or comes within ``test * spacing`` of another line or of itself (where it closes a loop); new
    seeds go ``spacing`` beside the lines already there. Where lines run together (up a dome) they
    end at 2/3 of the spacing and part to 4/3 of it before a new one starts between, so they are
    ``spacing`` apart on average. With ``phi0`` the lines run that way where the top is flatter
    than ``crown[0]`` and along the fall line where it is steeper than ``crown[1]``, turning
    smoothly between (the two directions are blended as doubled angles, so a line and its reverse
    are the same); without it, on flat spots (peaks, pits, saddles) a line keeps its direction.
    Points are ``step * keep_every`` apart; a line's direction (which end is first) means nothing."""
    fx0, fy0, g, GX, GY = _slope_field(mask, x0, y0, res, surface)
    gny, gnx = GX.shape
    GXl, GYl, M = GX.tolist(), GY.tolist(), mask.tolist()
    mny, mnx = mask.shape
    cell, d_test = spacing, test * spacing
    grid: dict[tuple[int, int], list] = {}
    c0, s0 = (math.cos(2 * phi0), math.sin(2 * phi0)) if phi0 is not None else (1.0, 0.0)
    lo_s, hi_s = crown

    def slope_at(px, py):
        fx, fy = min(max((px - fx0) / g, 0.0), gnx - 1.001), min(max((py - fy0) / g, 0.0), gny - 1.001)
        ix, iy = int(fx), int(fy)
        tx, ty = fx - ix, fy - iy
        a0, a1, b0, b1 = GXl[iy], GXl[iy + 1], GYl[iy], GYl[iy + 1]
        sx = (a0[ix] * (1 - tx) + a0[ix + 1] * tx) * (1 - ty) + (a1[ix] * (1 - tx) + a1[ix + 1] * tx) * ty
        sy = (b0[ix] * (1 - tx) + b0[ix + 1] * tx) * (1 - ty) + (b1[ix] * (1 - tx) + b1[ix + 1] * tx) * ty
        return sx, sy

    def inside(px, py):
        fx, fy = (px - x0) / res, (py - y0) / res
        return 0 <= fx < mnx and 0 <= fy < mny and M[int(fy)][int(fx)]

    def near(px, py, d, own):
        cx, cy = int(px // cell), int(py // cell)
        d2 = d * d
        for i in (cx - 1, cx, cx + 1):
            for j in (cy - 1, cy, cy + 1):
                for qx, qy, ln in grid.get((i, j), ()):
                    if ln != own and (qx - px) ** 2 + (qy - py) ** 2 < d2:
                        return True
        return False

    def loops(px, py, s, mine):
        """True where a line comes back near itself, more than a short arc from here: the
        blended directions can close into loops (on the wave: down a slope, across the flat pit,
        up the slope beside and back across the flat peak) and a line would go round and round."""
        cx, cy = int(px // cell), int(py // cell)
        d2, arc = d_test * d_test, 2 * d_test + step
        for i in (cx - 1, cx, cx + 1):
            for j in (cy - 1, cy, cy + 1):
                for qx, qy, qs in mine.get((i, j), ()):
                    if abs(qs - s) > arc and (qx - px) ** 2 + (qy - py) ** 2 < d2:
                        return True
        return False

    def heading(px, py, prev):
        """The line direction at a point, the way that agrees with ``prev``; None where the
        blended directions cancel (the line can't go on)."""
        sx, sy = slope_at(px, py)
        s = math.hypot(sx, sy)
        if phi0 is None:
            if s < flat_slope:
                return prev
            dx, dy = sx / s, sy / s
        else:
            t = min(max((s - lo_s) / (hi_s - lo_s), 0.0), 1.0)
            w = t * t * (3.0 - 2.0 * t)
            if s > 0:
                vx = w * (sx * sx - sy * sy) / (s * s) + (1.0 - w) * c0
                vy = w * 2.0 * sx * sy / (s * s) + (1.0 - w) * s0
            else:
                vx, vy = c0, s0
            if math.hypot(vx, vy) < 0.05:
                return None
            a = 0.5 * math.atan2(vy, vx)
            dx, dy = math.cos(a), math.sin(a)
        return (dx, dy) if dx * prev[0] + dy * prev[1] >= 0 else (-dx, -dy)

    def trace(px, py, prev, own, mine, ds):
        """Follow the directions from a seed one way; ``mine`` holds the line's own points with
        their distance along it from the seed (``ds`` a step: + ahead, - back)."""
        pts, s = [], 0.0
        for _ in range(100000):
            d1 = heading(px, py, prev)
            if d1 is None:
                break
            d2 = heading(px + 0.5 * step * d1[0], py + 0.5 * step * d1[1], d1)
            if d2 is None or d2[0] * prev[0] + d2[1] * prev[1] < 0.5:
                break  # turned sharply: a flat spot, or where the blended directions meet
            qx, qy, s = px + step * d2[0], py + step * d2[1], s + ds
            if not inside(qx, qy) or near(qx, qy, d_test, own) or loops(qx, qy, s, mine):
                break
            pts.append((qx, qy))
            mine.setdefault((int(qx // cell), int(qy // cell)), []).append((qx, qy, s))
            px, py, prev = qx, qy, d2
        return pts

    lines: list[list] = []
    queue: list[int] = []
    tried: set = set()

    def seed(sx, sy, t) -> bool:
        if not inside(sx, sy) or near(sx, sy, 0.99 * spacing, -1):
            return False
        key = (int(sx // cell), int(sy // cell))
        if key in tried:
            return False
        own = len(lines)
        d = heading(sx, sy, t)
        if d is None:
            tried.add(key)
            return False
        mine = {(int(sx // cell), int(sy // cell)): [(sx, sy, 0.0)]}
        ahead = trace(sx, sy, d, own, mine, step)
        back = trace(sx, sy, (-d[0], -d[1]), own, mine, -step)
        pts = back[::-1] + [(sx, sy)] + ahead
        if (len(pts) - 1) * step < min_len:
            tried.add(key)
            return False
        lines.append(pts)
        for qx, qy in pts:
            grid.setdefault((int(qx // cell), int(qy // cell)), []).append((qx, qy, own))
        queue.append(own)
        return True

    def grow():
        while queue:
            pts = lines[queue.pop()]
            for i in range(0, len(pts), 2):
                a, b = pts[max(i - 1, 0)], pts[min(i + 1, len(pts) - 1)]
                tx, ty = b[0] - a[0], b[1] - a[1]
                n = math.hypot(tx, ty)
                if n == 0:
                    continue
                tx, ty = tx / n, ty / n
                for sgn in (1.0, -1.0):
                    seed(pts[i][0] - sgn * ty * spacing, pts[i][1] + sgn * tx * spacing, (tx, ty))

    diag = (math.sqrt(0.5), math.sqrt(0.5))
    for _ in range(20):  # seed what the lines don't reach yet (the first time: everything)
        occ = np.zeros(mask.shape, bool)
        if lines:
            p = np.array([q for pts in lines for q in pts])
            jx = np.clip(((p[:, 0] - x0) / res).astype(int), 0, mnx - 1)
            jy = np.clip(((p[:, 1] - y0) / res).astype(int), 0, mny - 1)
            occ[jy, jx] = True
        far = ndimage.distance_transform_edt(~occ) * res if lines else np.full(mask.shape, np.inf)
        k = max(1, int(spacing / res))
        cand = mask & (far > 1.5 * spacing)
        sub = np.zeros_like(cand)
        sub[::k, ::k] = cand[::k, ::k]
        cy_, cx_ = np.nonzero(sub)
        if cy_.size == 0:
            break
        order = np.argsort(-np.minimum(far[cy_, cx_], 1e9))
        added = False
        for o in order:
            if seed(x0 + (cx_[o] + 0.5) * res, y0 + (cy_[o] + 0.5) * res, diag):
                added = True
                grow()
        if not added:
            break
    return [np.array(pts)[::keep_every] if (len(pts) - 1) % keep_every == 0
            else np.vstack([np.array(pts)[::keep_every], pts[-1]]) for pts in lines]


def _local_spacing(paths: list[np.ndarray], spacing: float, mask=None, x0: float = 0.0, y0: float = 0.0,
                   res: float = 0.05, reach: float = 0.3) -> list[np.ndarray]:
    """For each point of each line: the share of the top that point irons, as a multiple of a line
    ``spacing`` wide, between 0.5 and 2.

    With ``mask`` (the area, cells ``res`` wide from ``x0, y0``) it is the top nearest the point
    (within ``reach``) over the length of line it stands for: every bit of the top is some point's,
    so the plastic per area comes out even wherever the lines part, end or run together (the gaps
    beside a line miss the top ahead of the lines that end, and part of the top where they fan
    out). Without, the gap to the lines beside it (the mean of both sides)."""
    if not paths:
        return []
    from scipy.spatial import cKDTree
    P = np.vstack(paths)
    sizes = [len(p) for p in paths]
    if mask is not None and mask.any():
        k = 2  # cells res/2 wide: a point stands for ~0.024 mm2, some 40 of them
        tree = cKDTree(P)
        area = np.zeros(len(P))
        rows = max(1, 400_000 // max(mask.shape[1], 1))  # a strip at a time: a big top has millions
        for r0 in range(0, mask.shape[0], rows):
            fine = np.kron(mask[r0:r0 + rows], np.ones((k, k), bool))
            iy, ix = np.nonzero(fine)
            if iy.size == 0:
                continue
            cells = np.column_stack([x0 + (ix + 0.5) * res / k, y0 + (iy + 0.5 + r0 * k) * res / k])
            _, idx = tree.query(cells, distance_upper_bound=reach)
            area += np.bincount(idx[idx < len(P)], minlength=len(P))
        area *= (res / k) ** 2
        out = []
        for A, p in zip(np.split(area, np.cumsum(sizes)[:-1]), paths):
            if len(p) < 2:
                out.append(np.ones(len(p)))
                continue
            d = np.hypot(*np.diff(p, axis=0).T)
            L = np.concatenate([[0.5 * d[0]], 0.5 * (d[:-1] + d[1:]), [0.5 * d[-1]]])
            out.append(np.clip(A / np.maximum(spacing * L, 1e-9), 0.5, 2.0))
        return out
    own = np.repeat(np.arange(len(paths)), sizes)
    T = np.vstack([np.gradient(p, axis=0) if len(p) > 1 else np.array([[1.0, 0.0]]) for p in paths])
    T /= np.maximum(np.hypot(T[:, 0], T[:, 1]), 1e-9)[:, None]
    dist, idx = cKDTree(P).query(P, k=16, distance_upper_bound=2.5 * spacing)
    ok = np.isfinite(dist)
    idx = np.where(ok, idx, 0)
    ok &= own[idx] != own[:, None]
    v = P[idx] - P[:, None, :]
    across = T[:, None, 0] * v[..., 1] - T[:, None, 1] * v[..., 0]
    along = np.abs(T[:, None, 0] * v[..., 0] + T[:, None, 1] * v[..., 1])
    ok &= along < spacing
    left = np.where(ok & (across > 0), across, np.inf).min(axis=1)
    right = np.where(ok & (across < 0), -across, np.inf).min(axis=1)
    both = np.isfinite(left) & np.isfinite(right)
    gap = np.where(both, 0.5 * (left + right), np.where(np.isfinite(left), left,
                                                        np.where(np.isfinite(right), right, spacing)))
    s = np.clip(gap / spacing, 0.5, 2.0)
    return np.split(s, np.cumsum(sizes)[:-1])


def _turns(z, tol: float) -> list[int]:
    """Where a line along the top turns from rising to falling or back (indices of the highest
    and lowest points between), wiggles smaller than ``tol`` ignored."""
    out: list[int] = []
    lo = hi = ext = 0
    trend = 0
    for i in range(1, len(z)):
        if trend == 0:
            hi = i if z[i] > z[hi] else hi
            lo = i if z[i] < z[lo] else lo
            if z[i] - z[lo] > tol:
                if lo > 0:
                    out.append(lo)
                trend, ext = 1, i
            elif z[hi] - z[i] > tol:
                if hi > 0:
                    out.append(hi)
                trend, ext = -1, i
        elif trend > 0:
            if z[i] >= z[ext]:
                ext = i
            elif z[ext] - z[i] > tol:
                out.append(ext)
                trend, ext = -1, i
        else:
            if z[i] <= z[ext]:
                ext = i
            elif z[i] - z[ext] > tol:
                out.append(ext)
                trend, ext = 1, i
    return out


def _downhill_pieces(paths, scales, height, held, tol: float = 0.02, flat: float = 0.25):
    """Each line cut where it turns from rising to falling or back, each piece running from its
    high end to its low end: ``[(points, scales, free)]``. ``free``: the slope never holds the
    tip off there (``held`` below ``flat`` all along), so it irons the same either way."""
    out = []
    for P, sc in zip(paths, scales):
        if len(P) < 2:
            continue
        z = np.asarray(height(P[:, 0], P[:, 1]), float)
        w = np.asarray(held(P[:, 0], P[:, 1]), float)
        cuts = sorted(set(i for i in _turns(z, tol) if 0 < i < len(P) - 1))
        bounds = [0] + cuts + [len(P) - 1]
        for i, j in zip(bounds[:-1], bounds[1:]):
            q, qs, qz = P[i:j + 1], sc[i:j + 1], z[i:j + 1]
            if qz[0] < qz[-1]:
                q, qs = q[::-1], qs[::-1]
            out.append((q, qs, bool(w[i:j + 1].max() < flat)))
    return out


def _downhill_order(pieces, start):
    """The pieces in the order to iron them, as ``(points, scales, climb)``: from where the
    nozzle is, the piece whose low end is nearest next; the nozzle glides up along it (``climb``)
    and irons it back down, so it sweeps along the low ends. A free piece is ironed from its
    nearer end, without the climb."""
    n = len(pieces)
    if n == 0:
        return []
    low = np.array([p[0][-1] for p in pieces])
    high = np.array([p[0][0] for p in pieces])
    free = np.array([p[2] for p in pieces])
    left = np.ones(n, bool)
    pos = np.asarray(start, float)
    out = []
    for _ in range(n):
        dl = np.where(left, np.hypot(*(low - pos).T), np.inf)
        dh = np.where(left & free, np.hypot(*(high - pos).T), np.inf)
        i = int(np.argmin(np.minimum(dl, dh)))
        left[i] = False
        pts, sc, fr = pieces[i]
        if fr and dl[i] < dh[i]:
            pts, sc = pts[::-1], sc[::-1]
        out.append((pts, sc, not fr))
        pos = pts[-1]
    return out


def _simplify(P: np.ndarray, tol: float) -> np.ndarray:
    """Indices of the points of polyline ``P`` (n x 3) that keep every other point within
    ``tol`` of it (Douglas-Peucker)."""
    n = len(P)
    if n <= 2:
        return np.arange(n)
    keep = np.zeros(n, bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        a, b = P[i], P[j]
        ab = b - a
        L2 = float(ab @ ab)
        q = P[i + 1:j] - a
        if L2 > 0:
            t = np.clip(q @ ab / L2, 0.0, 1.0)
            d = np.linalg.norm(q - t[:, None] * ab, axis=1)
        else:
            d = np.linalg.norm(q, axis=1)
        k = int(np.argmax(d))
        if d[k] > tol:
            m = i + 1 + k
            keep[m] = True
            stack += [(i, m), (m, j)]
    return np.flatnonzero(keep)


def _densify(P: np.ndarray, step: float) -> np.ndarray:
    """Polyline ``P`` (n x 2) with points added so none are more than ``step`` apart."""
    out = [P[:1]]
    for a, b in zip(P[:-1], P[1:]):
        k = max(1, int(math.ceil(math.dist(a, b) / step)))
        t = np.linspace(0.0, 1.0, k + 1)[1:, None]
        out.append(a + (b - a) * t)
    return np.vstack(out)


def _inside_all(mask, x0, y0, res, p, q) -> bool:
    """Whether the straight line from p to q stays on the ironed area."""
    n = max(2, int(math.ceil(math.dist(p, q) / res)) + 1)
    jx = ((np.linspace(p[0], q[0], n) - x0) / res).astype(int)
    jy = ((np.linspace(p[1], q[1], n) - y0) / res).astype(int)
    ok = (jx >= 0) & (jx < mask.shape[1]) & (jy >= 0) & (jy < mask.shape[0])
    return bool(ok.all() and mask[jy, jx].all())


def smooth_ironing(lines: list[Line], tip_radius: float, surface, cfg: SmoothSettings | None = None,
                   res: float = 0.1, last_area=None, blend=None,
                   plate: tuple[float, float] = (256.0, 256.0)) -> tuple[list[Line], dict]:
    """Replace each run of the slicer's ironing with lines along the fall line over the same area.

    ``surface(x, y)`` is the curved top the layers follow (for the slope direction). Each run's
    replacement starts where the slicer's started and ends where it ended, so the program around
    it (retraction, wipe, the next layer) carries on as the slicer wrote it.

    ``last_area = (in_area(x, y), (x0, y0, x1, y1))``: more top for the program's last run to
    iron as well (the whole of a later pass of curved layers: the slicer irons only its top
    layer, not the rim where its layers step down to meet the top around it).

    ``blend = (in_area(x, y), weight(x, y), (x0, y0, x1, y1))`` does the same and blends the
    last run with the ones before it: the last run irons ``in_area`` with its plastic times
    ``weight`` (1 on the later pass, falling to 0 across a band around it), the runs before it
    with theirs times ``1 - weight``, leaving out where it is 1.

    With ``cfg.cool_s`` each run that irons at least ``cfg.cool_area`` first waits that long
    beside the part (``plate``: the build plate's size, which the nozzle stays on);
    ``info["cool_s"]`` counts the time, apart from ``time_s``."""
    cfg = cfg or SmoothSettings()
    if blend is None and last_area is not None:
        blend = (last_area[0], lambda x, y: np.ones(np.shape(x)), last_area[1])
    runs = ironing_runs(lines)
    info = {"runs": len(runs), "moves": 0, "length_mm": 0.0, "time_s": 0.0, "slicer_time_s": 0.0, "directions": 0,
            "cool_s": 0.0}
    if not runs:
        return list(lines), info
    allm = [lines[i].move for a, b in runs for i in range(a, b + 1) if _prints(lines[i].move)]
    xs = [v for m in allm for v in (m.x0, m.x1)]
    ys = [v for m in allm for v in (m.y0, m.y1)]
    if blend is not None:
        xs += [blend[2][0], blend[2][2]]
        ys += [blend[2][1], blend[2][3]]
    hts = _Heights(min(xs), min(ys), max(xs), max(ys), tip_radius, res)
    area = math.pi * (0.5 * cfg.filament_d) ** 2
    e_per_mm = cfg.flow * cfg.layer_h * cfg.spacing / area
    f_iron, f_travel = cfg.speed * 60.0, cfg.travel_speed * 60.0

    out: list[Line] = []
    done = 0
    printed = _Printed()
    # the slicer's ironing brackets (Bambu Studio: just before and after each ironing path) are
    # all dropped; Smooth writes its own around its paths
    markers = any(_is_marker(ln) for ln in lines)
    for a, b in runs:
        for ln in lines[done:a]:
            if markers and _is_marker(ln):
                continue
            out.append(ln)
            if _prints(ln.move) and not is_ironing(ln):
                m = ln.move
                hts.deposit([(m.x0, m.y0, m.z0, m.x1, m.y1, m.z1)])
        slicer = [lines[i].move for i in range(a, b + 1) if _prints(lines[i].move)]
        layer = lines[a].move.layer
        info["slicer_time_s"] += sum(m.length / max(m.f / 60.0, 1.0) for m in slicer)
        # comments, fan, progress … (not the ironing brackets: see above)
        out.extend(ln for ln in lines[a:b + 1] if ln.move is None and not _is_marker(ln))
        on = [False]

        def bracket(want: bool):
            if markers and on[0] != want:
                out.append(Line(IRONING_ON if want else IRONING_OFF))
                on[0] = want

        def need(px, py):
            px, py = np.asarray(px, float), np.asarray(py, float)
            z = np.maximum(hts.at(px, py), hts.under_flat(px, py) - cfg.press)
            return np.where(np.isfinite(z), z, np.asarray(surface(px, py), float))

        def held(px, py):
            """How far the slope holds the tip's centre off the top: 0 (flat) to 1 (0.02 mm)."""
            pz = need(px, py)
            under = hts.at(px, py)
            return np.clip((pz - np.where(np.isfinite(under), under, pz)) / 0.02, 0.0, 1.0)

        def clear(px, py):
            """The top's highest point under the flat (the nozzle glides this much above it)."""
            px, py = np.asarray(px, float), np.asarray(py, float)
            z = np.maximum(hts.at(px, py), hts.under_flat(px, py))
            return np.where(np.isfinite(z), z, np.asarray(surface(px, py), float))

        def move(p, q, e=0.0, f=f_iron):
            out.append(Line("", Move(p[0], p[1], p[2], q[0], q[1], q[2], e=e, f=f, feature="Ironing",
                                     layer=layer), modified=True))

        def travel(p, q, retract: bool, hop: float = cfg.hop):
            bracket(False)
            d = math.dist(p[:2], q[:2])
            n = max(2, int(math.ceil(d / 0.5)) + 1)
            tx, ty = np.linspace(p[0], q[0], n), np.linspace(p[1], q[1], n)
            zt = max(p[2], q[2], float(np.max(hts.under_flat(tx, ty)))) + hop
            if retract:
                move(p, p, e=-cfg.retract, f=1800.0)
            move(p, (p[0], p[1], zt), f=f_travel)
            move((p[0], p[1], zt), (q[0], q[1], zt), f=f_travel)
            move((q[0], q[1], zt), q, f=f_travel)
            if retract:
                move(q, q, e=cfg.retract, f=1800.0)
            info["time_s"] += d / cfg.travel_speed + 2 * (zt - min(p[2], q[2])) / 10.0

        mask, mx0, my0 = _area_mask(slicer, 0.05, 0.15)
        area = float(mask.sum()) * 0.05 ** 2  # mm² the slicer irons in this run
        own = None  # the slicer's own area of the last run (its plastic isn't blended away)
        if blend is not None and (a, b) == runs[-1]:
            own = (mask, mx0, my0)
            mask, mx0, my0 = _add_area(mask, mx0, my0, 0.05, (blend[0], blend[2]))

            def share(px, py):
                w = np.clip(np.asarray(blend[1](px, py), float), 0.0, 1.0)
                om, ox, oy = own
                jx, jy = np.floor((px - ox) / 0.05).astype(int), np.floor((py - oy) / 0.05).astype(int)
                ok = (jx >= 0) & (jx < om.shape[1]) & (jy >= 0) & (jy < om.shape[0])
                mine = np.zeros(np.shape(px), bool)
                mine[ok] = om[jy[ok], jx[ok]]
                return np.where(mine, 1.0, w)
        elif blend is not None:
            # leave the later pass to the last run, and fade out across the band around it
            Y, X = np.mgrid[0:mask.shape[0], 0:mask.shape[1]]
            wl = np.asarray(blend[1](mx0 + (X + 0.5) * 0.05, my0 + (Y + 0.5) * 0.05), float)
            mask = mask & (wl < 0.999)

            def share(px, py):
                return 1.0 - np.clip(np.asarray(blend[1](px, py), float), 0.0, 1.0)
        else:
            share = None
        first = lines[a].move
        pos = (first.x0, first.y0, first.z0)

        def cool(at):
            """Wait ``cfg.cool_s`` beside the part, so the top printed just before this run firms
            up, then come back to ``at``, where the run starts (the filament ready, as the slicer
            left it). Up off the top, retracted; parked beside everything printed so far (so an
            ooze drips onto the plate), on the side nearest the start; fans on full; the nozzle
            60 °C cooler until the last minute; then the fans as they were and back down."""
            bracket(False)
            st = printed.read(out)
            x0, y0, x1, y1 = st.box or st.any_box or (at[0], at[1], at[0], at[1])
            zp = max(st.top, at[2]) + PARK_LIFT
            cx, cy = min(max(at[0], x0), x1), min(max(at[1], y0), y1)
            sides = [(x0 - PARK_SIDE, cy), (x1 + PARK_SIDE, cy), (cx, y0 - PARK_SIDE), (cx, y1 + PARK_SIDE)]
            sides = [p for p in sides if 2.0 <= p[0] <= plate[0] - 2.0 and 2.0 <= p[1] <= plate[1] - 2.0]
            park = min(sides, key=lambda p: math.dist(p, at[:2])) if sides else at[:2]
            up, there = (at[0], at[1], zp), (park[0], park[1], zp)
            move(at, at, e=-cfg.retract, f=1800.0)
            move(at, up, f=f_travel)
            move(up, there, f=f_travel)
            wait = int(round(cfg.cool_s))
            temp = st.temp if st.temp is not None and st.temp >= 150.0 else None
            reheat = REHEAT_S if temp is not None and wait >= 2 * REHEAT_S else 0
            fans = {p: st.fans.get(p, 0.0) for p in (1, 2)}
            out.append(Line(f"; anyplanar: cooling {wait / 60:.0f} min before ironing, so the top firms up"))
            out.append(Line("M400"))
            if reheat:
                out.append(Line(f"M104 S{temp - STANDBY_DROP:.0f}"))
            out.extend(Line(f"M106 P{p} S255") for p in fans)

            def pause(s):
                while s > 0:
                    out.append(Line(f"M400 S{min(s, WAIT_STEP_S)}"))
                    s -= WAIT_STEP_S

            pause(wait - reheat)
            if reheat:
                out.append(Line(f"M104 S{temp:.0f}"))
                pause(reheat)
                out.append(Line(f"M109 S{temp:.0f}"))
            out.extend(Line(f"M106 P{p} S{v:.0f}") for p, v in fans.items())
            move(there, up, f=f_travel)
            move(up, at, f=f_travel)
            move(at, at, e=cfg.retract, f=1800.0)
            info["cool_s"] += wait + 2 * (math.dist(at[:2], park) / cfg.travel_speed + (zp - at[2]) / cfg.z_speed)

        if cfg.cool_s > 0 and area >= cfg.cool_area:
            cool(pos)
            info["cooled_runs"] = info.get("cooled_runs", 0) + 1

        def iron(px, py, scale=None, downhill=False):
            """Iron along one line of points; ``scale`` is the local line spacing / cfg.spacing.
            ``downhill``: the lines are all ironed down the slope (curved tops), so each gets its
            own plastic; otherwise they take turns and the downhill ones get the uphill ones'."""
            bracket(True)
            pz = need(px, py)
            # how far the slope holds the tip's centre off the top: from 0 (flat) to fully held
            # off at 0.02 mm, the plastic moves over to the downhill strokes
            w = held(px, py)
            sh = share(px, py) if share is not None else None
            for t in range(len(px) - 1):
                p0 = (float(px[t]), float(py[t]), float(pz[t]))
                p1 = (float(px[t + 1]), float(py[t + 1]), float(pz[t + 1]))
                L = math.dist(p0[:2], p1[:2])
                k_flow = 1.0
                if abs(p1[2] - p0[2]) > 0.02 * L:
                    h = min(w[t], w[t + 1])
                    if p1[2] > p0[2]:
                        k_flow = 1.0 - h
                    elif not downhill:
                        k_flow = 1.0 + h
                if scale is not None:
                    k_flow *= 0.5 * (scale[t] + scale[t + 1])
                if sh is not None:
                    k_flow *= 0.5 * (sh[t] + sh[t + 1])
                move(p0, p1, e=e_per_mm * L * k_flow)
                info["length_mm"] += L
                info["time_s"] += L / cfg.speed
                info["moves"] += 1
            return (float(px[-1]), float(py[-1]), float(pz[-1]))

        def glide(path):
            """From where the nozzle is along ``path`` (XY points), ``cfg.glide`` clear of the
            top all the way; returns where it ends, up in the air over the last point."""
            bracket(False)
            P = _densify(np.vstack([np.asarray(pos[:2], float)[None, :], np.asarray(path, float)]), 0.25)
            pts = np.column_stack([P, clear(P[:, 0], P[:, 1]) + cfg.glide])
            pts[0, 2] = max(pts[0, 2], pos[2])
            cur = pos
            for q in pts[_simplify(pts, 0.02)]:
                q = (float(q[0]), float(q[1]), float(q[2]))
                if math.dist(cur, q) > 1e-6:
                    move(cur, q, f=f_travel)
                    info["time_s"] += max(math.dist(cur[:2], q[:2]) / cfg.travel_speed,
                                          abs(q[2] - cur[2]) / cfg.z_speed)
                    cur = q
            return cur

        if _one_way(mask, mx0, my0, 0.05, surface) >= ONE_WAY:
            # the top slopes one way (a ramp, a roof): straight lines down it
            cls, angles = _directions(mask, mx0, my0, 0.05, surface)
            info["directions"] = max(info["directions"], len(angles))
            groups = []
            for c_, ang in angles.items():
                segs = _segments(mask & (cls == c_), mx0, my0, 0.05, ang, cfg.spacing)
                if segs:
                    groups.append(segs)
            while groups:  # the nearest area next
                gi = min(range(len(groups)), key=lambda g: min(math.dist(pos[:2], groups[g][0][0]),
                                                                math.dist(pos[:2], groups[g][-1][1])))
                segs = groups.pop(gi)
                if math.dist(pos[:2], segs[-1][1]) < math.dist(pos[:2], segs[0][0]):
                    segs = [(q, p, k) for p, q, k in reversed(segs)]
                prev_k = None
                for p, q, k in segs:
                    n = max(1, int(math.ceil(math.dist(p, q) / cfg.piece)))
                    px, py = np.linspace(p[0], q[0], n + 1), np.linspace(p[1], q[1], n + 1)
                    start = (float(px[0]), float(py[0]), float(need(px[:1], py[:1])[0]))
                    gap = math.dist(pos[:2], start[:2])
                    if prev_k is not None and abs(k - prev_k) <= 1 and gap <= 3 * cfg.spacing:
                        bracket(True)
                        move(pos, start, e=e_per_mm * gap)  # turn to the next line, still ironing
                        info["time_s"] += gap / cfg.speed
                    else:
                        travel(pos, start, retract=gap > 2.0)
                    pos = iron(px, py)
                    prev_k = k
        else:
            # curved every way (waves, domes): lines that bend with the slope, evenly spaced, so
            # the direction of the ironing changes smoothly and leaves no seams between areas;
            # on the flat (a crown) they turn to the slicer's direction. Each is ironed downhill,
            # so each line gets its own plastic, and the nozzle glides back up the next.
            info["curved"] = True
            paths = _streamlines(mask, mx0, my0, 0.05, surface, cfg.spacing, phi0=_main_direction(slicer))
            scales = _local_spacing(paths, cfg.spacing, mask, mx0, my0, 0.05)
            pieces = _downhill_pieces(paths, scales, need, held)
            for line, scale, climb in _downhill_order(pieces, pos[:2]):
                px, py = line[:, 0], line[:, 1]
                start = (float(px[0]), float(py[0]), float(need(px[:1], py[:1])[0]))
                gap = math.dist(pos[:2], (float(px[-1]), float(py[-1])) if climb else start[:2])
                if gap <= 2.0 and _inside_all(mask, mx0, my0, 0.05, pos[:2], line[-1] if climb else line[0]):
                    # over to the line and up it just clear of the top: sliding across the lines
                    # already ironed would mark them
                    top = glide(line[::-1] if climb else line[:1])
                    move(top, start, f=f_travel)
                    info["time_s"] += abs(top[2] - start[2]) / cfg.z_speed
                elif climb:
                    travel(pos, (float(px[-1]), float(py[-1]), float(need(px[-1:], py[-1:])[0])), retract=gap > 2.0)
                    pos = (float(px[-1]), float(py[-1]), float(need(px[-1:], py[-1:])[0]))
                    top = glide(line[::-1])
                    move(top, start, f=f_travel)
                    info["time_s"] += abs(top[2] - start[2]) / cfg.z_speed
                else:
                    travel(pos, start, retract=gap > 2.0)
                info["hops"] = info.get("hops", 0) + 1
                info["climbs"] = info.get("climbs", 0) + int(climb)
                pos = iron(px, py, scale, downhill=True)
        # end where the slicer's ironing ended, so its next moves carry on from there
        last = lines[b].move
        end = (last.x1, last.y1, max(last.z1, float(need([last.x1], [last.y1])[0])))
        travel(pos, end, retract=math.dist(pos[:2], end[:2]) > 2.0)
        out[-1] = Line("", replace(out[-1].move, f=last.f), modified=True)
        # the slicer's wipe back along its last ironing line, bent onto the slope, would dig the
        # flat's uphill edge in: raise it as Grip raises its moves; likewise what the slicer does
        # on the spot where it stopped (retract, layer change, lift: often under the next layer's
        # or feature's name), which would take the nozzle back down onto the slope it just ironed.
        # The first move anywhere else, a travel (no retraction on the way), ends it, and so does
        # the slicer's own end of print (not bent: its moves are the slicer's). Bambu Studio wipes
        # after its layer change, so the wipe can carry the next layer's number.
        def on_the_spot(ln: Line) -> bool:
            v = ln.move
            if v is None:
                return True
            if _prints(v) or not ln.modified:
                return False
            return v.xy_length == 0 or (is_ironing(ln) and v.e < 0)

        done = b + 1
        while done < len(lines) and on_the_spot(lines[done]):
            ln = lines[done]
            v = ln.move
            if _is_marker(ln):  # the slicer's closing bracket: the travel above closed Smooth's
                done += 1
                continue
            if v is not None:
                za, zb = need([v.x0, v.x1], [v.y0, v.y1]).tolist()
                if za > v.z0 + 1e-4 or zb > v.z1 + 1e-4:
                    ln = Line(ln.raw, replace(v, z0=max(v.z0, za), z1=max(v.z1, zb)), modified=True)
            out.append(ln)
            done += 1
    out.extend(lines[done:])
    info["length_mm"] = round(info["length_mm"], 1)
    info["time_s"] = round(info["time_s"], 1)
    info["slicer_time_s"] = round(info["slicer_time_s"], 1)
    info["cool_s"] = round(info["cool_s"], 1)
    return out, info
