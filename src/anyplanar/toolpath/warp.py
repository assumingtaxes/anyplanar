"""Warp -> slice -> unwarp.

1. :func:`refine_mesh` splits long edges (conforming red/green refinement) so that a linear
   triangle is still a good approximation after the non-linear vertical warp.
2. :func:`warp_mesh` maps every vertex ``z -> z'`` with a layer field. The warped mesh is
   handed to a stock slicer (OrcaSlicer / Bambu Studio CLI with the real P1S profile), which
   then produces perimeters, infill, skins, seams, supports, Bambu headers, etc. for free.
3. :func:`unwarp_gcode` maps the slicer's G-code back: every move is resampled to short
   segments, each vertex gets ``z = field.to_real(x, y, z')``, and extrusion is scaled by the
   Jacobian ``J = dz/dz'`` (real layer thickness / nominal layer thickness) so bead
   cross-sections stay right.
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from ..io.gcode import Line, Move
from ..io.threemf import Mesh


def refine_mesh(mesh: Mesh, max_edge: float, z_range: tuple[float, float] | None = None,
                max_iter: int = 20) -> Mesh:
    """Split edges longer than ``max_edge`` until none remain (optionally only edges touching
    the z-band ``z_range``). Conforming: neighbours always share split vertices."""
    V = mesh.vertices.copy()
    F = mesh.faces.copy()
    for _ in range(max_iter):
        e = np.stack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]], axis=1)  # (M,3,2)
        ek = np.sort(e, axis=2).reshape(-1, 2)
        uniq, inv = np.unique(ek, axis=0, return_inverse=True)
        inv = inv.reshape(-1, 3)
        L = np.linalg.norm(V[uniq[:, 0]] - V[uniq[:, 1]], axis=1)
        long_ = L > max_edge
        if z_range is not None:
            zlo, zhi = z_range
            zmax = np.maximum(V[uniq[:, 0], 2], V[uniq[:, 1], 2])
            zmin = np.minimum(V[uniq[:, 0], 2], V[uniq[:, 1], 2])
            long_ &= (zmax >= zlo) & (zmin <= zhi)
        if not long_.any():
            break
        # mark only each triangle's longest edge (keeps shapes reasonable), plus any edge
        # already marked by a neighbour -> conforming
        tri_L = L[inv]
        longest = np.argmax(tri_L, axis=1)
        mark = np.zeros(len(uniq), bool)
        cand = long_[inv[np.arange(len(F)), longest]]
        mark[inv[np.arange(len(F)), longest][cand]] = True
        mid_index = np.full(len(uniq), -1)
        mids = np.nonzero(mark)[0]
        mid_index[mids] = len(V) + np.arange(len(mids))
        V = np.vstack([V, 0.5 * (V[uniq[mids, 0]] + V[uniq[mids, 1]])])
        m = mid_index[inv]  # (M,3) midpoint index for edges (v0v1, v1v2, v2v0) or -1
        newF = []
        for (a, b, c), (mab, mbc, mca) in zip(F, m):
            k = int(mab >= 0) + int(mbc >= 0) + int(mca >= 0)  # numpy bools would OR, not add
            if k == 0:
                newF.append((a, b, c))
            elif k == 3:
                newF += [(a, mab, mca), (mab, b, mbc), (mca, mbc, c), (mab, mbc, mca)]
            elif k == 1:
                if mab >= 0:
                    newF += [(a, mab, c), (mab, b, c)]
                elif mbc >= 0:
                    newF += [(a, b, mbc), (a, mbc, c)]
                else:
                    newF += [(a, b, mca), (mca, b, c)]
            else:  # two edges split: rotate so the unsplit edge is (c, a)
                if mca < 0:
                    newF += [(a, mab, c), (mab, mbc, c), (mab, b, mbc)]
                elif mab < 0:
                    newF += [(b, mbc, a), (mbc, mca, a), (mbc, c, mca)]
                else:
                    newF += [(c, mca, b), (mca, mab, b), (mca, a, mab)]
        F = np.array(newF, dtype=np.int64)
    return Mesh(V, F, mesh.name, dict(mesh.meta))


def warp_mesh(mesh: Mesh, field) -> Mesh:
    V = mesh.vertices.copy()
    V[:, 2] = field.to_slicer(V[:, 0], V[:, 1], V[:, 2])
    return Mesh(V, mesh.faces.copy(), mesh.name, dict(mesh.meta))


def unwarp_moves(m: Move, field, max_seg: float, scale_e: bool = True) -> list[Move]:
    """Map one slicer-space move to real-space sub-moves."""
    n = max(1, int(math.ceil(m.xy_length / max_seg))) if max_seg > 0 else 1
    t = np.linspace(0.0, 1.0, n + 1)
    xs = m.x0 + (m.x1 - m.x0) * t
    ys = m.y0 + (m.y1 - m.y0) * t
    zs = m.z0 + (m.z1 - m.z0) * t
    zr = field.to_real(xs, ys, zs)
    if scale_e and m.e > 0:
        J = field.jacobian(0.5 * (xs[:-1] + xs[1:]), 0.5 * (ys[:-1] + ys[1:]), 0.5 * (zs[:-1] + zs[1:]))
    else:
        J = np.ones(n)
    out = []
    for k in range(n):
        out.append(replace(m, x0=xs[k], y0=ys[k], z0=zr[k], x1=xs[k + 1], y1=ys[k + 1], z1=zr[k + 1],
                           e=float(m.e / n * J[k])))
    return out


def unwarp_gcode(lines: list[Line], field, max_seg: float = 0.5, only_layers_after: int = 0) -> list[Line]:
    """Return a new program with every move (after ``only_layers_after``) mapped to real space."""
    out: list[Line] = []
    for ln in lines:
        m = ln.move
        if m is None or m.layer < only_layers_after:
            out.append(ln)
            continue
        # moves that stay entirely below the warped band are untouched (planar core)
        if max(m.z0, m.z1) <= field.z_base:
            out.append(ln)
            continue
        subs = unwarp_moves(m, field, max_seg)
        for i, s in enumerate(subs):
            out.append(Line(ln.raw if i == 0 else "", s, modified=True))
    return out
