"""Parametric, watertight test parts whose ideal top surface is known analytically.

Each part is a "height-field solid": a (u, v) parameter square mapped to an XY region, a
flat bottom at z = 0 and a top z = top(x, y). Because the true surface is known exactly we
can measure surface error of any slicing strategy without CAD noise.

    dome        cylinder with a spherical-cap top (the classic Ahlers et al. demo)
    wave        square block with a sinusoidal top (mixed slopes, saddles)
    slope_steps calibration coupon: plateaus joined by ramps of 2..30 deg
    rim         sunglass-like curved bar: an arc in plan, arched along its length and
                half-round across its width (the motivating use case)
    ramp        plain wedge rising along +X (direction-dependent clearance probe)
    corrugated  strip of small waves side by side, like corrugated sheet (fine texture)
"""

from __future__ import annotations

import math
from typing import Callable

import numpy as np

from .io.threemf import Mesh


def heightfield_solid(xy_map: Callable[[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]],
                      top: Callable[[np.ndarray, np.ndarray], np.ndarray],
                      nu: int, nv: int, name: str = "") -> Mesh:
    u, v = np.meshgrid(np.linspace(0, 1, nu + 1), np.linspace(0, 1, nv + 1), indexing="ij")
    x, y = xy_map(u, v)
    zt = top(x, y)
    n_side = (nu + 1) * (nv + 1)
    V = np.vstack([np.c_[x.ravel(), y.ravel(), zt.ravel()], np.c_[x.ravel(), y.ravel(), np.zeros(n_side)]])
    idx = np.arange(n_side).reshape(nu + 1, nv + 1)
    a, b, c, d = idx[:-1, :-1].ravel(), idx[1:, :-1].ravel(), idx[1:, 1:].ravel(), idx[:-1, 1:].ravel()
    top_f = np.r_[np.c_[a, b, c], np.c_[a, c, d]]
    bot_f = top_f[:, ::-1] + n_side
    # boundary loop in parameter space (counter-clockwise in (u, v))
    loop = np.r_[idx[:, 0], idx[-1, 1:], idx[-2::-1, -1], idx[0, -2:0:-1]]
    nxt = np.roll(loop, -1)
    side_f = np.r_[np.c_[loop, nxt + n_side, nxt], np.c_[loop, loop + n_side, nxt + n_side]]
    F = np.r_[top_f, bot_f, side_f].astype(np.int64)
    mesh = Mesh(V, F, name)
    # make orientation outward regardless of the mapping's handedness
    tri = mesh.triangles()
    vol = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6.0
    if vol < 0:
        mesh.faces = mesh.faces[:, ::-1].copy()
    return mesh


def _disk_map(cx: float, cy: float, r: float):
    def f(u, v):
        s, t = 2 * u - 1, 2 * v - 1  # square -> disk, no pole (elliptical grid mapping)
        return cx + r * s * np.sqrt(1 - t * t / 2), cy + r * t * np.sqrt(1 - s * s / 2)
    return f


def dome(radius: float = 30.0, wall: float = 5.0, sag: float = 6.0, n: int = 96) -> Mesh:
    R = (radius ** 2 + sag ** 2) / (2 * sag)  # sphere radius of the cap
    def top(x, y):
        rr = np.minimum(x * x + y * y, radius * radius)
        return wall + np.sqrt(R * R - rr) - (R - sag)
    return heightfield_solid(_disk_map(0, 0, radius), top, n, n, "dome")


def wave(size: float = 60.0, base: float = 5.0, amp: float = 2.0, period: float = 40.0, n: int = 120) -> Mesh:
    def xy(u, v):
        return (u - 0.5) * size, (v - 0.5) * size
    def top(x, y):
        return base + amp * np.sin(2 * math.pi * x / period) * np.cos(2 * math.pi * y / period)
    return heightfield_solid(xy, top, n, n, "wave")


def slope_steps(angles_deg=(2, 5, 10, 15, 20, 30), ramp_len: float = 12.0, flat_len: float = 6.0,
                width: float = 20.0, base: float = 3.0, rise: float = 2.0, n_per_mm: float = 2.0) -> Mesh:
    """Plateau, ramp(angle) of height ``rise`` (or shorter ramp), plateau, ... along X."""
    xs, zs = [0.0], [base]
    z = base
    for a in angles_deg:
        xs.append(xs[-1] + flat_len); zs.append(z)
        run = min(ramp_len, rise / math.tan(math.radians(a)))
        z += run * math.tan(math.radians(a))
        xs.append(xs[-1] + run); zs.append(z)
    xs.append(xs[-1] + flat_len); zs.append(z)
    length = xs[-1]
    nu = int(length * n_per_mm)
    def xy(u, v):
        return u * length, (v - 0.5) * width
    def top(x, y):
        return np.interp(x, xs, zs)
    return heightfield_solid(xy, top, nu, max(4, int(width * n_per_mm / 4)), "slope_steps")


def rim(radius: float = 70.0, sweep_deg: float = 80.0, width: float = 8.0, base: float = 2.0,
        arch: float = 4.0, crown: float = 2.0, n: int = 160) -> Mesh:
    """Sunglass-frame-like bar: annular sector in plan, arched lengthwise, rounded crosswise."""
    half = math.radians(sweep_deg) / 2
    def xy(u, v):
        th = -half + u * 2 * half
        r = radius - width / 2 + v * width
        return r * np.sin(th), r * np.cos(th) - radius
    def top(x, y):
        th = np.arctan2(x, y + radius)
        r = np.hypot(x, y + radius)
        d = np.clip((r - radius) / (width / 2), -1, 1)  # -1..1 across the bar
        along = 1 - (th / half) ** 2  # 1 in the middle, 0 at the ends
        return base + arch * along + crown * np.sqrt(np.clip(1 - d * d, 0, 1))
    return heightfield_solid(xy, top, n, max(8, n // 8), "rim")


def ramp(angle_deg: float = 10.0, length: float = 50.0, width: float = 30.0, base: float = 2.0,
         n_per_mm: float = 1.0) -> Mesh:
    """Wedge rising along +X: the simplest probe of direction-dependent head clearance."""
    t = math.tan(math.radians(angle_deg))
    def xy(u, v):
        return u * length, (v - 0.5) * width
    def top(x, y):
        return base + x * t
    return heightfield_solid(xy, top, max(4, int(length * n_per_mm)), max(4, int(width * n_per_mm)), "ramp")


def corrugated(waves: int = 10, period: float = 5.0, depth: float = 0.6, width: float = 30.0,
               base: float = 3.0, n_per_mm: float = 8.0) -> Mesh:
    """``waves`` crests in a row along X, ``depth`` from trough to crest, a trough at each end.

    The steepest flank is atan(pi * depth / period): 20.7 deg for 0.6 mm deep 5 mm waves, inside the
    21.8 deg the analysis grid allows along X and Y (docs/05-algorithms.md, 2.3).
    """
    length = waves * period
    def xy(u, v):
        return u * length, (v - 0.5) * width
    def top(x, y):
        return base + 0.5 * depth * (1 - np.cos(2 * math.pi * x / period))
    return heightfield_solid(xy, top, int(round(length * n_per_mm)), 8, "corrugated")


ALL = {"dome": dome, "wave": wave, "slope_steps": slope_steps, "rim": rim, "ramp": ramp,
       "corrugated": corrugated}
