"""Last line of defence before a file goes to the printer.

``check_program`` replays the finished G-code layer by layer on a height grid. For every point
the toolhead visits in a bent (modified) layer it checks two things, using the *physical* head
model (no safety margin):

1. **Tip:** the nozzle tip never goes below material printed in earlier layers (it may only
   press into the bead it is laying down right now).
2. **Head:** the silicone sock, heater clip, fan ducts, fan and housing stay above everything
   printed so far, *including the whole current layer* (material printed later in the same layer
   may be higher, e.g. the top of a dome while its rim is printed; the planner assumes the same).
   The outer nozzle cone (more than ``near_mm`` above the tip) may press at most one layer
   allowance into fresh material, the same rule the planner uses.

It also bounds-checks XYZ. Any failure blocks the output.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from .geometry.clearance import ToolheadModel, _component_filter
from .io.gcode import Line
from .toolpath.ironing import IRONING_FEATURES

PLATE = (256.0, 256.0, 250.0)


@dataclass
class CheckResult:
    ok: bool = True
    problems: list[str] = field(default_factory=list)
    checked_points: int = 0
    collision_points: int = 0
    worst_collision_mm: float = 0.0
    max_z: float = 0.0
    layers_checked: int = 0
    worst_at: list | None = None  # [x, y, z] of the nozzle tip at the deepest contact

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("ok", "problems", "checked_points", "collision_points",
                                                "worst_collision_mm", "max_z", "layers_checked", "worst_at")}

    def _record(self, depth: np.ndarray, px, py, pz) -> None:
        k = int(np.argmax(depth))
        if float(depth[k]) > self.worst_collision_mm:
            self.worst_collision_mm = float(depth[k])
            self.worst_at = [round(float(px[k]), 2), round(float(py[k]), 2), round(float(pz[k]), 3)]


def _sample_segments(seg: np.ndarray, step: float):
    """Points every <= ``step`` mm along each segment row (x0, y0, z0, x1, y1, z1); returns
    px, py, pz and the segment index of each point."""
    if len(seg) == 0:
        e = np.zeros(0)
        return e, e, e, np.zeros(0, int)
    d = seg[:, 3:] - seg[:, :3]
    n = np.maximum(1, np.ceil(np.linalg.norm(d, axis=1) / step)).astype(int)
    owner = np.repeat(np.arange(len(seg)), n + 1)
    first = np.repeat(np.cumsum(n + 1) - (n + 1), n + 1)
    t = (np.arange(owner.size) - first) / np.repeat(n, n + 1)
    pts = seg[owner, :3] + d[owner] * t[:, None]
    return pts[:, 0], pts[:, 1], pts[:, 2], owner


def _offset_table(comps: list) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Flatten morphology components into per-cell offsets: a cell at (oy, ox) from the tip must
    stay below tip + h, with h the lowest component that covers it. Same rule as filtering with
    every component and taking the maximum, but evaluated only where the head actually goes."""
    R = 0
    for c in comps:
        R = max(R, c[1]) if c[0] == "disk" else max(R, *map(abs, c[1:5]))
    yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
    h = np.full(yy.shape, np.inf)
    for c in comps:
        if c[0] == "disk":
            m = xx * xx + yy * yy <= c[1] * c[1] + 1e-9
        else:
            m = (xx >= c[1]) & (xx <= c[2]) & (yy >= c[3]) & (yy <= c[4])
        h[m] = np.minimum(h[m], c[-1])
    keep = np.isfinite(h)
    return yy[keep], xx[keep], h[keep]


def _cone_need(H: np.ndarray, cy: np.ndarray, cx: np.ndarray, table, chunk: int = 4096) -> np.ndarray:
    """Lowest tip Z per cell (cy, cx) at which the nozzle cone clears the heights H."""
    oy, ox, h = table
    out = np.empty(len(cy))
    ny, nx = H.shape
    for a in range(0, len(cy), chunk):
        iy = np.clip(cy[a:a + chunk, None] + oy[None, :], 0, ny - 1)
        ix = np.clip(cx[a:a + chunk, None] + ox[None, :], 0, nx - 1)
        out[a:a + chunk] = (H[iy, ix] - h[None, :]).max(axis=1)
    return out


def _body_need(H: np.ndarray, cy: np.ndarray, cx: np.ndarray, comps: list, zfloor: float) -> np.ndarray:
    """Lowest tip Z per cell at which the body boxes clear H. Each box is filtered (separable max
    filter) on a crop just big enough for the visited cells. A box whose need can never exceed
    ``zfloor`` (tallest material minus its height above the tip) is skipped."""
    out = np.full(len(cy), -np.inf)
    ny, nx = H.shape
    hmax = float(H.max())
    r0, r1, c0, c1 = int(cy.min()), int(cy.max()), int(cx.min()), int(cx.max())
    for comp in comps:
        _, ix0, ix1, iy0, iy1, h = comp
        if hmax - h <= zfloor:
            continue
        a0, a1 = max(r0 + min(iy0, 0), 0), min(r1 + max(iy1, 0), ny - 1)
        b0, b1 = max(c0 + min(ix0, 0), 0), min(c1 + max(ix1, 0), nx - 1)
        crop = H[a0:a1 + 1, b0:b1 + 1]
        f = _component_filter(crop, comp, "max", 0.0, reflect=False)
        np.maximum(out, f[cy - a0, cx - b0] - h, out=out)
    return out


def check_program(lines: list[Line], head: ToolheadModel, expected_max_z: float, res: float = 0.25,
                  allowance: float = 0.2, near_mm: float = 0.5, tol: float = 0.05,
                  max_slope_deg: float = 35.0, plate=PLATE) -> CheckResult:
    """``allowance``: how far the nozzle *cone* may press into fresh material of the current
    layer (the same layer allowance the planner uses); the body (sock, ducts …) gets none.
    Ironing moves are checked like any other but not counted as printed material."""
    r = CheckResult()
    cone_c, body_c = replace(head, margin=0.0, cone_margin=0.0).components_split(res)
    cone_table = _offset_table([c for c in cone_c if c[-1] >= near_mm])
    tip_tol = tol + 0.75 * res * np.tan(np.radians(min(max_slope_deg, 60.0)))
    # per layer, in program order: extrusion segments (deposit) and bent segments (check)
    order: list[int] = []
    ext: dict[int, list] = {}
    mod: dict[int, list] = {}
    mod_prints: dict[int, list] = {}  # per bent move: does it extrude?
    mod_there: dict[int, list] = {}  # per bent move: does it start where a checked bent move ended?
    any_mod = False
    last_end, last_checked = None, False
    for ln in lines:
        m = ln.move
        if m is None:
            continue
        if m.layer not in ext:
            order.append(m.layer)
            ext[m.layer], mod[m.layer], mod_prints[m.layer], mod_there[m.layer] = [], [], [], []
        row = (m.x0, m.y0, m.z0, m.x1, m.y1, m.z1)
        # ironing adds no material to speak of (a tenth of a layer) and, on a slope, rides on
        # the uphill edge of its flat tip: its height isn't the printed height under it
        if m.e > 0 and m.xy_length > 0 and m.feature not in IRONING_FEATURES:
            ext[m.layer].append(row)
        # bent = changed by anyplanar; a slicer arc that is only cut into pieces isn't
        checked = ln.modified and not ln.arc and (m.xy_length > 0 or m.z0 != m.z1)
        if checked:
            mod[m.layer].append(row)
            mod_prints[m.layer].append(m.e > 0)
            mod_there[m.layer].append(last_checked and last_end is not None
                                      and abs(last_end[0] - m.x0) < 1e-6 and abs(last_end[1] - m.y0) < 1e-6
                                      and abs(last_end[2] - m.z0) < 1e-6)
            any_mod = True
        if m.xy_length > 0 or m.z0 != m.z1:
            last_end, last_checked = (m.x1, m.y1, m.z1), checked
    if not any_mod:
        return r
    allpts = np.array([row for L in order for row in ext[L] + mod[L]], float)
    xs, ys = allpts[:, [0, 3]].ravel(), allpts[:, [1, 4]].ravel()
    pad = 2.0  # cells beyond the visited area are bed (height 0), which the filters assume anyway
    x0, y0 = xs.min() - pad, ys.min() - pad
    nx = int(np.ceil((xs.max() - xs.min() + 2 * pad) / res)) + 1
    ny = int(np.ceil((ys.max() - ys.min() + 2 * pad) / res)) + 1
    H = np.zeros((ny, nx))  # printed height so far; 0 = bed

    def cells(px, py):
        ix = np.clip(np.floor((px - x0) / res).astype(int), 0, nx - 1)
        iy = np.clip(np.floor((py - y0) / res).astype(int), 0, ny - 1)
        return ix, iy

    def flag(msg):
        if msg not in r.problems:
            r.problems.append(msg)

    for L in order:
        if mod[L]:
            px, py, pz, own = _sample_segments(np.array(mod[L], float), res * 0.5)
            ix, iy = cells(px, py)
            r.layers_checked += 1
            r.checked_points += int(px.size)
            r.max_z = max(r.max_z, float(pz.max()))
            # bending never moves XY; travel off the plate is the printer's own parking or wiping
            off = (px < -2) | (py < -2) | (px > plate[0] + 2) | (py > plate[1] + 2)
            if (off & np.array(mod_prints[L], bool)[own]).any():
                flag("A bent printing move goes outside the build plate.")
            if pz.min() < 0.1:
                flag("A bent move goes below the first layer.")
            # tip vs earlier layers, where the tip goes: not where a move starts if the bent move
            # before it ended there (checked then; the layer it finished counts as fresh there, and
            # a layer change lifting off from it doesn't make it earlier material)
            start = np.r_[True, own[1:] != own[:-1]] & np.array(mod_there[L], bool)[own]
            below = np.where(start, -np.inf, H[iy, ix] - tip_tol - pz)
            bad = below > 0
            if bad.any():
                r.collision_points += int(bad.sum())
                r._record(np.where(bad, below + tip_tol, -np.inf), px, py, pz)
        if ext[L]:
            qx, qy, qz, _ = _sample_segments(np.array(ext[L], float), res * 0.5)
            jx, jy = cells(qx, qy)
            np.maximum.at(H, (jy, jx), qz)
        if mod[L]:
            key, inv = np.unique(iy * nx + ix, return_inverse=True)  # each visited cell once
            cy, cx = key // nx, key % nx
            need = np.maximum(_cone_need(H, cy, cx, cone_table) - allowance,  # cone vs fresh beads
                              _body_need(H, cy, cx, body_c, float(pz.min()) + tol))  # sock, ducts … vs all
            need = need[inv] - tol
            bad = pz < need
            if bad.any():
                r.collision_points += int(bad.sum())
                r._record(np.where(bad, need - pz + tol, -np.inf), px, py, pz)
    if r.max_z > expected_max_z + 2.0 or r.max_z > plate[2]:
        flag(f"The nozzle would go higher than expected ({r.max_z:.1f} mm).")
    if r.collision_points:
        x, y, z = r.worst_at or (0, 0, 0)
        flag(f"The print head would touch the part at {r.collision_points} points "
             f"(up to {r.worst_collision_mm:.2f} mm deep, worst with the nozzle at X{x:.1f} Y{y:.1f} Z{z:.2f}).")
    r.ok = not r.problems
    return r
