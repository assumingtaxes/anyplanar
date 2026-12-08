"""Height fields on a regular XY grid.

A 3-axis printer can only ever touch the part from above, so the part's *upper envelope*
``S(x, y) = max { z : (x, y, z) in part }`` is the surface every non-planar method fights
over. We rasterise it with a small numpy z-buffer (no ray-tracing dependency).

Grid convention: cell (i, j) has centre ``(x0 + (j + 0.5) * res, y0 + (i + 0.5) * res)``;
arrays are indexed ``[iy, ix]`` (row = y). Cells outside the part are ``NaN``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import map_coordinates

from ..io.threemf import Mesh


@dataclass
class Grid:
    x0: float
    y0: float
    res: float
    nx: int
    ny: int

    @classmethod
    def around(cls, bounds_xy: np.ndarray, res: float, pad: float = 2.0) -> "Grid":
        lo = np.floor((bounds_xy[0] - pad) / res) * res
        hi = np.ceil((bounds_xy[1] + pad) / res) * res
        nx, ny = (np.round((hi - lo) / res).astype(int))
        return cls(float(lo[0]), float(lo[1]), float(res), int(nx), int(ny))

    @property
    def shape(self) -> tuple[int, int]:
        return (self.ny, self.nx)

    def centers(self) -> tuple[np.ndarray, np.ndarray]:
        xs = self.x0 + (np.arange(self.nx) + 0.5) * self.res
        ys = self.y0 + (np.arange(self.ny) + 0.5) * self.res
        return np.meshgrid(xs, ys)

    def to_index(self, x, y):
        """Continuous (fractional) row/col index for world coordinates."""
        return (np.asarray(y) - self.y0) / self.res - 0.5, (np.asarray(x) - self.x0) / self.res - 0.5


@dataclass
class HeightField:
    grid: Grid
    z: np.ndarray  # (ny, nx), NaN = no material in this column

    def sample(self, x, y, order: int = 1, fill: float = np.nan) -> np.ndarray:
        """Bilinear (order=1) or bicubic (order=3) sample at world XY; NaN-safe at the border."""
        r, c = self.grid.to_index(x, y)
        valid = ~np.isnan(self.z)
        zf = np.where(valid, self.z, 0.0)
        val = map_coordinates(zf, [np.atleast_1d(r), np.atleast_1d(c)], order=order, mode="nearest")
        w = map_coordinates(valid.astype(float), [np.atleast_1d(r), np.atleast_1d(c)], order=1, mode="constant")
        out = np.where(w > 0.999, val, fill)
        return out.reshape(np.shape(x)) if np.ndim(x) else out[0]

    def slope_deg(self) -> np.ndarray:
        """Surface slope angle from horizontal in degrees (NaN outside)."""
        gy, gx = np.gradient(self.z, self.grid.res)
        return np.degrees(np.arctan(np.hypot(gx, gy)))


def rasterize_upper_envelope(mesh: Mesh, res: float = 0.1, grid: Grid | None = None,
                             upward_only: bool = False) -> HeightField:
    """Z-buffer the mesh from above. ``upward_only`` ignores down-facing triangles (their max
    is always matched by an up-facing one on a closed mesh, so it is just a speed-up).

    Vectorised: triangles are bucketed by the size of their cell bounding box and each bucket is
    rasterised for all of its triangles at once; only very large triangles are looped."""
    tri = mesh.triangles()
    if upward_only:
        n = mesh.face_normals()
        tri = tri[n[:, 2] > 1e-9]
    if grid is None:
        grid = Grid.around(mesh.bounds[:, :2], res)
    res = grid.res
    zbuf = np.full(grid.ny * grid.nx, -np.inf)
    if len(tri) == 0:
        return HeightField(grid, np.full(grid.shape, np.nan))
    xs0, ys0 = grid.x0 + 0.5 * res, grid.y0 + 0.5 * res
    ax, ay, az = tri[:, 0, 0], tri[:, 0, 1], tri[:, 0, 2]
    bx, by, bz = tri[:, 1, 0], tri[:, 1, 1], tri[:, 1, 2]
    cx, cy, cz = tri[:, 2, 0], tri[:, 2, 1], tri[:, 2, 2]
    det = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
    ok = np.abs(det) > 1e-14  # vertical / degenerate triangles are covered by their neighbours
    j0 = np.clip(np.floor((np.minimum(np.minimum(ax, bx), cx) - xs0) / res), 0, None).astype(np.int64)
    j1 = np.clip(np.ceil((np.maximum(np.maximum(ax, bx), cx) - xs0) / res), None, grid.nx - 1).astype(np.int64)
    i0 = np.clip(np.floor((np.minimum(np.minimum(ay, by), cy) - ys0) / res), 0, None).astype(np.int64)
    i1 = np.clip(np.ceil((np.maximum(np.maximum(ay, by), cy) - ys0) / res), None, grid.ny - 1).astype(np.int64)
    ok &= (j1 >= j0) & (i1 >= i0)
    span = np.maximum(j1 - j0, i1 - i0) + 1
    k_edges = [1, 2, 3, 4, 6, 8, 10, 12, 14, 16, 20, 24, 28, 32, 40, 48, 56, 64]
    lo = 0
    for k in k_edges:
        sel = np.nonzero(ok & (span > lo) & (span <= k))[0]
        lo = k
        if len(sel) == 0:
            continue
        oj, oi = np.meshgrid(np.arange(k), np.arange(k))
        oj, oi = oj.ravel(), oi.ravel()
        chunk = max(1, 4_000_000 // (k * k))
        for c0 in range(0, len(sel), chunk):
            s = sel[c0:c0 + chunk]
            J = j0[s, None] + oj[None, :]
            I = i0[s, None] + oi[None, :]
            inb = (J <= j1[s, None]) & (I <= i1[s, None])
            PX = xs0 + J * res
            PY = ys0 + I * res
            d = det[s, None]
            l1 = ((by[s, None] - cy[s, None]) * (PX - cx[s, None]) + (cx[s, None] - bx[s, None]) * (PY - cy[s, None])) / d
            l2 = ((cy[s, None] - ay[s, None]) * (PX - cx[s, None]) + (ax[s, None] - cx[s, None]) * (PY - cy[s, None])) / d
            l3 = 1.0 - l1 - l2
            eps = -1e-9
            inside = inb & (l1 >= eps) & (l2 >= eps) & (l3 >= eps)
            if not inside.any():
                continue
            zz = l1 * az[s, None] + l2 * bz[s, None] + l3 * cz[s, None]
            np.maximum.at(zbuf, (I * grid.nx + J)[inside], zz[inside])
    zb = zbuf.reshape(grid.shape)
    for t in np.nonzero(ok & (span > k_edges[-1]))[0]:  # huge triangles (big flat CAD faces)
        px = xs0 + np.arange(j0[t], j1[t] + 1) * res
        py = ys0 + np.arange(i0[t], i1[t] + 1) * res
        PX, PY = np.meshgrid(px, py)
        l1 = ((by[t] - cy[t]) * (PX - cx[t]) + (cx[t] - bx[t]) * (PY - cy[t])) / det[t]
        l2 = ((cy[t] - ay[t]) * (PX - cx[t]) + (ax[t] - cx[t]) * (PY - cy[t])) / det[t]
        l3 = 1.0 - l1 - l2
        inside = (l1 >= -1e-9) & (l2 >= -1e-9) & (l3 >= -1e-9)
        zz = np.where(inside, l1 * az[t] + l2 * bz[t] + l3 * cz[t], -np.inf)
        sub = zb[i0[t]:i1[t] + 1, j0[t]:j1[t] + 1]
        np.maximum(sub, zz, out=sub)
    z = np.where(np.isfinite(zb), zb, np.nan)
    return HeightField(grid, z)


def footprint(hf: HeightField) -> np.ndarray:
    """Boolean mask of columns that contain material."""
    return ~np.isnan(hf.z)
