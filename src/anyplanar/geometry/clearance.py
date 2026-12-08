"""Toolhead clearance as grayscale morphology.

Model: the lower boundary of the toolhead, seen from below, is a *clearance map* ``C(dx, dy)``:
at horizontal offset ``(dx, dy)`` from the nozzle axis (machine frame, +X right, +Y rear), the
lowest toolhead point is ``C`` mm above the nozzle tip (``+inf`` where there is no toolhead).

Two operations follow directly from ``C``:

1. **Safe nozzle height** (collision check, travel planning). Given what is already printed,
   ``H(x, y)``, a nozzle tip at ``p`` must satisfy ``z >= max_d ( H(p + d) - C(d) )``:
   a grayscale *dilation* of ``H`` by the non-flat structuring element ``-C``.

2. **Printable envelope** (how much of a top surface can be printed conformally). The largest
   surface ``T <= S`` such that a nozzle following ``T`` never meets material from the same or
   previous layer: ``T(p + d) - T(p) <= C(d) + t`` for all p, d (``t``: one layer thickness of
   allowance, because previous-layer material sits ``t`` lower). Fixed point of iterated
   grayscale *erosion* ``T <- min(T, min_d T(q - d) + C(d) + t)``.

``C`` is a union of simple components, which makes both operations exact and cheap:

* the nozzle tip flat (C = 0) and cone (C grows with radius) -> a few small flat *disks*;
* body parts (sock, heater clip, duct outlets, housing...) -> axis-aligned *boxes* with a
  bottom height, handled with separable O(N) sliding-window max/min filters.

For a union, ``max_d (H(p+d) - min_k c_k(d)) = max_k max_{d in comp k} (H(p+d) - h_k)``, so each
component is one flat filter. Direction matters on a Bambu head (ducts left/right, open to the
front/back), which a radial "max angle" rule cannot express; rotating the part about Z to put
its rises where the head is open is therefore a real optimisation (see ``best_rotation``).

Two model types share this machinery: :class:`ClearanceProfile` (radially symmetric, ``c(r)``)
and :class:`ToolheadModel` (cone + boxes, loaded from data/toolheads/*.json).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

# components: ("disk", radius_cells, h)  or  ("rect", ix0, ix1, iy0, iy1, h)   (inclusive cell offsets)


def _disk(radius_cells: int) -> np.ndarray:
    y, x = np.mgrid[-radius_cells:radius_cells + 1, -radius_cells:radius_cells + 1]
    return (x * x + y * y) <= radius_cells * radius_cells + 1e-9


EXACT_DISK_MAX_CELLS = 12  # larger disks become a union of strips (separable, superset)


def _disk_as_strips(rc: int, h: float) -> list[tuple]:
    """Cover a disk of radius rc cells with horizontal rectangles (a superset -> conservative).
    ~16 strips keep the excess area at a few percent."""
    step = max(1, rc // 8)
    comps = []
    iy = -rc
    while iy <= rc:
        iy1 = min(iy + step - 1, rc)
        ymin = 0 if iy <= 0 <= iy1 else min(abs(iy), abs(iy1))
        hw = int(np.ceil(np.sqrt(max(rc * rc - ymin * ymin, 0))))
        comps.append(("rect", -hw, hw, iy, iy1, h))
        iy = iy1 + 1
    return comps


def _expand_large_disks(comps: list[tuple]) -> list[tuple]:
    out = []
    for c in comps:
        if c[0] == "disk" and c[1] > EXACT_DISK_MAX_CELLS:
            out += _disk_as_strips(c[1], c[2])
        else:
            out.append(c)
    return out


def _cone_disks(flat_r: float, cone_pts: list[tuple[float, float]], res: float, dz: float = 0.1):
    """Staircase of disks for a radial profile given as (r, h) points (h non-decreasing).
    Ring [r_k, r_{k+1}) gets the profile value at its *inner* edge -> conservative."""
    rs = np.array([p[0] for p in cone_pts])
    hs = np.array([p[1] for p in cone_pts])
    radii = np.arange(0.0, rs[-1] + res, res)
    comps: list[tuple] = []
    last_h = None
    for k in range(len(radii) - 1):
        h_in = 0.0 if radii[k] <= flat_r else float(np.interp(radii[k], rs, hs))
        if dz > 0:
            h_in = np.floor(h_in / dz + 1e-9) * dz  # quantise down: conservative, fewer filters
        rc = int(np.ceil(radii[k + 1] / res - 1e-9))
        if last_h is not None and abs(last_h - h_in) < 1e-12:
            comps[-1] = ("disk", rc, h_in)
        else:
            comps.append(("disk", rc, h_in))
        last_h = h_in
    return _expand_large_disks(comps)


@dataclass(frozen=True)
class ClearanceProfile:
    """Radially symmetric clearance ``c(r)`` from ``(r_mm, height_mm)`` points sorted by r.
    Beyond the last radius the toolhead imposes no constraint."""

    points: tuple[tuple[float, float], ...]

    def __post_init__(self):
        rs = [p[0] for p in self.points]
        hs = [p[1] for p in self.points]
        if rs != sorted(rs) or any(b < a for a, b in zip(hs, hs[1:])):
            raise ValueError("clearance profile must be sorted by r and non-decreasing in height")

    @property
    def r_max(self) -> float:
        return self.points[-1][0]

    def __call__(self, r):
        rs = np.array([p[0] for p in self.points])
        hs = np.array([p[1] for p in self.points])
        out = np.interp(r, rs, hs)
        return np.where(np.asarray(r) > self.r_max, np.inf, out)

    def flat_radius(self) -> float:
        r = 0.0
        for rr, hh in self.points:
            if hh <= 1e-9:
                r = rr
        return r

    def components(self, res: float) -> list[tuple]:
        return _cone_disks(self.flat_radius(), list(self.points), res, dz=0.0)


@dataclass(frozen=True)
class Box:
    name: str
    x0: float
    x1: float
    y0: float
    y1: float
    z: float  # bottom of the box above the nozzle tip


@dataclass(frozen=True)
class ToolheadModel:
    """Nozzle (flat + cone) plus axis-aligned body boxes, in the nozzle-tip frame, machine axes."""

    name: str
    tip_flat_radius: float
    cone: tuple[tuple[float, float], ...]  # (r, h) points of the nozzle cone, h non-decreasing
    boxes: tuple[Box, ...] = ()
    margin: float = 0.3  # subtracted from every body box height (sock, ducts, fan, housing ...)
    max_relevant_height: float = 20.0  # boxes higher than this never matter for relief this small
    meta: dict = field(default_factory=dict, compare=False, hash=False)
    # The nozzle cone is a precisely machined part, so it gets its own (default: no) margin. Its
    # near-tip contact with fresh material is governed by the layer allowance instead.
    cone_margin: float = 0.0

    @classmethod
    def load(cls, path: str | Path) -> "ToolheadModel":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        boxes = tuple(Box(b["name"], b["x"][0], b["x"][1], b["y"][0], b["y"][1], b["z"]) for b in d.get("boxes", []))
        return cls(d["id"], d["nozzle"]["tip_flat_radius_mm"], tuple(map(tuple, d["nozzle"]["cone_mm"])), boxes,
                   d.get("collision_margin_mm", 0.3), d.get("max_relevant_height_mm", 20.0), meta=d,
                   cone_margin=d.get("cone_margin_mm", 0.0))

    def _cone_with_margin(self) -> list[tuple[float, float]]:
        """The cone lowered by ``cone_margin`` (clamped at the tip height). Sampled densely first:
        subtracting the margin only at the profile's corner points and interpolating between
        them would put the lowered cone *above* C - margin wherever a corner gets clamped."""
        rs = np.array([p[0] for p in self.cone], float)
        hs = np.array([p[1] for p in self.cone], float)
        r = np.unique(np.concatenate([rs, np.arange(rs[0], rs[-1], 0.02)]))
        h = np.maximum(np.interp(r, rs, hs) - self.cone_margin, 0.0)
        h[r <= self.tip_flat_radius] = 0.0
        h = np.maximum.accumulate(h)  # non-decreasing
        return [(float(a), float(b)) for a, b in zip(r, h)]

    def clearance(self, dx, dy) -> np.ndarray:
        """Evaluate C(dx, dy) with the margin applied (for plots and tests)."""
        dx, dy = np.broadcast_arrays(np.asarray(dx, float), np.asarray(dy, float))
        r = np.hypot(dx, dy)
        cone = self._cone_with_margin()
        rs = np.array([p[0] for p in cone])
        hs = np.array([p[1] for p in cone])
        c = np.where(r <= rs[-1], np.interp(r, rs, hs), np.inf)
        c = np.where(r <= self.tip_flat_radius, 0.0, c)
        for b in self.boxes:
            inside = (dx >= b.x0) & (dx <= b.x1) & (dy >= b.y0) & (dy <= b.y1)
            c = np.where(inside, np.minimum(c, max(b.z - self.margin, 0.0)), c)
        return c

    def components(self, res: float) -> list[tuple]:
        cone, body = self.components_split(res)
        return cone + body

    def components_split(self, res: float) -> tuple[list[tuple], list[tuple]]:
        """(nozzle cone components, body box components) for the morphology filters."""
        cone = _cone_disks(self.tip_flat_radius, self._cone_with_margin(), res, dz=0.05)
        body = []
        for b in self.boxes:
            if b.z > self.max_relevant_height:
                continue
            body.append(("rect", int(np.floor(b.x0 / res)), int(np.ceil(b.x1 / res)),
                         int(np.floor(b.y0 / res)), int(np.ceil(b.y1 / res)), max(b.z - self.margin, 0.0)))
        return cone, body


# --- filters ---------------------------------------------------------------------------------
# Each filter takes the min (or max) of exactly the samples its plain definition takes (a sliding
# window, scipy's footprint filter over a disk; samples off the grid = cval), and a min or max
# doesn't round, so the results are bit for bit those of the plain filters. They are arranged to
# cost fewer passes over the grid:
#
# * a window [lo, hi] along one axis by *doubling*: the min over 2, 4, 8 ... neighbours, each from
#   two of the step before, then any window from two overlapping powers of two: log2(width) + 1
#   passes whatever its offset, and windows along the same axis share the steps;
# * a disk as one window per row (a digital disk's rows are runs centred on its axis), the rows'
#   windows shared by every disk of the nozzle cone.


def _sl(ndim: int, axis: int, s: slice) -> tuple:
    idx = [slice(None)] * ndim
    idx[axis] = s
    return tuple(idx)


def _range_filters(a: np.ndarray, windows: list[tuple[int, int]], axis: int, op: str,
                   cval: float, start: int = 0, n: int | None = None) -> list[np.ndarray]:
    """``out_k[i] = op(a[start+i+lo .. start+i+hi])`` along ``axis``, ``i`` in ``[0, n)`` (by
    default every position of ``a``), for each window ``(lo, hi)`` of ``windows`` (inclusive
    offsets; samples outside the array = cval), from one doubling table. Booleans stay booleans
    (max: or, min: and)."""
    f = np.minimum if op == "min" else np.maximum
    na, nd = a.shape[axis], a.ndim
    n = na - start if n is None else n
    glo, ghi = min(w[0] for w in windows), max(w[1] for w in windows)
    if any(hi < lo for lo, hi in windows):
        raise ValueError("empty window")
    size = n + ghi - glo  # P[j] = a[j + start + glo]
    shape = list(a.shape)
    shape[axis] = size
    P = np.full(shape, cval, dtype=bool if a.dtype == bool else float)
    s0 = start + glo
    j0, j1 = max(0, -s0), min(size, na - s0)
    if j1 > j0:
        P[_sl(nd, axis, slice(j0, j1))] = a[_sl(nd, axis, slice(j0 + s0, j1 + s0))]
    Q = np.empty_like(P)
    out: list = [None] * len(windows)
    s = 1  # P[j] = op(a[j+s0 .. j+s0+s-1]) for j <= size - s
    for k in sorted(range(len(windows)), key=lambda k: windows[k][1] - windows[k][0]):
        lo, hi = windows[k]
        K = 1 << ((hi - lo + 1).bit_length() - 1)  # the largest power of two in the window
        while s < K:
            m = size - 2 * s + 1
            f(P[_sl(nd, axis, slice(0, m))], P[_sl(nd, axis, slice(s, s + m))], out=Q[_sl(nd, axis, slice(0, m))])
            P, Q = Q, P
            s *= 2
        p0, p1 = lo - glo, hi - K + 1 - glo  # [lo, hi] = [lo, lo + K) and (hi - K, hi]
        first = P[_sl(nd, axis, slice(p0, p0 + n))]
        out[k] = first.copy() if p0 == p1 else f(first, P[_sl(nd, axis, slice(p1, p1 + n))])
    return out


def _window_1d(a: np.ndarray, lo: int, hi: int, axis: int, op: str, cval: float) -> np.ndarray:
    """out[i] = op(a[i+lo .. i+hi]) along ``axis``; out-of-range samples = cval."""
    if hi < lo:
        raise ValueError("empty window")
    if (hi - lo) % 2:  # an odd window, as when this was a centred filter (superset -> conservative)
        hi += 1
    return _range_filters(a, [(lo, hi)], axis, op, cval)[0]


def _disk_rows(rc: int) -> list[tuple[int, int]]:
    """``(dy, half width)`` of each row of ``_disk(rc)``."""
    return [(dy, math.isqrt(rc * rc - dy * dy)) for dy in range(-rc, rc + 1)]


def _disk_filters(a: np.ndarray, radii, op: str, cval: float):
    """Yield ``(rc, out)`` for each radius (ascending): ``out`` = op of ``a`` over ``_disk(rc)``
    around every cell, samples outside the array = cval (scipy's footprint filter, mode
    "constant"). ``out`` is reused for the next radius."""
    f = np.minimum if op == "min" else np.maximum
    ny, nx = a.shape
    radii = sorted({int(r) for r in radii})
    R = radii[-1]
    rows = {rc: _disk_rows(rc) for rc in radii}
    widths = sorted({hw for rc in radii for _, hw in rows[rc]})
    padded = np.full((ny + 2 * R, nx), cval, dtype=float)  # rows off the grid: cval
    padded[R:R + ny] = a
    along_x = dict(zip(widths, _range_filters(padded, [(-w, w) for w in widths], 1, op, cval)))
    out = np.empty((ny, nx))
    for rc in radii:
        for i, (dy, hw) in enumerate(rows[rc]):
            v = along_x[hw][R + dy:R + dy + ny]
            if i:
                f(out, v, out=out)
            else:
                out[...] = v
        yield rc, out


def _rect_window(comp: tuple, reflect: bool) -> tuple[tuple[int, int], tuple[int, int]]:
    """The x and y windows (inclusive offsets) a rect component's filter takes (odd, as
    ``_window_1d`` makes them)."""
    _, ix0, ix1, iy0, iy1, _h = comp
    if reflect:
        ix0, ix1, iy0, iy1 = -ix1, -ix0, -iy1, -iy0
    ix1 += (ix1 - ix0) % 2
    iy1 += (iy1 - iy0) % 2
    return (int(ix0), int(ix1)), (int(iy0), int(iy1))


def _component_filter(a: np.ndarray, comp: tuple, op: str, cval: float, reflect: bool) -> np.ndarray:
    if comp[0] == "disk":
        return next(_disk_filters(a, [comp[1]], op, cval))[1]
    (x0, x1), (y0, y1) = _rect_window(comp, reflect)
    out = _range_filters(a, [(x0, x1)], 1, op, cval)[0]
    return _range_filters(out, [(y0, y1)], 0, op, cval)[0]


# --- planning the components -------------------------------------------------------------------
# A component as the filters see it: ("disk", rc, h) or ("rect", (x0, x1), (y0, y1), h) with the
# windows it takes. A component another one covers (every offset of it is an offset of the other)
# at the same height or higher never decides a min or max, so it is left out; for the printable
# envelope, so is one that a chain of the tip flat's steps reaches no higher (below).


def _windows(comps: list[tuple], reflect: bool) -> list[tuple]:
    out = []
    for c in comps:
        if c[0] == "disk":
            out.append(("disk", int(c[1]), float(c[2])))
        else:
            xw, yw = _rect_window(c, reflect)
            out.append(("rect", xw, yw, float(c[-1])))
    return out


def _extent(c: tuple) -> tuple[tuple[int, int], tuple[int, int]]:
    if c[0] == "disk":
        return (-c[1], c[1]), (-c[1], c[1])
    return c[1], c[2]


def _within(a: tuple, b: tuple) -> bool:
    """Every offset of component ``a`` is an offset of ``b``."""
    (ax0, ax1), (ay0, ay1) = _extent(a)
    if b[0] == "rect":
        (bx0, bx1), (by0, by1) = b[1], b[2]
        return bx0 <= ax0 and ax1 <= bx1 and by0 <= ay0 and ay1 <= by1
    if a[0] == "disk":
        return a[1] <= b[1]
    return all(x * x + y * y <= b[1] * b[1] for x in (ax0, ax1) for y in (ay0, ay1))  # a disk is convex


def _undominated(items: list[tuple]) -> list[tuple]:
    def size(c):
        (x0, x1), (y0, y1) = _extent(c)
        return (x1 - x0 + 1) * (y1 - y0 + 1)

    kept: list[tuple] = []
    for c in sorted(items, key=lambda c: (c[-1], -size(c))):  # lowest first, the larger of equals
        if not any(_within(c, k) for k in kept):
            kept.append(c)
    return kept


def _l1_reach(c: tuple) -> int:
    """The largest |dx| + |dy| among the component's offsets."""
    if c[0] == "disk":
        return max(abs(dy) + hw for dy, hw in _disk_rows(c[1]))
    (x0, x1), (y0, y1) = c[1], c[2]
    return max(abs(x0), abs(x1)) + max(abs(y0), abs(y1))


def _envelope_plan(head, res: float, allowance: float) -> tuple[tuple | None, list[tuple]]:
    """``(base, others)``: the components the printable envelope's fixpoint needs.

    ``base`` is the tip's flat when it is a disk of radius 1 or 2 cells: a diamond, |dx| + |dy|
    <= r (every cell within 0.5 mm on the 0.25 mm grid). Its steps chain: n of them reach every
    offset with |dx| + |dy| <= n r, and the envelope rises at most n (h + t) there. A component
    whose every offset such a chain reaches as low (the cone beyond the flat, the heater clip, the
    hotend fan ...) adds nothing to the fixpoint and is left out: every other constraint the
    envelope satisfies implies it. The chain's cells lie between the two ends of the step, so it
    stays on the grid. Results are unchanged; ``base`` is applied on its own until it settles (it
    is cheap, and only it moves in small steps), then the others."""
    items = _undominated(_windows(head.components(res), reflect=True))
    flats = [c for c in items if c[0] == "disk" and c[1] in (1, 2)]
    if not flats:
        return None, items
    base = min(flats, key=lambda c: (c[2], -c[1]))
    step = base[2] + allowance
    others = [c for c in items
              if c is not base and -(-_l1_reach(c) // base[1]) * step > c[-1] + allowance + 1e-9]
    return base, others


def _by_y_window(rects: list[tuple]) -> dict:
    groups: dict = {}
    for c in rects:
        groups.setdefault(c[2], []).append(c)
    return groups


# --- the envelope's passes, over the tiles that can still move --------------------------------
# A pass of a component lowers a cell only if a cell it reads has dropped since the component's
# last pass over it: everywhere else ``min(T, erode(T) + h + t)`` gives back T. So each pass is
# made over the tiles near those that changed since (the tip flat's passes, which settle slowly
# along a thin front, gather just those tiles), and leaves T bit for bit as a pass over the whole
# grid would: the same passes, in the same order, stopping at the same pass.

_RELAX_TILE_MM = 4.0  # a tile's side


def _tile_any(ch: np.ndarray, B: int) -> np.ndarray:
    """Per tile of B x B cells (the block starting on a tile corner): any set."""
    h, w = ch.shape
    th, tw = -(-h // B), -(-w // B)
    if h != th * B or w != tw * B:
        pad = np.zeros((th * B, tw * B), bool)
        pad[:h, :w] = ch
        ch = pad
    return ch.reshape(th, B, tw * B).any(axis=1).reshape(th, tw, B).any(axis=2)


class _Relax:
    """``T <- min(T, erode_c(T) + h_c + allowance)``, a pass at a time: the tip flat (``base``)
    until no cell of the part moves, then the rest of the head (``others``: its disks together,
    then the rects sharing a y window, each group from T as the one before left it), until a pass
    of the rest moves no cell of the part; only over the tiles a pass can change."""

    def __init__(self, base: tuple | None, others: list[tuple], allowance: float, res: float):
        self.a = float(allowance)
        self.B = max(4, min(32, round(_RELAX_TILE_MM / res)))  # cells per side of a tile
        self.base = base
        self.r = int(base[1]) if base is not None else 0
        self.groups: list[tuple] = []  # (kind, items, reach: the offsets a cell reads, lowest h)
        disks = [c for c in others if c[0] == "disk"]
        if disks:
            R = max(c[1] for c in disks)
            self.groups.append(("disk", disks, ((-R, R), (-R, R)), min(c[2] for c in disks)))
        for yw, group in _by_y_window([c for c in others if c[0] == "rect"]).items():
            byh: dict = {}
            for c in group:  # the same height: the min over their windows, then + h (fl is monotone)
                byh.setdefault(c[3], []).append(c[1])
            xs = [w for ws in byh.values() for w in ws]
            self.groups.append(("rect", (yw, list(byh.items())), (yw, (min(w[0] for w in xs), max(w[1] for w in xs))),
                                min(byh)))

    def _spread(self, D: np.ndarray, reach) -> np.ndarray:
        """The tiles holding a cell that reads (``reach``) a cell of a tile of ``D``."""
        B = self.B
        (y0, y1), (x0, x1) = reach
        out = _range_filters(D, [(y0 // B, (B - 1 + y1) // B)], 0, "max", False)[0]
        return _range_filters(out, [(x0 // B, (B - 1 + x1) // B)], 1, "max", False)[0]

    def _new(self, kind: str, items, r0: int, r1: int, c0: int, c1: int) -> np.ndarray:
        """The group's ``min_c(erode_c(T) + h_c + allowance)`` over cells [r0, r1) x [c0, c1)."""
        T, a = self.T, self.a
        ny, nx = T.shape
        M = None
        if kind == "disk":
            R = max(c[1] for c in items)
            ra, rb, ca, cb = max(r0 - R, 0), min(r1 + R, ny), max(c0 - R, 0), min(c1 + R, nx)
            rows = {rc: _disk_rows(rc) for rc in sorted({c[1] for c in items})}
            widths = sorted({hw for rr in rows.values() for _, hw in rr})
            along = dict(zip(widths, _range_filters(T[ra:rb, ca:cb], [(-w, w) for w in widths], 1, "min", np.inf,
                                                    start=c0 - ca, n=c1 - c0)))
            for rc, rr in rows.items():
                m = np.full((r1 - r0, c1 - c0), np.inf)
                for dy, hw in rr:
                    i0, i1 = max(0, ra - r0 - dy), min(r1 - r0, rb - r0 - dy)
                    if i1 > i0:
                        np.minimum(m[i0:i1], along[hw][r0 + i0 + dy - ra:r0 + i1 + dy - ra], out=m[i0:i1])
                for c in items:
                    if c[1] == rc:
                        cand = m + c[2] + a
                        M = cand if M is None else np.minimum(M, cand, out=M)
            return M
        (y0, y1), byh = items
        x0, x1 = min(w[0] for _, ws in byh for w in ws), max(w[1] for _, ws in byh for w in ws)
        ra, rb, ca, cb = max(r0 + y0, 0), min(r1 + y1, ny), max(c0 + x0, 0), min(c1 + x1, nx)
        along_y = _range_filters(T[ra:rb, ca:cb], [(y0, y1)], 0, "min", np.inf, start=r0 - ra, n=r1 - r0)[0]
        outs = iter(_range_filters(along_y, [w for _, ws in byh for w in ws], 1, "min", np.inf,
                                   start=c0 - ca, n=c1 - c0))
        for h, ws in byh:
            m = next(outs)
            for _ in ws[1:]:
                np.minimum(m, next(outs), out=m)
            m += h
            m += a
            M = m if M is None else np.minimum(M, m, out=M)
        return M

    def _apply(self, M: np.ndarray, r0: int, r1: int, c0: int, c1: int) -> tuple[np.ndarray, bool]:
        """T <- min(T, M) over the block: (the cells that dropped, a cell of the part did)."""
        old = self.T[r0:r1, c0:c1]
        ch = M < old
        part = self.tol == 0 and bool(np.any(ch & self.valid[r0:r1, c0:c1]))
        np.minimum(old, M, out=old)
        return ch, part

    def _block(self, kind: str, items, ta: int, tb: int, ua: int, ub: int, changed: np.ndarray) -> bool:
        """A group's pass over tiles [ta, tb) x [ua, ub); marks the tiles that changed."""
        B = self.B
        ny, nx = self.T.shape
        r0, r1, c0, c1 = ta * B, min(tb * B, ny), ua * B, min(ub * B, nx)
        ch, part = self._apply(self._new(kind, items, r0, r1, c0, c1), r0, r1, c0, c1)
        tiles = _tile_any(ch, B)
        changed[ta:ta + tiles.shape[0], ua:ua + tiles.shape[1]] |= tiles
        return part

    def _gather(self, tgt: np.ndarray, changed: np.ndarray) -> bool:
        """The tip flat's pass over the tiles of ``tgt`` alone, each with the cells around it it reads."""
        B, r, (_, rc, h) = self.B, self.r, self.base
        ti, tj = np.nonzero(tgt)
        P = self.P
        patches = sliding_window_view(self.Tp[P - r:, P - r:], (B + 2 * r, B + 2 * r))[::B, ::B][ti, tj]
        rows = _disk_rows(rc)
        widths = sorted({hw for _, hw in rows})
        along = dict(zip(widths, _range_filters(patches, [(-w, w) for w in widths], 2, "min", np.inf, start=r, n=B)))
        m = None
        for dy, hw in rows:
            v = along[hw][:, r + dy:r + dy + B]
            m = v.copy() if m is None else np.minimum(m, v, out=m)
        cand = m + h + self.a
        if self.ragged:  # cells past the grid's last row or column stay off it
            np.maximum(cand, self.off4[ti, :, tj, :], out=cand)
        old = patches[:, r:r + B, r:r + B]
        ch = cand < old
        moved = ch.any(axis=(1, 2))
        part = False
        if moved.any():
            ti, tj, ch = ti[moved], tj[moved], ch[moved]
            self.T4[ti, :, tj, :] = np.minimum(old[moved], cand[moved])
            changed[ti, tj] = True
            part = self.tol == 0 and bool(np.any(ch & self.valid4[ti, :, tj, :]))
        return part

    def _tiles(self, f, ta: int, tb: int, ua: int, ub: int) -> np.ndarray:
        """``f`` (np.minimum or np.maximum) over each tile of [ta, tb) x [ua, ub) (off the grid: inf)."""
        B = self.B
        blk = self.Tp[self.P + ta * B:self.P + tb * B, self.P + ua * B:self.P + ub * B]
        return f.reduce(f.reduce(blk.reshape(tb - ta, B, -1), axis=1).reshape(tb - ta, ub - ua, B), axis=2)

    def _pass(self, D: np.ndarray, base: bool) -> tuple[np.ndarray, bool]:
        """One pass (of the tip flat, or of the rest of the head) over the tiles near those of
        ``D`` (the ones changed since the last such pass; cleared): (changed tiles, a cell of the
        part moved, by more than ``tol``).

        A group of the rest only visits the tiles it might lower: for a tile, the lowest cell it
        reads (the lowest of the tiles it reaches into) + its lowest h + t, against the tile's
        highest cell (fl(x + h) is monotone, so no cell of a tile left out would move)."""
        B = self.B
        nty, ntx = D.shape
        changed = np.zeros(D.shape, bool)
        before = self.T.copy() if self.tol > 0 else None
        run = D.copy()
        D[...] = False
        part = False
        if base:
            groups = [("disk", [self.base], ((-self.r, self.r), (-self.r, self.r)), None)]
        else:
            groups = self.groups
            lo, hi = self._tiles(np.minimum, 0, nty, 0, ntx), self._tiles(np.maximum, 0, nty, 0, ntx)
        for kind, items, reach, hmin in groups:
            tgt = self._spread(run, reach)
            if hmin is not None:
                (y0, y1), (x0, x1) = reach
                L = _range_filters(lo, [(y0 // B, (B - 1 + y1) // B)], 0, "min", np.inf)[0]
                L = _range_filters(L, [(x0 // B, (B - 1 + x1) // B)], 1, "min", np.inf)[0]
                tgt &= L + hmin + self.a < hi
            rows, cols = np.flatnonzero(tgt.any(axis=1)), np.flatnonzero(tgt.any(axis=0))
            if not len(rows):
                continue
            ta, tb, ua, ub = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
            if base and np.count_nonzero(tgt) * (B + 2 * self.r) ** 2 * 1.5 < (tb - ta) * (ub - ua) * B * B:
                part |= self._gather(tgt, changed)
            else:
                part |= self._block(kind, items, ta, tb, ua, ub, changed)
                if hmin is not None:  # what the next group's bound sees
                    lo[ta:tb, ua:ub] = self._tiles(np.minimum, ta, tb, ua, ub)
                    hi[ta:tb, ua:ub] = self._tiles(np.maximum, ta, tb, ua, ub)
            run |= changed  # the next group reads what this one left
        if before is not None:
            drop = np.subtract(before, self.T, out=before, where=self.v)
            part = bool(self.v.any() and np.max(drop, where=self.v, initial=0.0) > self.tol)
        return changed, part

    def run(self, T0: np.ndarray, valid: np.ndarray, max_iter: int, tol: float) -> np.ndarray:
        B = self.B
        ny, nx = T0.shape
        nty, ntx = -(-ny // B), -(-nx // B)
        P = self.P = max(self.r, 1)
        self.Tp = np.full((nty * B + 2 * P, ntx * B + 2 * P), np.inf)  # inf: off the grid
        self.T = self.Tp[P:P + ny, P:P + nx]
        self.T[...] = T0
        self.T4 = self.Tp[P:P + nty * B, P:P + ntx * B].reshape(nty, B, ntx, B)
        self.tol, self.v = float(tol), valid
        self.ragged = ny % B or nx % B
        vt = np.zeros((nty * B, ntx * B), bool)
        vt[:ny, :nx] = valid
        self.valid, self.valid4 = vt[:ny, :nx], vt.reshape(nty, B, ntx, B)
        if self.ragged:
            off = np.full((nty * B, ntx * B), np.inf)
            off[:ny, :nx] = -np.inf
            self.off4 = off.reshape(nty, B, ntx, B)
        Db, Do = np.ones((nty, ntx), bool), np.ones((nty, ntx), bool)
        for _ in range(max_iter):
            if self.base is not None:
                for _ in range(max_iter):
                    if not Db.any():
                        break
                    ch, part = self._pass(Db, True)
                    Db |= ch
                    Do |= ch
                    if not part:
                        break
            if not self.groups or not Do.any():
                break
            ch, part = self._pass(Do, False)
            Db |= ch
            Do |= ch
            if not part:
                break
        return self.T


def _dilate(H: np.ndarray, items: list[tuple], cval: float) -> np.ndarray:
    """``max`` over the components of (max of H over the component's offsets - its height)."""
    out = np.full(H.shape, -np.inf)
    disks = [c for c in items if c[0] == "disk"]
    if disks:
        for rc, m in _disk_filters(H, [c[1] for c in disks], "max", cval):
            for c in disks:
                if c[1] == rc:
                    np.maximum(out, m - c[2], out=out)
    for yw, group in _by_y_window([c for c in items if c[0] == "rect"]).items():
        along_y = _range_filters(H, [yw], 0, "max", cval)[0]
        for c, m in zip(group, _range_filters(along_y, [c[1] for c in group], 1, "max", cval)):
            np.maximum(out, m - c[3], out=out)
    return out


def safe_nozzle_z(printed: np.ndarray, res: float, head, bed_z: float = 0.0) -> np.ndarray:
    """Minimum collision-free nozzle-tip Z per cell given printed heights (NaN = empty).
    Arrays are indexed [iy, ix] with +x = machine X, +y = machine Y."""
    H = np.where(np.isnan(printed), bed_z, printed)
    return _dilate(H, _undominated(_windows(head.components(res), reflect=False)), bed_z)


# --- the head over a layer being printed (layers.field.plan_clearance) --------------------------
# Following a plan layer by layer means a dilation of what is printed per layer, over the cells
# the layer adds to, and only its largest value counts, and only once it beats the layers before.
# So each component is first bounded per tile of cells: the highest printed cell of the tiles its
# offsets reach, minus its height, minus the lowest tip on the tile. Most of the head, on most of
# a layer, can't come within the worst so far, and is left out; the rest is computed exactly, on
# the tiles it might, and every value that could decide the result is the one the plain filter
# gives, bit for bit.

_TILE = 4  # cells per side of a tile


def _grab(a: np.ndarray, r0: int, r1: int, c0: int, c1: int) -> np.ndarray:
    """``a[r0:r1, c0:c1]``, 0 where that is off ``a`` (a view when all of it is on ``a``)."""
    ny, nx = a.shape
    if r0 >= 0 and c0 >= 0 and r1 <= ny and c1 <= nx:
        return a[r0:r1, c0:c1]
    out = np.zeros((r1 - r0, c1 - c0))
    a0, a1, b0, b1 = max(r0, 0), min(r1, ny), max(c0, 0), min(c1, nx)
    if a1 > a0 and b1 > b0:
        out[a0 - r0:a1 - r0, b0 - c0:b1 - c0] = a[a0:a1, b0:b1]
    return out


def _box_maxes(a: np.ndarray, rows: tuple[int, int], cols: tuple[int, int], yw: tuple[int, int],
               xws: list[tuple[int, int]]) -> list[np.ndarray]:
    """For each x window of ``xws``: the max of ``a`` (0 off it) over ``[r + yw] x [c + xw]`` for
    the cells ``r in [rows)``, ``c in [cols)``."""
    (r0, r1), (c0, c1) = rows, cols
    lo, hi = min(w[0] for w in xws), max(w[1] for w in xws)
    e = _grab(a, r0 + yw[0], r1 + yw[1], c0 + lo, c1 + hi)
    e = _range_filters(e, [(0, yw[1] - yw[0])], 0, "max", 0.0)[0][:r1 - r0]
    return [m[:, :c1 - c0] for m in _range_filters(e, [(x0 - lo, x1 - lo) for x0, x1 in xws], 1, "max", 0.0)]


def _row_runs(terms: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    """``(dy, x0, x1)`` runs of a set of offsets given as runs, overlapping ones joined."""
    out = []
    for dy in sorted({t[0] for t in terms}):
        runs = sorted((t[1], t[2]) for t in terms if t[0] == dy)
        a, b = runs[0]
        for x0, x1 in runs[1:]:
            if x0 <= b + 1:
                b = max(b, x1)
            else:
                out.append((dy, a, b))
                a, b = x0, x1
        out.append((dy, a, b))
    return out


class LayerReach:
    """How far the print head would reach into what is printed, with its tip on the cells of a
    layer: per cell, max over the head's components of (max of ``H`` over the component's offsets
    - its height - allowance) - the tip's height, ``H`` being everything printed so far (0 where
    nothing is). It is the dilation of :func:`safe_nozzle_z` taken per layer, for
    :func:`anyplanar.layers.field.plan_clearance`.

    ``H`` lives in :attr:`H` (the grid; set it, then :meth:`refresh` the cells changed). Components
    are pruned as for safe_nozzle_z; disks and the one-row strips of larger disks become shapes of
    runs, one per height (offsets of one height act as one component), the boxes stay separable.
    A rect whose odd-widened window reaches past its offsets (none of the P1S head's) is taken as
    plan_clearance always took it: over the layer's box widened by its offsets."""

    def __init__(self, head, res: float, allowance: float, shape: tuple[int, int]):
        B = _TILE
        self.allowance = float(allowance)
        self.ny, self.nx = ny, nx = shape
        self.plain = []
        items = []
        for c in head.components(res):
            if c[0] == "rect":
                (x0, x1), (y0, y1) = _rect_window(c, False)
                if x1 > max(abs(c[1]), abs(c[2])) or y1 > max(abs(c[3]), abs(c[4])):
                    self.plain.append(c)
                    continue
            items.append(c)
        runs: dict = {}
        self.boxes = []
        for c in _undominated(_windows(items, reflect=False)):
            if c[0] == "disk":
                runs.setdefault(c[2], []).extend((dy, -hw, hw) for dy, hw in _disk_rows(c[1]))
            elif c[2][0] == c[2][1]:
                runs.setdefault(c[3], []).append((c[2][0], c[1][0], c[1][1]))
            else:
                self.boxes.append(c)
        self.shapes = []
        for h, terms in sorted(runs.items()):
            terms = _row_runs(terms)
            ext = (min(t[0] for t in terms), max(t[0] for t in terms),
                   min(t[1] for t in terms), max(t[2] for t in terms))
            self.shapes.append((h, terms, ext))
        reach = max([max(abs(e) for e in s[2]) for s in self.shapes], default=0)
        self.pad = P = min(reach, 32) + B  # shapes that reach further are never gathered per tile
        self.nty, self.ntx = -(-ny // B), -(-nx // B)
        self._Hp = np.zeros((self.nty * B + 2 * P, self.ntx * B + 2 * P))
        self.H = self._Hp[P:P + ny, P:P + nx]
        self.Hb = np.zeros((self.nty, self.ntx))  # max of H over each tile (0 off the grid)

    def refresh(self, r0: int = 0, r1: int | None = None, c0: int = 0, c1: int | None = None) -> None:
        """Bring the tiles' maxima up to date after the cells ``[r0, r1) x [c0, c1)`` changed."""
        B, P = _TILE, self.pad
        r1 = self.ny if r1 is None else r1
        c1 = self.nx if c1 is None else c1
        if r1 <= r0 or c1 <= c0:
            return
        t0, t1, u0, u1 = r0 // B, -(-r1 // B), c0 // B, -(-c1 // B)
        blk = self._Hp[P + t0 * B:P + t1 * B, P + u0 * B:P + u1 * B]
        self.Hb[t0:t1, u0:u1] = blk.reshape(t1 - t0, B, -1).max(axis=1).reshape(t1 - t0, u1 - u0, B).max(axis=2)

    @staticmethod
    def _tiles_of(w: tuple[int, int]) -> tuple[int, int]:
        """The tile offsets that the offsets ``w`` reach from the cells of a tile."""
        return w[0] // _TILE, (w[1] + _TILE - 1) // _TILE

    def worst(self, zr: np.ndarray, act: np.ndarray, r0: int, r1: int, c0: int, c1: int,
              worst: float):
        """The largest value over the cells ``act`` of the box ``[r0, r1] x [c0, c1]`` (``act``: the
        box's cells the layer adds to; ``zr``: the tip's height, the grid), with the first cell
        (row-major) it is reached at: ``(value, row, col)`` if it is larger than ``worst``, else
        None. As plan_clearance's plain per-layer dilation, but leaving out what can't beat
        ``worst``."""
        B, a = _TILE, self.allowance
        tr0, tr1, tc0, tc1 = r0 // B, r1 // B, c0 // B, c1 // B
        nty, ntx = tr1 - tr0 + 1, tc1 - tc0 + 1
        R0, C0 = tr0 * B, tc0 * B
        zbox = zr[r0:r1 + 1, c0:c1 + 1]
        Z = np.full((nty * B, ntx * B), np.inf)
        Z[r0 - R0:r1 - R0 + 1, c0 - C0:c1 - C0 + 1] = np.where(act, zbox, np.inf)
        Zb = Z.reshape(nty, B, -1).min(axis=1).reshape(nty, ntx, B).min(axis=2)  # lowest tip on each tile
        need = np.full((nty * B, ntx * B), -np.inf)
        trows, tcols = (tr0, tr1 + 1), (tc0, tc1 + 1)
        bounds: dict = {}

        def survivors(yw, xw, h):
            tw = (self._tiles_of(yw), self._tiles_of(xw))
            if tw not in bounds:
                bounds[tw] = _box_maxes(self.Hb, trows, tcols, tw[0], [tw[1]])[0]
            return (bounds[tw] - h - a - Zb) > worst

        def put(rows, cols, m):  # need over cells [rows) x [cols) (grid coordinates)
            sub = need[rows[0] - R0:rows[1] - R0, cols[0] - C0:cols[1] - C0]
            np.maximum(sub, m, out=sub)

        # shapes of runs: per tile where few tiles need them, else over the box the tiles span
        whole = []
        for h, terms, (dy0, dy1, x0, x1) in self.shapes:
            s = survivors((dy0, dy1), (x0, x1), h)
            n = int(np.count_nonzero(s))
            if not n:
                continue
            ta, tb = np.flatnonzero(s.any(axis=1))[[0, -1]]
            ua, ub = np.flatnonzero(s.any(axis=0))[[0, -1]]
            area = ((tb - ta + 1) * B + dy1 - dy0) * ((ub - ua + 1) * B + x1 - x0)
            patch = (B + dy1 - dy0) * (B + x1 - x0)
            if max(-dy0, dy1, -x0, x1) + B <= self.pad and n * patch * 3 < area:
                self._per_tile(need, tr0, tc0, h, terms, (dy0, dy1, x0, x1), np.nonzero(s))
            else:
                whole.append((h, terms, ((tr0 + ta) * B, (tr0 + tb + 1) * B), ((tc0 + ua) * B, (tc0 + ub + 1) * B)))
        if whole:
            rows = (min(w[2][0] for w in whole), max(w[2][1] for w in whole))
            cols = (min(w[3][0] for w in whole), max(w[3][1] for w in whole))
            dy0 = min(t[0] for w in whole for t in w[1])
            dy1 = max(t[0] for w in whole for t in w[1])
            x0 = min(t[1] for w in whole for t in w[1])
            x1 = max(t[2] for w in whole for t in w[1])
            e = _grab(self.H, rows[0] + dy0, rows[1] + dy1, cols[0] + x0, cols[1] + x1)
            runs = sorted({(t[1], t[2]) for w in whole for t in w[1]})
            along = dict(zip(runs, _range_filters(e, [(u - x0, v - x0) for u, v in runs], 1, "max", 0.0)))
            for h, terms, rr, cc in whole:
                m = None
                for dy, u, v in terms:
                    q = along[(u, v)][rr[0] - rows[0] + dy - dy0:rr[1] - rows[0] + dy - dy0,
                                      cc[0] - cols[0]:cc[1] - cols[0]]
                    m = q.copy() if m is None else np.maximum(m, q, out=m)
                put(rr, cc, m - h - a)
        # boxes: separable, over the box the tiles that need them span (shared per y window)
        groups: dict = {}
        for _, xw, yw, h in self.boxes:
            s = survivors(yw, xw, h)
            if s.any():
                ta, tb = np.flatnonzero(s.any(axis=1))[[0, -1]]
                ua, ub = np.flatnonzero(s.any(axis=0))[[0, -1]]
                groups.setdefault(yw, []).append((xw, h, (tr0 + ta) * B, (tr0 + tb + 1) * B,
                                                   (tc0 + ua) * B, (tc0 + ub + 1) * B))
        for yw, g in groups.items():
            rows = (min(t[2] for t in g), max(t[3] for t in g))
            cols = (min(t[4] for t in g), max(t[5] for t in g))
            for (xw, h, ra, rb, ca, cb), m in zip(g, _box_maxes(self.H, rows, cols, yw, [t[0] for t in g])):
                put((ra, rb), (ca, cb), m[ra - rows[0]:rb - rows[0], ca - cols[0]:cb - cols[0]] - h - a)
        # what plan_clearance always did, for components that don't fit the above
        for comp in self.plain:
            px, py = max(abs(comp[1]), abs(comp[2])), max(abs(comp[3]), abs(comp[4]))
            a0, a1 = max(r0 - py, 0), min(r1 + py, self.ny - 1)
            b0, b1 = max(c0 - px, 0), min(c1 + px, self.nx - 1)
            m = _component_filter(self.H[a0:a1 + 1, b0:b1 + 1], comp, "max", 0.0, reflect=False)
            put((r0, r1 + 1), (c0, c1 + 1), m[r0 - a0:r1 - a0 + 1, c0 - b0:c1 - b0 + 1] - comp[-1] - a)
        v = np.where(act, need[r0 - R0:r1 - R0 + 1, c0 - C0:c1 - C0 + 1] - zbox, -np.inf)
        i = int(np.argmax(v))
        if v.flat[i] > worst:
            ri, ci = np.unravel_index(i, v.shape)
            return float(v.flat[i]), r0 + int(ri), c0 + int(ci)
        return None

    def _per_tile(self, need, tr0, tc0, h, terms, ext, tiles) -> None:
        """A shape of runs on the tiles ``tiles`` (offsets from tile ``(tr0, tc0)``) alone, from
        patches of H around them."""
        B, P = _TILE, self.pad
        dy0, dy1, x0, x1 = ext
        tr, tc = tiles[0] + tr0, tiles[1] + tc0
        rr = (tr * B + P)[:, None] + np.arange(dy0, B + dy1)
        cc = (tc * B + P)[:, None] + np.arange(x0, B + x1)
        patches = self._Hp[rr[:, :, None], cc[:, None, :]]
        runs = sorted({(t[1], t[2]) for t in terms})
        along = dict(zip(runs, _range_filters(patches, [(u - x0, v - x0) for u, v in runs], 2, "max", 0.0)))
        m = None
        for dy, u, v in terms:
            q = along[(u, v)][:, dy - dy0:dy - dy0 + B, :B]
            m = q.copy() if m is None else np.maximum(m, q, out=m)
        n4 = need.reshape(need.shape[0] // B, B, need.shape[1] // B, B)
        sub = n4[tiles[0], :, tiles[1], :]
        n4[tiles[0], :, tiles[1], :] = np.maximum(sub, m - h - self.allowance)


def printable_envelope(surface: np.ndarray, res: float, head, layer_allowance: float = 0.0,
                       max_iter: int = 200, tol: float = 0.0) -> np.ndarray:
    """Largest T <= S with T(p+d) - T(p) <= C(d) + layer_allowance everywhere (NaN = no part).

    The fixpoint of ``T <- min(T, erode(T) + t)``: the tip flat's steps until they settle, then
    the rest of the head, until no cell of the part drops by more than ``tol`` (by default until
    nothing moves at all; see :func:`_envelope_plan` and :class:`_Relax`)."""
    valid = ~np.isnan(surface)
    base, others = _envelope_plan(head, res, layer_allowance)
    T = _Relax(base, others, layer_allowance, res).run(np.where(valid, surface, np.inf), valid, max_iter, tol)
    return np.where(valid, T, np.nan)


def max_slope_from_flat(head, layer_thickness: float) -> float:
    """Slope (deg) above which the nozzle tip flat plows into the previous layer."""
    rf = head.tip_flat_radius if isinstance(head, ToolheadModel) else head.flat_radius()
    return 90.0 if rf <= 0 else float(np.degrees(np.arctan(layer_thickness / rf)))


def clamped_volume(surface: np.ndarray, res: float, head, layer_allowance: float) -> float:
    """mm^3 of material above the printable envelope (what cannot be printed conformally)."""
    T = printable_envelope(surface, res, head, layer_allowance)
    return float(np.nansum(surface - T) * res * res)


def best_rotation(surface_fn, head, res: float, angles_deg, layer_allowance: float = 0.2):
    """Try part rotations about Z; return [(angle, clamped_volume)] sorted best-first.

    ``surface_fn(angle_deg) -> 2D height field`` must return the part's upper envelope
    rasterised after rotating the part by ``angle_deg`` about Z (the head is fixed to the
    machine axes, so rotating the part changes which rises face the ducts)."""
    scores = [(float(a), clamped_volume(surface_fn(a), res, head, layer_allowance)) for a in angles_deg]
    return sorted(scores, key=lambda t: t[1])
