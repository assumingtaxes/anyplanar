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
                max_iter: int = 20, fine=None) -> Mesh:
    """Split edges longer than ``max_edge`` until none remain (optionally only edges touching
    the z-band ``z_range``). Conforming: neighbours always share split vertices.

    ``fine = (needs_detail, edge)``: edges whose ends or midpoint ``needs_detail(x, y)`` flags
    are split down to ``edge`` instead (where the warp bends sharply sideways)."""
    V = mesh.vertices.copy()
    F = mesh.faces.copy()
    for _ in range(max_iter + (int(math.ceil(math.log2(max_edge / fine[1]))) if fine else 0)):
        e = np.stack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]], axis=1)  # (M,3,2)
        ek = np.sort(e, axis=2).reshape(-1, 2)
        uniq, inv = np.unique(ek, axis=0, return_inverse=True)
        inv = inv.reshape(-1, 3)
        L = np.linalg.norm(V[uniq[:, 0]] - V[uniq[:, 1]], axis=1)
        limit = np.full(len(uniq), float(max_edge))
        hot = None
        if fine is not None:
            needs, edge = fine
            a, b = V[uniq[:, 0]], V[uniq[:, 1]]
            mid = 0.5 * (a + b)
            hot = needs(a[:, 0], a[:, 1]) | needs(b[:, 0], b[:, 1]) | needs(mid[:, 0], mid[:, 1])
            limit[hot] = float(edge)
        long_ = L > limit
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
        if hot is not None:
            # an edge too long for the detail zone splits its triangle's longest edge (which may
            # be short enough for its own place): bisecting the longest keeps the shapes sound
            cand |= (long_ & hot)[inv].any(axis=1)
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


def subdivide(moves: list[Move], max_seg: float):
    """Split every move into ``n = ceil(xy_length / max_seg)`` equal pieces, all at once.

    Returns ``n`` (pieces per move), the piece end points ``P`` (``n + 1`` rows per move,
    concatenated) and ``first``, the row in ``P`` where each move's points start."""
    a = np.array([(m.x0, m.y0, m.z0, m.x1, m.y1, m.z1) for m in moves], float).reshape(-1, 6)
    if max_seg > 0:
        n = np.maximum(1, np.ceil(np.hypot(a[:, 3] - a[:, 0], a[:, 4] - a[:, 1]) / max_seg)).astype(int)
    else:
        n = np.ones(len(a), int)
    owner = np.repeat(np.arange(len(a)), n + 1)
    first = np.cumsum(n + 1) - (n + 1)
    t = (np.arange(owner.size) - first[owner]) / n[owner]
    P = a[owner, :3] + (a[owner, 3:] - a[owner, :3]) * t[:, None]
    return n, P, first


def unwarp_gcode(lines: list[Line], field, max_seg: float = 0.5, only_layers_after: int = 0,
                 plate: tuple[float, float] | None = None,
                 keep_flow: frozenset[str] = frozenset({"Ironing"})) -> list[Line]:
    """Return a new program with every move (after ``only_layers_after``) mapped to real space.

    Same result as calling :func:`unwarp_moves` on each move, but the field is sampled once for
    the whole program (per-move sampling dominated the run time). With ``plate`` (its X and Y
    size), points off the build plate keep the slicer's height: they are the printer's own manoeuvres (Bambu's timelapse parking at
    X-13, the wiper, the chute), not part of the print. A move the mapping leaves unchanged is kept
    exactly as the slicer wrote it. Moves of a ``keep_flow`` feature keep the slicer's flow instead
    of scaling it with the layer thickness: ironing only fills the top's fine gaps, which don't
    get deeper where the layers under it do."""
    sel = [i for i, ln in enumerate(lines)
           if ln.move is not None and ln.move.layer >= only_layers_after
           and max(ln.move.z0, ln.move.z1) > field.z_base]  # planar core stays untouched
    if not sel:
        return list(lines)
    moves = [lines[i].move for i in sel]
    n, P, first = subdivide(moves, max_seg)
    off = np.zeros(len(P), bool)
    if plate is not None:
        off = (P[:, 0] < 0) | (P[:, 0] > plate[0]) | (P[:, 1] < 0) | (P[:, 1] > plate[1])
    zr = np.where(off, P[:, 2], field.to_real(P[:, 0], P[:, 1], P[:, 2]))
    piece_owner = np.repeat(np.arange(len(moves)), n)
    k0 = first[piece_owner] + (np.arange(piece_owner.size) - (np.cumsum(n) - n)[piece_owner])
    mid = 0.5 * (P[k0] + P[k0 + 1])
    e = np.array([m.e for m in moves], float)
    scale = (e > 0) & np.array([m.feature not in keep_flow for m in moves], bool)
    J = np.where(scale[piece_owner], field.jacobian(mid[:, 0], mid[:, 1], mid[:, 2]), 1.0)
    J = np.where(off[k0] & off[k0 + 1], 1.0, J)
    changed = np.zeros(len(moves), bool)
    np.logical_or.at(changed, np.repeat(np.arange(len(moves)), n + 1), np.abs(zr - P[:, 2]) > 1e-9)
    np.logical_or.at(changed, piece_owner, np.abs(J - 1.0) > 1e-12)
    pe = (e[piece_owner] / n[piece_owner] * J).tolist()
    X, Y, Zr = P[:, 0].tolist(), P[:, 1].tolist(), zr.tolist()
    out: list[Line] = []
    j = 0  # index into sel / moves
    piece = 0
    for i, ln in enumerate(lines):
        if j >= len(sel) or i != sel[j]:
            out.append(ln)
            continue
        m, f = moves[j], int(first[j])
        if not changed[j]:
            out.append(ln)
            piece += int(n[j])
            j += 1
            continue
        for k in range(int(n[j])):
            a, b = f + k, f + k + 1
            s = replace(m, x0=X[a], y0=Y[a], z0=Zr[a], x1=X[b], y1=Y[b], z1=Zr[b], e=pe[piece])
            out.append(Line(ln.raw if k == 0 else "", s, modified=True))
            piece += 1
        j += 1
    return out
