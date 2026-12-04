# ADR 0002 — Python + NumPy/SciPy first, height-field (raster) geometry

- Status: accepted (v0)
- Date: 2026-12-04

## Context
The core operations are rasterising meshes, grayscale morphology, small QPs and text processing of G-code.

## Decision
Python ≥ 3.10 with NumPy/SciPy/Shapely; geometry on regular grids (0.25 mm planning, finer for checks).
No compiled extension until profiling shows a need.

## Consequences
- + Fast to iterate; SciPy's 1-D min/max filters make the box-decomposed morphology O(N) per component.
- + Easy to test against brute force.
- − Grid resolution limits accuracy (planning error ≤ r·max slope; conservative rounding is used everywhere).
- − Multi-valued tops (mushrooms) need per-patch processing (M2).
- Revisit if a 0.05 mm verification grid on a full plate exceeds ~1 min (candidate: numba or a Rust core).
