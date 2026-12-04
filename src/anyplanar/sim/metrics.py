"""Surface-quality metrics for layered surfaces.

Stair-stepping model (rectangular beads): a surface with slope angle ``phi`` from horizontal,
printed in planar layers of height ``h``, gets terraces of rise ``h`` and run ``h / tan(phi)``.

* cusp height (max normal deviation)    delta = h * cos(phi)          (= h * |n_z|)
* terrace (contour line) spacing           w = h / tan(phi)
* mean roughness of the sawtooth          Ra ~= delta / 4

Shallow slopes are the worst case visually: at phi = 5 deg and h = 0.2 mm the deviation is
~0.2 mm with terraces 2.3 mm apart, i.e. the contour-map look. Steep walls have tiny steps.
This is exactly complementary to what a 3-axis printer can follow non-planarly (shallow
slopes only), which is why a hybrid of conformal layers + Z-anti-aliasing covers almost all
of the visible error.
"""

from __future__ import annotations

import numpy as np


def cusp_height(h: float, slope_deg) -> np.ndarray:
    phi = np.radians(np.asarray(slope_deg, float))
    return h * np.abs(np.cos(phi)) * (phi > 1e-9)  # an exactly flat, layer-aligned top has no cusp


def terrace_spacing(h: float, slope_deg) -> np.ndarray:
    phi = np.radians(np.asarray(slope_deg, float))
    with np.errstate(divide="ignore"):
        return np.where(phi > 1e-9, h / np.tan(phi), np.inf)


def planar_surface_error(surface: np.ndarray, h: float, first_layer: float = 0.2) -> np.ndarray:
    """Vertical error of a planar-sliced top surface vs the ideal one (per heightmap cell).

    A planar slicer prints a column up to the highest layer top that fits under the surface
    (``floor`` model; mid-plane slicing would give a symmetric +-h/2 error instead)."""
    layers = np.floor((surface - first_layer) / h + 1e-9) * h + first_layer
    return surface - layers


def rms(a: np.ndarray) -> float:
    a = a[~np.isnan(a)]
    return float(np.sqrt(np.mean(a * a))) if a.size else float("nan")
