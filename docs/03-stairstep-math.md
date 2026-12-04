# 03 — The geometry of stair-stepping (error model)

Implemented in `src/anyplanar/sim/metrics.py`; plotted by `scripts/demo_report.py`.

## Planar layers on a sloped surface

Surface slope φ from horizontal, layer height h, rectangular-bead approximation:

| quantity | formula | h = 0.2 mm: φ = 5° | 10° | 20° | 45° | 80° |
|---|---|---|---|---|---|---|
| cusp height (max normal deviation) | δ = h·cos φ = h·\|n_z\| | 0.199 | 0.197 | 0.188 | 0.141 | 0.035 |
| terrace (contour-line) spacing | w = h / tan φ | 2.29 mm | 1.13 | 0.55 | 0.20 | 0.035 |
| mean roughness of the sawtooth | Ra ≈ δ / 4 | 0.050 | 0.049 | 0.047 | 0.035 | 0.009 |

(An exactly flat surface aligned with a layer has no cusp: the formula's φ → 0 limit is a terrace of infinite width.)

**Why shallow slopes look worst:** δ is maximal *and* the terraces are millimetres wide, i.e. well above the
eye's resolution at arm's length; on steep walls the steps shrink below the bead width and disappear into the
normal wall texture.

**Why that's lucky:** a 3-axis printer can follow a surface conformally only where it is shallow (the nozzle
cone, sock and ducts limit the slope). The region where curved layers are *possible* is exactly the region
where planar terracing is *worst*. Steeper surfaces are left to ZAA, which works at any slope but only removes
the sub-layer part of the error.

## What each technique leaves behind

| technique | residual vertical error | limited by |
|---|---|---|
| planar | uniform in [0, h) (floor model) or ±h/2 (mid-plane slicing) | — |
| adaptive layer height | uniform in [0, h_local) | min layer height (0.08), print time |
| ZAA | ≈ bead-shape error; offsets limited to ±h/2 (Orca: [−(h−min_z), +min_z]) | flow response, Z accel on fine dither |
| conformal top layers | ≈ 0 on the surface itself; mesh faceting; bead crown ripple | head clearance (envelope), min/max layer thickness |
| conformal + ZAA on residual (anyplanar target) | ≈ 0 inside the envelope; ZAA residual outside | both |

## Nozzle-flat drag ("plowing")

The nozzle tip has a flat of radius r_f. Printing a conformal layer of thickness t on slope φ, the uphill edge
of the flat sits r_f·tan φ above the bead centre; it plows into the previous layer when

  r_f · tan φ > t  ⇔  φ > atan(t / r_f)

| r_f | t = 0.12 | t = 0.2 | t = 0.28 |
|---|---|---|---|
| 0.30 mm (PancakeSlicer P1S estimate) | 21.8° | 33.7° | 43.0° |
| 0.55 mm (fich-l Ø1.1 mm estimate) | 12.3° | 20.0° | 27.0° |

Some plowing is benign (it irons), but it shifts material. The envelope computation includes it automatically
(the layer allowance term, [05-algorithms.md §2](05-algorithms.md)); the r_f measurement is calibration item #1.

## Simulated surface error (v0 demo, `docs/img/demo_results.json`)

![error maps](img/error_maps_wave.png)

Wave part: planar RMS 0.092 mm → warped 0.030 mm. The remaining 0.03 mm is mostly the deposition model's
lateral bead-top approximation on slopes, not the warp (the warp maps the slicer's flat top layer exactly onto
the envelope; round-trip error is 1e-15 mm in tests).
