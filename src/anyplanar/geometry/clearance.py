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
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.ndimage import maximum_filter, maximum_filter1d, minimum_filter, minimum_filter1d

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


def _window_1d(a: np.ndarray, lo: int, hi: int, axis: int, op: str, cval: float) -> np.ndarray:
    """out[i] = op(a[i+lo .. i+hi]) along ``axis``; out-of-range samples = cval."""
    if hi < lo:
        raise ValueError("empty window")
    if (hi - lo) % 2:  # make the window odd so it has a centre (superset -> conservative)
        hi += 1
    w = hi - lo + 1
    m = (lo + hi) // 2
    pad = abs(m) + w // 2 + 1
    pw = [(0, 0)] * a.ndim
    pw[axis] = (pad, pad)
    ap = np.pad(a, pw, mode="constant", constant_values=cval)
    f = maximum_filter1d if op == "max" else minimum_filter1d
    cp = f(ap, size=w, axis=axis, mode="constant", cval=cval)
    idx = np.arange(a.shape[axis]) + m + pad
    return np.take(cp, idx, axis=axis)


def _component_filter(a: np.ndarray, comp: tuple, op: str, cval: float, reflect: bool) -> np.ndarray:
    if comp[0] == "disk":
        f = maximum_filter if op == "max" else minimum_filter
        return f(a, footprint=_disk(comp[1]), mode="constant", cval=cval)
    _, ix0, ix1, iy0, iy1, _h = comp
    if reflect:
        ix0, ix1, iy0, iy1 = -ix1, -ix0, -iy1, -iy0
    out = _window_1d(a, ix0, ix1, axis=1, op=op, cval=cval)
    return _window_1d(out, iy0, iy1, axis=0, op=op, cval=cval)


def safe_nozzle_z(printed: np.ndarray, res: float, head, bed_z: float = 0.0) -> np.ndarray:
    """Minimum collision-free nozzle-tip Z per cell given printed heights (NaN = empty).
    Arrays are indexed [iy, ix] with +x = machine X, +y = machine Y."""
    H = np.where(np.isnan(printed), bed_z, printed)
    out = np.full(H.shape, -np.inf)
    for comp in head.components(res):
        np.maximum(out, _component_filter(H, comp, "max", bed_z, reflect=False) - comp[-1], out=out)
    return out


def printable_envelope(surface: np.ndarray, res: float, head, layer_allowance: float = 0.0,
                       max_iter: int = 200, tol: float = 1e-6) -> np.ndarray:
    """Largest T <= S with T(p+d) - T(p) <= C(d) + layer_allowance everywhere (NaN = no part)."""
    valid = ~np.isnan(surface)
    T = np.where(valid, surface, np.inf)
    comps = head.components(res)
    for _ in range(max_iter):
        best = T.copy()
        for comp in comps:
            cand = _component_filter(T, comp, "min", np.inf, reflect=True) + comp[-1] + layer_allowance
            np.minimum(best, cand, out=best)
        delta = float(np.max(T[valid] - best[valid])) if valid.any() else 0.0  # inf - inf only off-part
        T = best
        if delta <= tol:
            break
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
