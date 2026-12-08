"""Layer fields: where the (curved) layers go.

Everything in anyplanar is expressed as a *vertical warp* between real space ``z`` and
"slicer space" ``z'`` that is monotone in every column ``(x, y)``:

    real  z  --warp-->  z'  (slice z' with ordinary flat layers)  --unwarp-->  z

Flat layers ``z' = k * h`` in slicer space become curved layers ``z = g_k(x, y)`` in real
space. A 3-axis printer can follow them as long as each ``g_k`` is collision-feasible for the
toolhead (see :mod:`anyplanar.geometry.clearance`) and the local layer thickness
``t = J * h`` (with Jacobian ``J = dz/dz'``) stays inside ``[h_min, h_max]``.

v0 field implemented here — **ColumnRampField** (closed form, per column):

* ``T(x, y)``: the target top surface = printable envelope of the model's upper envelope.
* below ``z_b``: identity (fast, planar core; first layers untouched).
* ``z_b .. T(x, y)`` maps linearly onto ``z_b .. Z'`` (a *flat* plane in slicer space),
  so the slicer sees a flat top skin, which comes back as a skin that hugs ``T``.
* above ``T``: shifted identity ``z' = Z' + (z - T)`` (material the envelope could not
  reach is printed in layers parallel to ``T``; ZAA can polish its edges later).

``z_b`` and ``Z'`` are chosen so that ``J`` stays within ``[h_min/h, h_max/h]``; when that is
impossible (thin parts with tall curved tops) the result reports it instead of silently
exceeding the bounds.

**Passes** (:func:`plan_passes`). The envelope ``T`` assumes everything else is already at its
final height while the nozzle traces any point, because every curved layer covers the whole
part: a dome's rim gets its last layer when its middle is nearly finished, and the P1S's fan
ducts, 5 mm above the tip and 1-2.4 cm to the side, would hit that middle. So the middle stops
at ``T`` and pass 1 ends. Pass 2 prints the middle on its own, after pass 1, with a second set of
curved layers from ``T`` up to the surface: by then the rim is done and the head only has to
clear the middle itself. Passes stack in slicer space: pass ``k`` maps its band onto
``Z'_{k-1} .. Z'_k`` over its region ``R_k`` only, so in slicer space the part is a tiered cake
with a flat top on every tier, and the slicer prints each tier after the one below it. A column
is then a chain of knots ``(z_b, z_b), (T_1, Z'_1), (T_2, Z'_2), ...`` joined by straight pieces,
identity below and a shifted identity above. Where a later pass meets the finished surface
around it, its thickness goes to zero, so pass ``k-1`` is lowered a little inside ``R_k`` (a
shallow "moat", at most ``depth / 3`` deep, sloping in gently from ``R_k``'s edge) and pass ``k``
fills it back up. On the moat's sloping edge pass ``k`` has fewer layers, each as thin as a layer
may be (``h_min``): its tier in slicer space slopes down to the tier below instead of ending in a
wall, and each of its layers ends where it meets the surface, in a step ``h_min`` high. The
general, multi-patch, time-ordered field (a QP like CurviSlicer's restricted to vertical warps)
is specified in docs/05-algorithms.md.

**Even top skin.** The top ``skin`` mm of every column is printed in layers exactly ``h`` thick
(``J = 1``), each the surface lowered by a whole number of layers: the top looks and feels the
same everywhere, and the layers that are squashed or stretched are the ones under the skin. In a
column the last pass it has holds as much of the skin as its own layers allow (on a later pass's
thin rim: none, so the skin fades in as the pass thickens); the pass below holds the rest.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import (binary_dilation, binary_erosion, distance_transform_edt, gaussian_filter, label,
                           map_coordinates)

from ..geometry.heightfield import HeightField


def _fill_nearest(a: np.ndarray) -> np.ndarray:
    mask = np.isnan(a)
    if not mask.any():
        return a
    if mask.all():
        return np.zeros_like(a)
    idx = distance_transform_edt(mask, return_distances=False, return_indices=True)
    return a[tuple(idx)]


def split_skin(skin, shape, stages, jmin: float, jmax: float) -> list:
    """How much of the top skin (``J = 1``, real = slicer thickness) each pass holds, per point:
    ``[pass 1, pass 2, ...]``. ``stages`` are the later passes' (real, slicer) thicknesses there.
    The last pass a point has takes as much as keeps the rest of its layers inside
    ``[jmin, jmax]``, the pass below the rest."""
    left = np.full(shape, float(skin))
    out = []
    for t, b in reversed(stages):
        if skin <= 0 or jmin >= 1.0 or jmax <= 1.0:
            out.append(np.zeros(shape))
            continue
        on = b > 1e-9
        most = np.where(t <= b, (t - jmin * b) / (1.0 - jmin), (jmax * b - t) / (jmax - 1.0))
        sk = np.where(on, np.clip(np.minimum(left, most), 0.0, np.minimum(t, b)), 0.0)
        out.append(sk)
        left = left - sk
    return [np.clip(left, 0.0, None)] + out[::-1]


def _piecewise(v, A, B):
    """``v`` mapped from chain ``A`` to chain ``B`` (lists of per-point knot heights, rising):
    straight between knots, the identity below the first (``A[0] == B[0]``), shifted above the
    last. A piece with no length in ``A`` maps to its start."""
    out = B[-1] + (v - A[-1])
    for i in range(len(A) - 2, -1, -1):  # each piece overwrites the ones above it
        da = A[i + 1] - A[i]
        k = np.where(da > 1e-12, (B[i + 1] - B[i]) / np.where(da > 1e-12, da, 1.0), 0.0)
        out = np.where(v <= A[i + 1], B[i] + (v - A[i]) * k, out)
    return np.where(v <= A[0], v, out)


@dataclass
class ColumnRampField:
    target: HeightField  # T(x, y): the top of pass 1, NaN outside the part
    z_base: float  # z_b: start of the warped band (real == slicer space below it)
    z_top_slicer: float  # Z': the flat plane T maps to in slicer space
    nominal_h: float  # slicer layer height h
    report: dict = field(default_factory=dict)
    # later passes: (real thickness, slicer thickness) per grid cell, both 0 outside the pass
    stages: list = field(default_factory=list)
    skin: float = 0.0  # top skin printed at J = 1 (mm)
    jmin: float = 0.4  # the thinnest and thickest layers, as multiples of h
    jmax: float = 1.4

    def __post_init__(self):
        self._T = _fill_nearest(self.target.z.copy())  # extend laterally so walls map smoothly
        self._stages = [(np.nan_to_num(np.asarray(th, float), nan=0.0), np.nan_to_num(np.asarray(b, float), nan=0.0))
                        for th, b in self.stages]

    # --- sampling helpers -------------------------------------------------------------
    def _at(self, a: np.ndarray, x, y) -> np.ndarray:
        """Bilinear sample of a NaN-free grid array; points off the grid take the edge value."""
        g = self.target.grid
        x = np.clip(np.asarray(x, float), g.x0 + 0.5 * g.res, g.x0 + (g.nx - 0.5) * g.res)
        y = np.clip(np.asarray(y, float), g.y0 + 0.5 * g.res, g.y0 + (g.ny - 0.5) * g.res)
        r, c = g.to_index(x, y)
        v = map_coordinates(a, [np.atleast_1d(r).ravel(), np.atleast_1d(c).ravel()], order=1, mode="nearest")
        return v.reshape(np.shape(x)) if np.ndim(x) else v[0]

    def T_at(self, x, y) -> np.ndarray:
        """Top of pass 1, extended outward from the grid edge (nearest value) so every XY on the
        plate has a well-defined, monotone mapping."""
        return np.asarray(self._at(self._T, x, y))

    def top_at(self, x, y) -> np.ndarray:
        """The top the curved layers reach in the end (the last pass's top)."""
        t = self.T_at(x, y)
        for th, _ in self._stages:
            t = t + self._at(th, x, y)
        return t

    @property
    def top(self) -> HeightField:
        z = self.target.z.copy()
        for th, _ in self._stages:
            z = z + th
        return HeightField(self.target.grid, z)

    @property
    def passes(self) -> int:
        return 1 + len(self._stages)

    @property
    def z_top_slicer_final(self) -> float:
        return float(self.z_top_slicer + sum(float(b.max()) for _, b in self._stages))

    def _chain(self, x, y):
        """Per point, the knots ``(real z, slicer z')`` of its column from ``z_b`` up, joined by
        straight pieces: pass 1's band, its share of the top skin, then each later pass's band
        and skin share. Returns the two lists of knot heights."""
        T = np.asarray(self.T_at(x, y), float)
        zb = np.full(T.shape, float(self.z_base))
        Z = np.full(T.shape, float(self.z_top_slicer))
        st = [(np.asarray(self._at(th, x, y), float), np.asarray(self._at(b, x, y), float)) for th, b in self._stages]
        sk = split_skin(self.skin, T.shape, st, self.jmin, self.jmax)
        # pass 1's skin can't take the whole band (thin parts, where the skin was cut to fit)
        s1 = np.minimum(sk[0], np.maximum(np.minimum(T, Z) - zb - 1e-6, 0.0))
        R, S = [zb, T - s1, T], [zb.copy(), Z - s1, Z]
        r, z = T, Z
        for (t, b), s in zip(st, sk[1:]):
            R += [r + t - s, r + t]
            S += [z + b - s, z + b]
            r, z = r + t, z + b
        return R, S

    def _knots(self, x, y):
        """Per point: [(T_k, Z'_k, real thickness, slicer thickness)] for passes 2.., and the last
        top in real and slicer space."""
        R, S = self._chain(x, y)
        out = [(R[i], S[i], R[i + 2] - R[i], S[i + 2] - S[i]) for i in range(2, len(R) - 1, 2)]
        return out, R[-1], S[-1]

    # --- the warp ---------------------------------------------------------------------
    def to_slicer(self, x, y, z) -> np.ndarray:
        """Real z -> slicer z'."""
        x, y, z = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float), np.asarray(z, float))
        R, S = self._chain(x, y)
        return _piecewise(z, R, S)

    def to_real(self, x, y, zs) -> np.ndarray:
        """Slicer z' -> real z."""
        x, y, zs = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float), np.asarray(zs, float))
        R, S = self._chain(x, y)
        return _piecewise(zs, S, R)

    # --- persistence (plan -> slice -> unwarp may run in separate processes) -----------
    def save(self, path) -> None:
        g = self.target.grid
        extra = {}
        if self._stages:
            extra = {"stage_t": np.stack([th for th, _ in self._stages]),
                     "stage_b": np.stack([b for _, b in self._stages])}
        np.savez_compressed(path, T=self.target.z, grid=np.array([g.x0, g.y0, g.res, g.nx, g.ny], float),
                            params=np.array([self.z_base, self.z_top_slicer, self.nominal_h, self.skin,
                                             self.jmin, self.jmax], float), **extra)

    @classmethod
    def load(cls, path) -> "ColumnRampField":
        from ..geometry.heightfield import Grid
        d = np.load(path)
        x0, y0, res, nx, ny = d["grid"]
        p = [float(v) for v in d["params"]]
        zb, zt, h = p[:3]
        skin, jmin, jmax = p[3:6] if len(p) >= 6 else (0.0, 0.4, 1.4)  # fields saved before 0.1.10
        stages = list(zip(d["stage_t"], d["stage_b"])) if "stage_t" in d.files else []
        return cls(HeightField(Grid(float(x0), float(y0), float(res), int(nx), int(ny)), d["T"]),
                   zb, zt, h, stages=stages, skin=skin, jmin=jmin, jmax=jmax)

    def jacobian(self, x, y, zs) -> np.ndarray:
        """dz/dz' (real layer thickness / slicer layer thickness) at slicer-space points."""
        x, y, zs = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float), np.asarray(zs, float))
        R, S = self._chain(x, y)
        out = np.ones(np.shape(zs))
        for i in range(len(S) - 2, -1, -1):
            ds = S[i + 1] - S[i]
            j = np.where(ds > 1e-12, (R[i + 1] - R[i]) / np.where(ds > 1e-12, ds, 1.0), 0.0)
            out = np.where(zs <= S[i + 1], j, out)
        return np.where(zs <= self.z_base, 1.0, out)

    def detail_mask(self, margin_cells: int = 2) -> np.ndarray:
        """Grid cells where the warp bends sharply sideways: around the edges of the later passes
        and their sloping rims. A mesh warped with long edges there would cut the corners, so the
        mesh gets short edges in these cells (:func:`anyplanar.toolpath.warp.refine_mesh`)."""
        out = np.zeros(self.target.z.shape, bool)
        for _, b in self._stages:
            on = b > 1e-9
            if not on.any():
                continue
            rim = on & (b < float(b.max()) - 1e-6)
            edge = on & ~binary_erosion(on)
            out |= rim | edge | (binary_dilation(on) & ~on)
        if margin_cells > 0 and out.any():
            out = binary_dilation(out, structure=_disk(margin_cells))
        return out

    def later_passes_mask(self, margin_cells: int = 1) -> np.ndarray:
        """Grid cells the later passes cover (with ``margin_cells`` around them)."""
        out = np.zeros(self.target.z.shape, bool)
        for _, b in self._stages:
            out |= b > 1e-9
        if margin_cells > 0 and out.any():
            out = binary_dilation(out, structure=_disk(margin_cells))
        return out

    def later_passes_area(self):
        """``(in_area(x, y), (x0, y0, x1, y1))`` for the cells the later passes cover, or None."""
        m = self.later_passes_mask()
        if not m.any():
            return None
        g = self.target.grid
        rows, cols = np.nonzero(m)

        def in_area(x, y):
            r, c = g.to_index(np.asarray(x, float), np.asarray(y, float))
            ri, ci = np.rint(r).astype(int), np.rint(c).astype(int)
            inside = (ri >= 0) & (ri < g.ny) & (ci >= 0) & (ci < g.nx)
            return inside & m[np.clip(ri, 0, g.ny - 1), np.clip(ci, 0, g.nx - 1)]

        return in_area, (g.x0 + cols.min() * g.res, g.y0 + rows.min() * g.res,
                         g.x0 + (cols.max() + 1) * g.res, g.y0 + (rows.max() + 1) * g.res)

    def later_passes_blend(self, band_mm: float = 1.5):
        """For ironing across the edge of the later passes: ``(in_area(x, y), weight(x, y),
        (x0, y0, x1, y1))``, or None. ``weight`` is 1 on the later passes and falls to 0 across a
        band ``band_mm`` wide around them, on the part; ``in_area`` is where it is above 0. The
        band is reachable once everything is printed: around the later passes the top is the
        first pass's, which the head reaches with the whole finished part in place."""
        m = self.later_passes_mask(margin_cells=0)
        if not m.any():
            return None
        g = self.target.grid
        dist = distance_transform_edt(~m) * g.res
        w = np.where(m, 1.0, np.clip(1.0 - (dist - 0.5 * g.res) / band_mm, 0.0, 1.0))
        w = np.where(m | np.isfinite(self.target.z), w, 0.0)
        rows, cols = np.nonzero(w > 0)

        def weight(x, y):
            return np.clip(np.asarray(self._at(w, x, y), float), 0.0, 1.0)

        def in_area(x, y):
            return weight(x, y) > 1e-3

        return in_area, weight, (g.x0 + cols.min() * g.res, g.y0 + rows.min() * g.res,
                                 g.x0 + (cols.max() + 1) * g.res, g.y0 + (rows.max() + 1) * g.res)

    def needs_detail(self, x, y) -> np.ndarray:
        """:meth:`detail_mask` at points (off the grid: no)."""
        if getattr(self, "_detail", None) is None:
            self._detail = self.detail_mask()
        m = self._detail
        g = self.target.grid
        r, c = g.to_index(np.asarray(x, float), np.asarray(y, float))
        ri, ci = np.rint(r).astype(int), np.rint(c).astype(int)
        inside = (ri >= 0) & (ri < g.ny) & (ci >= 0) & (ci < g.nx)
        return inside & m[np.clip(ri, 0, g.ny - 1), np.clip(ci, 0, g.nx - 1)]


def build_column_ramp(target: HeightField, nominal_h: float, h_min: float, h_max: float,
                      first_layer_h: float = 0.2, smooth_sigma_mm: float = 0.0,
                      skin_mm: float = 0.0) -> ColumnRampField:
    """Choose z_b (as high as possible) and Z' so that J stays in [h_min/h, h_max/h].

    With D = T_max - T_min and band height B = T_min - z_b, feasibility requires
    ``B >= D * J_min / (J_max - J_min)`` (see docs/05-algorithms.md §2.3). The top ``skin_mm`` of
    every column is printed at J = 1 (the even top skin), so the band that takes up the curve
    ends that much lower: z_b moves down by the skin. On a part too thin for that, the skin is
    whatever fits above the first layer.
    """
    T = target.z.copy()
    if smooth_sigma_mm > 0:
        filled = _fill_nearest(T)
        T = np.where(np.isnan(T), np.nan, gaussian_filter(filled, smooth_sigma_mm / target.grid.res))
        # smoothing must never raise the surface above the (printable) target
        T = np.where(np.isnan(T), np.nan, np.minimum(T, target.z))
    tmin, tmax = float(np.nanmin(T)), float(np.nanmax(T))
    D = tmax - tmin
    jmin, jmax = h_min / nominal_h, h_max / nominal_h
    B_needed = max(D * jmin / (jmax - jmin), nominal_h)  # >= one layer so J > 0 everywhere
    floor_z = first_layer_h
    skin = float(np.clip(min(skin_mm, tmin - floor_z - B_needed), 0.0, None)) if skin_mm > 0 else 0.0
    # snap z_b down onto a slicer layer boundary so the planar core is unaffected
    z_b = np.floor((tmin - skin - B_needed) / nominal_h + 1e-9) * nominal_h
    feasible = True
    if z_b < floor_z:
        z_b = floor_z
        feasible = (tmin - skin - z_b) >= B_needed - 1e-9
    while True:
        B = tmin - skin - z_b
        # Z' - z_b must lie in [(B + D)/jmax, B/jmin] (+ the skin); take the geometric mean
        lo, hi = (B + D) / jmax + skin, (B / jmin + skin) if jmin > 0 else np.inf
        span = np.sqrt(lo * hi) if np.isfinite(hi) and hi >= lo else max(lo, 1e-6)
        # make the flat top land on a whole number of slicer layers, inside the bounds if one fits;
        # if none does (the bounds are closer than a layer), start the band a layer lower
        n_lo, n_hi = int(math.ceil(lo / nominal_h - 1e-9)), int(math.floor(hi / nominal_h + 1e-9)) if np.isfinite(hi) else 10 ** 6
        if n_lo <= n_hi or z_b - nominal_h < floor_z - 1e-9:
            break
        z_b -= nominal_h
    n_layers = max(1, int(round(span / nominal_h)))
    if n_lo <= n_hi:
        n_layers = max(1, min(max(n_layers, n_lo), n_hi))
    z_top = z_b + n_layers * nominal_h
    fieldobj = ColumnRampField(HeightField(target.grid, T), float(z_b), float(z_top), nominal_h,
                               skin=skin, jmin=jmin, jmax=jmax)
    J = (T - skin - z_b) / (z_top - skin - z_b)  # the band under the skin
    fieldobj.report = dict(
        feasible=bool(feasible and np.nanmin(J) >= jmin - 1e-6 and np.nanmax(J) <= jmax + 1e-6),
        z_base=float(z_b), z_top_slicer=float(z_top), band_layers=n_layers,
        target_min=tmin, target_max=tmax, J_min=float(np.nanmin(J)), J_max=float(np.nanmax(J)),
        t_min=float(np.nanmin(J) * nominal_h), t_max=float(np.nanmax(J) * nominal_h),
        skin_mm=round(skin, 4), skin_target_mm=float(skin_mm),
    )
    return fieldobj


# ----------------------------------------------------------------------------------------------
# passes: print the middle after the rest when the head can't reach it while the rim is printed
# ----------------------------------------------------------------------------------------------
def _disk(r: int) -> np.ndarray:
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    return xx * xx + yy * yy <= r * r + 0.5


def _grow(mask: np.ndarray, r: int) -> np.ndarray:
    """``binary_dilation(mask, structure=_disk(r))``: the cells within r cells of a set one, a
    window per row of the disk."""
    from ..geometry.clearance import _disk_rows, _range_filters

    rows = _disk_rows(r)
    widths = sorted({hw for _, hw in rows})
    along = dict(zip(widths, _range_filters(mask.astype(bool), [(-w, w) for w in widths], 1, "max", False)))
    out = np.zeros(mask.shape, bool)
    ny = mask.shape[0]
    for dy, hw in rows:
        a0, a1 = max(0, -dy), min(ny, ny - dy)
        if a1 > a0:
            out[a0:a1] |= along[hw][a0 + dy:a1 + dy]
    return out


def plan_passes(S: np.ndarray, res: float, head, allowance: float, nominal_h: float, h_min: float,
                h_max: float, max_passes: int = 2, eps: float = 0.05, min_area_mm2: float = 4.0,
                moat_slope: float = 0.4, depth_ratio: float = 3.0, skin: float = 0.0,
                envelope: np.ndarray | None = None):
    """Tops of the curved passes over the upper envelope ``S`` (NaN outside the part).

    Returns ``(tops, regions, info)``: ``tops[k]`` is pass ``k+1``'s top over the whole part
    (equal to the previous pass's top outside its region), ``regions[k]`` the cells pass ``k+1``
    bends (``regions[0]``: the whole part), ``info[k-1]`` a summary of pass ``k+1``.

    Pass 1 reaches the printable envelope ``T`` of ``S``. Where ``S`` stays more than ``eps``
    above it (the "cap": the head can't get there while the rest is printed), pass 2 covers the
    cap widened by a moat ring and reaches the printable envelope of ``S`` over that region alone,
    which counts the finished rest as no obstacle: lower than the cap and already final, it is
    cleared by the same rule that made pass 1 printable. A pass is only added if it reaches at
    least ``min_area_mm2`` more of the cap.

    Below the pass the previous top is lowered (the moat) so that the pass is everywhere at least
    ``h_min`` per layer thick, sloping in from the finished surface around it at ``moat_slope``:
    the pass's layers fit in ``[h_min, h_max]`` (the sloping rim keeps fewer layers, see
    :func:`build_field`). Each pass's thickness ranges over about ``depth_ratio``.

    With an even top ``skin``, a pass holds the skin at J = 1 on top of the rest of its layers:
    it gets enough layers for the skin plus the deepest point at ``h_max``, and its thinnest
    (the moat's floor) is the skin plus the rest at ``h_min``. Its number of layers is even, so
    its top layer's lines run the same way as the pass below's (solid fill turns 90 degrees
    every layer).

    A third pass would lower the second pass's top again, under the third, where the second's
    layers are already as thin as they may be; :func:`build_field` checks every layer of a plan
    against the print head and drops passes that don't clear it.

    ``envelope``: ``T`` if it is already known (it depends on ``S``, the head and the allowance
    alone, so :func:`build_field` works it out once for every plan it tries)."""
    from ..geometry.clearance import printable_envelope

    valid = np.isfinite(S)
    T = printable_envelope(S, res, head, allowance) if envelope is None else envelope.copy()
    tops, regions, info = [T], [valid], []
    cell = res * res
    jmin, jmax = h_min / nominal_h, h_max / nominal_h
    for _ in range(max_passes - 1):
        prev, region = tops[-1], regions[-1]
        gap = np.where(region & valid, S - prev, 0.0)
        cap = gap > eps
        if cap.any():  # ignore specks (single cells along steep walls and the like)
            lab, n = label(cap)
            area = np.bincount(lab.ravel(), minlength=n + 1) * cell
            cap = (area >= min_area_mm2)[lab] & cap
        if cap.sum() * cell < min_area_mm2:
            break
        depth = float(gap[cap].max())
        need = skin + max(depth - skin, 0.0) / jmax  # slicer height for the skin + the rest at h_max
        layers = max(1, int(math.ceil(need / nominal_h - 1e-9)))
        layers += layers % 2  # an even number: the top lines run the same way inside and out
        # the pass's thickness with the skin and every other layer at h_min
        floor = min(skin, layers * nominal_h) + jmin * max(layers * nominal_h - skin, 0.0)
        moat = max(depth / depth_ratio, floor)
        reach = int(math.ceil(moat / moat_slope / res)) + 2
        R = _grow(cap, reach) & region & valid
        Tn = printable_envelope(np.where(R, S, np.nan), res, head, allowance)
        gained = cap & (S - Tn <= eps)
        if gained.sum() * cell < min_area_mm2:
            break
        for _attempt in range(3):
            # The moat: inside R the previous pass stops min(moat, slope * distance to the
            # finished surface around R) below the surface, and at least the pass's thinnest
            # (all layers at h_min) below where the pass will end, tapering in the same way
            # from the edge. Where R reaches the part's own edge there is no finished surface
            # to meet: the full moat goes to the edge.
            done = valid & ~R
            dist = distance_transform_edt(~done) * res if done.any() else np.full(S.shape, np.inf)
            dd = np.clip(dist * moat_slope, 0.0, moat)
            least = floor * np.clip(dd / moat, 0.0, 1.0)
            Tf = np.where(np.isfinite(Tn), Tn, S)
            carved = np.where(R, np.minimum(prev, np.minimum(S - dd, Tf - least)), prev)
            carved = printable_envelope(np.where(region & valid, carved, np.nan), res, head, allowance)
            carved = np.where(region & valid, carved, prev)
            # lowering the moat can make a cell next to it unreachable, which lowers that one
            # too: such a cell joins the pass, so the pass fills it back up
            lost = valid & region & ~R & (prev - carved > 1e-3)
            if not lost.any():
                break
            R = R | (_grow(lost, 2) & region & valid)
            Tn = printable_envelope(np.where(R, S, np.nan), res, head, allowance)
        Tn = np.where(R, np.maximum(np.where(np.isfinite(Tn), Tn, carved), carved), carved)
        tops[-1] = carved
        tops.append(Tn)
        regions.append(R)
        th = np.where(R, Tn - carved, np.nan)
        info.append({"area_mm2": round(float(R.sum() * cell), 1), "cap_mm2": round(float(cap.sum() * cell), 1),
                     "reached_mm2": round(float(gained.sum() * cell), 1), "depth_mm": round(depth, 3),
                     "moat_mm": round(moat, 3), "layers": layers, "lost_cells": int(lost.sum()),
                     "thickness_min_mm": round(float(np.nanmin(th)), 3),
                     "thickness_max_mm": round(float(np.nanmax(th)), 3)})
    return tops, regions, info


class _Warp:
    """:meth:`ColumnRampField.to_real` over the grid at one slicer height at a time: the knots of
    every column and the slopes between them are worked out once, as :func:`_piecewise` works them
    out, instead of again for every layer. A piece no column reaches at that height is skipped."""

    def __init__(self, f: ColumnRampField, X: np.ndarray, Y: np.ndarray):
        R, S = f._chain(X, Y)
        self.A, self.B = S, R
        self.k = []
        for i in range(len(S) - 1):
            da = S[i + 1] - S[i]
            self.k.append(np.where(da > 1e-12, (R[i + 1] - R[i]) / np.where(da > 1e-12, da, 1.0), 0.0))
        tops = [float(np.max(a)) for a in S]
        self.top = [np.inf if math.isnan(t) else t for t in tops]
        self.last = np.maximum.reduce(S)  # above its last knot a column only rises

    def real(self, v: float, sl=(slice(None), slice(None))) -> np.ndarray:
        """``to_real`` at slicer height ``v`` over the cells ``sl``."""
        A, B, k = self.A, self.B, self.k
        out = B[-1][sl] + (v - A[-1][sl])
        for i in range(len(A) - 2, -1, -1):
            if v <= self.top[i + 1]:
                out = np.where(v <= A[i + 1][sl], B[i][sl] + (v - A[i][sl]) * k[i][sl], out)
        if v <= self.top[0]:
            out = np.where(v <= A[0][sl], v, out)
        return out


def plan_clearance(f: ColumnRampField, S: np.ndarray, head, allowance: float, z_from: float | None = None) -> dict:
    """Follow the field's layers in the order the slicer prints them (flat slicer layers, bottom
    to top) and measure how far the print head would have to go into what is already printed:
    at every cell a layer adds material to, the head sits on top of it, and everything printed
    by the end of that layer must clear it by the same rule the planner uses (layer allowance,
    safety margin). The final safety check does the same on the finished G-code.

    ``z_from``: first slicer height to check (default: the first pass's top; its own layers lie
    between the flat start and a printable top, so they clear the head by construction).
    Returns ``{"worst_mm": .., "layer_z": .., "at": [x, y]}`` for the worst layer (worst 0 if
    every layer clears).

    A layer only changes the cells it adds to, and a column past its last knot that has reached
    the surface never changes again, so each layer is worked out over the cells that still can;
    :class:`~anyplanar.geometry.clearance.LayerReach` measures the head over it."""
    from ..geometry.clearance import LayerReach

    g = f.target.grid
    X, Y = g.centers()
    valid = np.isfinite(S)
    Sf = np.where(valid, S, 0.0)
    h = f.nominal_h
    z0 = f.z_top_slicer if z_from is None else z_from
    top = float(np.nanmax(f.to_slicer(X[valid], Y[valid], S[valid]))) if valid.any() else z0
    k0 = int(math.floor(z0 / h + 1e-9))
    out = {"worst_mm": 0.0, "layer_z": None, "at": None}
    if not valid.any():
        return out
    warp = _Warp(f, X, Y)
    zr = np.minimum(Sf, warp.real(k0 * h))  # the top of what is printed, layer by layer
    reach = LayerReach(head, g.res, allowance, S.shape)
    reach.H[...] = np.where(valid, zr, 0.0)
    reach.refresh()
    rows, cols = np.flatnonzero(valid.any(axis=1)), np.flatnonzero(valid.any(axis=0))
    ur0, ur1, uc0, uc1 = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1  # the cells that can still rise
    for k in range(k0 + 1, int(math.ceil(top / h - 1e-9)) + 1):
        v = k * h
        sl = (slice(ur0, ur1), slice(uc0, uc1))
        P = warp.real(v, sl)
        zn = np.minimum(Sf[sl], P)
        vs = valid[sl]
        active = vs & (zn > zr[sl] + 1e-6)
        zr[sl] = zn
        reach.H[sl] = np.where(vs, zn, 0.0)
        reach.refresh(ur0, ur1, uc0, uc1)
        if active.any():
            ra, ca = np.flatnonzero(active.any(axis=1)), np.flatnonzero(active.any(axis=0))
            r0, r1, c0, c1 = ur0 + ra[0], ur0 + ra[-1], uc0 + ca[0], uc0 + ca[-1]
            found = reach.worst(zr, active[ra[0]:ra[-1] + 1, ca[0]:ca[-1] + 1], r0, r1, c0, c1, out["worst_mm"])
            if found is not None:
                val, ri, ci = found
                out = {"worst_mm": val, "layer_z": round(k * h, 3),
                       "at": [round(float(X[ri, ci]), 2), round(float(Y[ri, ci]), 2)]}
        live = vs & ~((v > warp.last[sl]) & (P >= Sf[sl]))
        if not live.any():
            break
        lr, lc = np.flatnonzero(live.any(axis=1)), np.flatnonzero(live.any(axis=0))
        ur0, ur1, uc0, uc1 = ur0 + lr[0], ur0 + lr[-1] + 1, uc0 + lc[0], uc0 + lc[-1] + 1
    return out


def build_field(S: HeightField, head, allowance: float, nominal_h: float, h_min: float, h_max: float,
                first_layer_h: float = 0.2, smooth_sigma_mm: float = 0.0, max_passes: int = 2,
                check_tol: float = 0.05, skin_mm: float = 0.0, **plan_kw) -> ColumnRampField:
    """The layer field for upper envelope ``S``: pass 1 as :func:`build_column_ramp`, then the
    passes :func:`plan_passes` adds, each ``layers`` slicer layers tall over its region.

    A plan with more than one pass is followed layer by layer (:func:`plan_clearance`); if the
    head wouldn't clear what is printed, the last pass is dropped and the rest planned again,
    down to the single pass."""
    from ..geometry.clearance import printable_envelope

    if plan_kw.get("envelope") is None:  # every plan starts from it
        plan_kw["envelope"] = printable_envelope(S.z, S.grid.res, head, allowance)
    dropped = None
    while True:
        f = _build_field(S, head, allowance, nominal_h, h_min, h_max, first_layer_h, smooth_sigma_mm,
                         max_passes, skin_mm, **plan_kw)
        if dropped is not None:
            f.report["dropped_passes"] = dropped
        if f.passes <= 1:
            return f
        chk = plan_clearance(f, S.z, head, allowance)
        f.report["plan_check"] = chk
        if chk["worst_mm"] <= check_tol:
            return f
        dropped = {"passes": f.passes, "plan_check": chk}
        max_passes = f.passes - 1


def _build_field(S: HeightField, head, allowance: float, nominal_h: float, h_min: float, h_max: float,
                 first_layer_h: float, smooth_sigma_mm: float, max_passes: int, skin_mm: float = 0.0,
                 **plan_kw) -> ColumnRampField:
    tops, regions, info = plan_passes(S.z, S.grid.res, head, allowance, nominal_h, h_min, h_max,
                                      max_passes=max_passes, skin=skin_mm, **plan_kw)
    f = build_column_ramp(HeightField(S.grid, tops[0]), nominal_h, h_min, h_max, first_layer_h, smooth_sigma_mm,
                          skin_mm=skin_mm)
    if len(tops) > 1 and f.skin < skin_mm - 1e-6:
        # a part too thin for the whole skin under its first pass: plan the later passes for the
        # skin it does hold, so the top is the same all over
        f2 = _build_field(S, head, allowance, nominal_h, h_min, h_max, first_layer_h, smooth_sigma_mm,
                          max_passes, f.skin, **plan_kw)
        f2.report["skin_target_mm"] = float(skin_mm)
        return f2
    if smooth_sigma_mm > 0 and len(tops) > 1:  # later passes start from the (smoothed) top of pass 1
        tops[0] = f.target.z
    stages, below = [], f.target.z
    jmin, jmax = h_min / nominal_h, h_max / nominal_h
    for k in range(1, len(tops)):
        R = regions[k]
        full = info[k - 1]["layers"] * nominal_h
        th = np.where(R, np.clip(tops[k] - below, 0.0, None), 0.0)
        th = np.nan_to_num(th, nan=0.0)
        # The pass's layers all fit at h_min or more where it is thick enough for them; on its
        # sloping rim it keeps only as many as fit at h_min, each ending where it meets the
        # surface. Not where anything is still printed above it (a later pass, or what no pass
        # reaches): there it keeps its full height, so in slicer space the next tier starts at
        # the same height everywhere and is printed after this one.
        more = np.isfinite(S.z) & (S.z - tops[k] > 0.05)
        if k + 1 < len(tops):
            more |= regions[k + 1]
        b = np.where(R, np.where(more, full, np.minimum(full, th / jmin)), 0.0)
        stages.append((th, b))
        on = R & (b > 1e-9)
        # the layers under this pass's share of the skin (the share itself is at J = 1); a pass
        # on top takes its share first, so this is a bound for the passes below the last
        sk = split_skin(f.skin, th.shape, [(th, b)], jmin, jmax)[1]
        low = on & (b - sk > 1e-6)
        J = np.where(low, (th - sk) / np.where(low, b - sk, 1.0), np.nan)
        info[k - 1].update({"J_min": round(float(np.nanmin(J)), 3) if low.any() else None,
                            "J_max": round(float(np.nanmax(J)), 3) if low.any() else None,
                            "skin_mm": round(float(sk[on].max()), 3) if on.any() else 0.0,
                            "rim_mm2": round(float(np.sum(on & (b < full - 1e-6)) * S.grid.res ** 2), 1)})
        below = np.where(R, below + th, below)
    if stages:
        f = ColumnRampField(f.target, f.z_base, f.z_top_slicer, f.nominal_h, dict(f.report), stages,
                            skin=f.skin, jmin=f.jmin, jmax=f.jmax)
    final = f.top.z
    f.report.update(passes=len(tops), stages=info,
                    layers_total=int(f.report["band_layers"] + sum(i["layers"] for i in info)),
                    top_max=float(np.nanmax(final)) if np.isfinite(final).any() else 0.0)
    return f
