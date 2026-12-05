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
between lines. The area is split by slope direction (8 directions, 22.5 deg apart) so domes are
ironed radially; within each direction the lines follow the area's mean fall line. Spacing,
flow, speed and pressing depth are settings.

Where the slope holds the nozzle off the surface (only the uphill edge of the flat touches), the
ironing plastic comes out above the surface. Going uphill nothing presses it afterwards (the
touching edge is ahead of the opening), and it sets as fine grains; going downhill, the touching
edge trails the opening and smooths it in. So on those slopes the plastic is all laid on the
downhill strokes (twice the flow), none on the uphill ones; the total stays the same.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
from scipy import ndimage

from ..io.gcode import Line, Move

IRONING_FEATURES = {"Ironing"}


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


def smooth_ironing(lines: list[Line], tip_radius: float, surface, cfg: SmoothSettings | None = None,
                   res: float = 0.1) -> tuple[list[Line], dict]:
    """Replace each run of the slicer's ironing with lines along the fall line over the same area.

    ``surface(x, y)`` is the curved top the layers follow (for the slope direction). Each run's
    replacement starts where the slicer's started and ends where it ended, so the program around
    it (retraction, wipe, the next layer) carries on as the slicer wrote it."""
    cfg = cfg or SmoothSettings()
    runs = ironing_runs(lines)
    info = {"runs": len(runs), "moves": 0, "length_mm": 0.0, "time_s": 0.0, "slicer_time_s": 0.0, "directions": 0}
    if not runs:
        return list(lines), info
    allm = [lines[i].move for a, b in runs for i in range(a, b + 1) if _prints(lines[i].move)]
    xs = [v for m in allm for v in (m.x0, m.x1)]
    ys = [v for m in allm for v in (m.y0, m.y1)]
    hts = _Heights(min(xs), min(ys), max(xs), max(ys), tip_radius, res)
    area = math.pi * (0.5 * cfg.filament_d) ** 2
    e_per_mm = cfg.flow * cfg.layer_h * cfg.spacing / area
    f_iron, f_travel = cfg.speed * 60.0, cfg.travel_speed * 60.0

    out: list[Line] = []
    done = 0
    for a, b in runs:
        for ln in lines[done:a]:
            out.append(ln)
            if _prints(ln.move) and not is_ironing(ln):
                m = ln.move
                hts.deposit([(m.x0, m.y0, m.z0, m.x1, m.y1, m.z1)])
        slicer = [lines[i].move for i in range(a, b + 1) if _prints(lines[i].move)]
        layer = lines[a].move.layer
        info["slicer_time_s"] += sum(m.length / max(m.f / 60.0, 1.0) for m in slicer)
        out.extend(ln for ln in lines[a:b + 1] if ln.move is None)  # comments, fan, progress …

        def need(px, py):
            px, py = np.asarray(px, float), np.asarray(py, float)
            z = np.maximum(hts.at(px, py), hts.under_flat(px, py) - cfg.press)
            return np.where(np.isfinite(z), z, np.asarray(surface(px, py), float))

        def move(p, q, e=0.0, f=f_iron):
            out.append(Line("", Move(p[0], p[1], p[2], q[0], q[1], q[2], e=e, f=f, feature="Ironing",
                                     layer=layer), modified=True))

        def travel(p, q, retract: bool):
            d = math.dist(p[:2], q[:2])
            n = max(2, int(math.ceil(d / 0.5)) + 1)
            tx, ty = np.linspace(p[0], q[0], n), np.linspace(p[1], q[1], n)
            zt = max(p[2], q[2], float(np.max(hts.under_flat(tx, ty)))) + cfg.hop
            if retract:
                move(p, p, e=-cfg.retract, f=1800.0)
            move(p, (p[0], p[1], zt), f=f_travel)
            move((p[0], p[1], zt), (q[0], q[1], zt), f=f_travel)
            move((q[0], q[1], zt), q, f=f_travel)
            if retract:
                move(q, q, e=cfg.retract, f=1800.0)
            info["time_s"] += d / cfg.travel_speed + 2 * (zt - min(p[2], q[2])) / 10.0

        mask, mx0, my0 = _area_mask(slicer, 0.05, 0.15)
        cls, angles = _directions(mask, mx0, my0, 0.05, surface)
        info["directions"] = max(info["directions"], len(angles))
        first = lines[a].move
        pos = (first.x0, first.y0, first.z0)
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
                pz = need(px, py)
                start = (float(px[0]), float(py[0]), float(pz[0]))
                gap = math.dist(pos[:2], start[:2])
                if prev_k is not None and abs(k - prev_k) <= 1 and gap <= 3 * cfg.spacing:
                    move(pos, start, e=e_per_mm * gap)  # turn to the next line, still ironing
                    info["time_s"] += gap / cfg.speed
                else:
                    travel(pos, start, retract=gap > 2.0)
                held_off = pz - np.where(np.isfinite(hts.at(px, py)), hts.at(px, py), pz) > 0.01
                for t in range(n):
                    p0 = (float(px[t]), float(py[t]), float(pz[t]))
                    p1 = (float(px[t + 1]), float(py[t + 1]), float(pz[t + 1]))
                    L = math.dist(p0[:2], p1[:2])
                    k_flow = 1.0
                    if held_off[t] and held_off[t + 1] and abs(p1[2] - p0[2]) > 0.02 * L:
                        k_flow = 2.0 if p1[2] < p0[2] else 0.0  # all of it on the downhill stroke
                    move(p0, p1, e=e_per_mm * L * k_flow)
                    info["length_mm"] += L
                    info["time_s"] += L / cfg.speed
                    info["moves"] += 1
                pos = (float(px[-1]), float(py[-1]), float(pz[-1]))
                prev_k = k
        # end where the slicer's ironing ended, so its next moves carry on from there
        last = lines[b].move
        end = (last.x1, last.y1, max(last.z1, float(need([last.x1], [last.y1])[0])))
        travel(pos, end, retract=math.dist(pos[:2], end[:2]) > 2.0)
        out[-1] = Line("", replace(out[-1].move, f=last.f), modified=True)
        # the slicer's wipe back along its last ironing line, bent onto the slope, would dig the
        # flat's uphill edge in: raise it as Grip raises its moves
        done = b + 1
        while done < len(lines) and (lines[done].move is None
                                     or (is_ironing(lines[done]) and not _prints(lines[done].move))):
            ln = lines[done]
            v = ln.move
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
    return out, info
