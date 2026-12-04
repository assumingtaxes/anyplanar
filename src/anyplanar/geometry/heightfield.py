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
    is always matched by an up-facing one on a closed mesh, so it is just a speed-up)."""
    tri = mesh.triangles()
    if upward_only:
        n = mesh.face_normals()
        tri = tri[n[:, 2] > 1e-9]
    if grid is None:
        grid = Grid.around(mesh.bounds[:, :2], res)
    zbuf = np.full(grid.shape, -np.inf)
    # Process triangles one at a time but vectorised over the cells of their bbox.
    xs0, ys0 = grid.x0 + 0.5 * res, grid.y0 + 0.5 * res
    for t in tri:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = t
        det = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(det) < 1e-14:
            continue  # vertical / degenerate triangle: its edges are covered by neighbours
        j0 = max(int(np.floor((min(ax, bx, cx) - xs0) / res)), 0)
        j1 = min(int(np.ceil((max(ax, bx, cx) - xs0) / res)), grid.nx - 1)
        i0 = max(int(np.floor((min(ay, by, cy) - ys0) / res)), 0)
        i1 = min(int(np.ceil((max(ay, by, cy) - ys0) / res)), grid.ny - 1)
        if j1 < j0 or i1 < i0:
            continue
        px = xs0 + np.arange(j0, j1 + 1) * res
        py = ys0 + np.arange(i0, i1 + 1) * res
        PX, PY = np.meshgrid(px, py)
        l1 = ((by - cy) * (PX - cx) + (cx - bx) * (PY - cy)) / det
        l2 = ((cy - ay) * (PX - cx) + (ax - cx) * (PY - cy)) / det
        l3 = 1.0 - l1 - l2
        eps = -1e-9
        inside = (l1 >= eps) & (l2 >= eps) & (l3 >= eps)
        if not inside.any():
            continue
        zz = np.where(inside, l1 * az + l2 * bz + l3 * cz, -np.inf)
        sub = zbuf[i0:i1 + 1, j0:j1 + 1]
        np.maximum(sub, zz, out=sub)
    z = np.where(np.isfinite(zbuf), zbuf, np.nan)
    return HeightField(grid, z)


def footprint(hf: HeightField) -> np.ndarray:
    """Boolean mask of columns that contain material."""
    return ~np.isnan(hf.z)
