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
exceeding the bounds. The general, multi-patch, time-ordered field (a QP like CurviSlicer's
restricted to vertical warps) is specified in docs/05-algorithms.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import distance_transform_edt, gaussian_filter

from ..geometry.heightfield import HeightField


def _fill_nearest(a: np.ndarray) -> np.ndarray:
    mask = np.isnan(a)
    if not mask.any():
        return a
    if mask.all():
        return np.zeros_like(a)
    idx = distance_transform_edt(mask, return_distances=False, return_indices=True)
    return a[tuple(idx)]


@dataclass
class ColumnRampField:
    target: HeightField  # T(x, y), NaN outside the part
    z_base: float  # z_b: start of the warped band (real == slicer space below it)
    z_top_slicer: float  # Z': the flat plane T maps to in slicer space
    nominal_h: float  # slicer layer height h
    report: dict = field(default_factory=dict)

    def __post_init__(self):
        self._T = _fill_nearest(self.target.z.copy())  # extend laterally so walls map smoothly

    # --- sampling helpers -------------------------------------------------------------
    def T_at(self, x, y) -> np.ndarray:
        """Envelope height, extended outward from the grid edge (nearest value) so every XY on
        the plate has a well-defined, monotone mapping."""
        g = self.target.grid
        x = np.clip(np.asarray(x, float), g.x0 + 0.5 * g.res, g.x0 + (g.nx - 0.5) * g.res)
        y = np.clip(np.asarray(y, float), g.y0 + 0.5 * g.res, g.y0 + (g.ny - 0.5) * g.res)
        hf = HeightField(g, self._T)
        return np.asarray(hf.sample(x, y, order=1, fill=np.nan))

    def _scale(self, T):
        return (T - self.z_base) / (self.z_top_slicer - self.z_base)  # = J inside the band

    # --- the warp ---------------------------------------------------------------------
    def to_slicer(self, x, y, z) -> np.ndarray:
        """Real z -> slicer z'."""
        x, y, z = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float), np.asarray(z, float))
        T = self.T_at(x, y)
        J = self._scale(T)
        band = self.z_base + (z - self.z_base) / J
        above = self.z_top_slicer + (z - T)
        return np.where(z <= self.z_base, z, np.where(z <= T, band, above))

    def to_real(self, x, y, zs) -> np.ndarray:
        """Slicer z' -> real z."""
        x, y, zs = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float), np.asarray(zs, float))
        T = self.T_at(x, y)
        J = self._scale(T)
        band = self.z_base + (zs - self.z_base) * J
        above = T + (zs - self.z_top_slicer)
        return np.where(zs <= self.z_base, zs, np.where(zs <= self.z_top_slicer, band, above))

    # --- persistence (plan -> slice -> unwarp may run in separate processes) -----------
    def save(self, path) -> None:
        g = self.target.grid
        np.savez_compressed(path, T=self.target.z, grid=np.array([g.x0, g.y0, g.res, g.nx, g.ny], float),
                            params=np.array([self.z_base, self.z_top_slicer, self.nominal_h], float))

    @classmethod
    def load(cls, path) -> "ColumnRampField":
        from ..geometry.heightfield import Grid
        d = np.load(path)
        x0, y0, res, nx, ny = d["grid"]
        zb, zt, h = d["params"]
        return cls(HeightField(Grid(float(x0), float(y0), float(res), int(nx), int(ny)), d["T"]),
                   float(zb), float(zt), float(h))

    def jacobian(self, x, y, zs) -> np.ndarray:
        """dz/dz' (real layer thickness / slicer layer thickness) at slicer-space points."""
        x, y, zs = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float), np.asarray(zs, float))
        J = self._scale(self.T_at(x, y))
        inside = (zs > self.z_base) & (zs <= self.z_top_slicer)
        return np.where(inside, J, 1.0)


def build_column_ramp(target: HeightField, nominal_h: float, h_min: float, h_max: float,
                      first_layer_h: float = 0.2, smooth_sigma_mm: float = 0.0) -> ColumnRampField:
    """Choose z_b (as high as possible) and Z' so that J stays in [h_min/h, h_max/h].

    With D = T_max - T_min and band height B = T_min - z_b, feasibility requires
    ``B >= D * J_min / (J_max - J_min)`` (see docs/05-algorithms.md §2.3).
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
    # snap z_b down onto a slicer layer boundary so the planar core is unaffected
    z_b = np.floor((tmin - B_needed) / nominal_h) * nominal_h
    feasible = True
    floor_z = first_layer_h
    if z_b < floor_z:
        z_b = floor_z
        feasible = (tmin - z_b) >= B_needed - 1e-9
    B = tmin - z_b
    # Z' - z_b must lie in [(B + D)/jmax, B/jmin]; take the geometric mean of the bounds
    lo, hi = (B + D) / jmax, B / jmin if jmin > 0 else np.inf
    span = np.sqrt(lo * hi) if np.isfinite(hi) and hi >= lo else max(lo, 1e-6)
    # make the flat top land on a whole number of slicer layers
    n_layers = max(1, int(round(span / nominal_h)))
    z_top = z_b + n_layers * nominal_h
    fieldobj = ColumnRampField(HeightField(target.grid, T), float(z_b), float(z_top), nominal_h)
    J = fieldobj._scale(T)
    fieldobj.report = dict(
        feasible=bool(feasible and np.nanmin(J) >= jmin - 1e-6 and np.nanmax(J) <= jmax + 1e-6),
        z_base=float(z_b), z_top_slicer=float(z_top), band_layers=n_layers,
        target_min=tmin, target_max=tmax, J_min=float(np.nanmin(J)), J_max=float(np.nanmax(J)),
        t_min=float(np.nanmin(J) * nominal_h), t_max=float(np.nanmax(J) * nominal_h),
    )
    return fieldobj
