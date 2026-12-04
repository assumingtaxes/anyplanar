# anyplanar

**Non-planar top surfaces from any 3MF, for a stock Bambu Lab P1S (0.4 mm nozzle, PLA).**
Export a part from Fusion 360, and anyplanar bends the top layers so they follow the curved surface (no
stair-stepping) where the P1S toolhead can physically reach, then hands the job back as a normal
`.gcode.3mf` you send from Bambu Studio.

> **Status: v0, simulation only. Nothing has been printed with it yet.** The research, data, and the core
> geometry are done and tested. The first real slice and print is milestone M1 ([roadmap](docs/08-roadmap.md)).

![planar vs warped layers on a dome](docs/img/cross_section_dome.png)

## Start here

| if you want… | read |
|---|---|
| the idea in plain language | [docs/00-overview.md](docs/00-overview.md) |
| every known method (papers, slicers, ZAA, FullControl) | [docs/01-research-survey.md](docs/01-research-survey.md) |
| the P1S limits, file format, how to send jobs | [docs/02-bambu-p1s.md](docs/02-bambu-p1s.md) |
| the error math (why gentle slopes look worst) | [docs/03-stairstep-math.md](docs/03-stairstep-math.md) |
| how the system is built / the algorithms | [docs/04-architecture.md](docs/04-architecture.md), [docs/05-algorithms.md](docs/05-algorithms.md) |
| what's new compared with existing tools | [docs/06-innovation.md](docs/06-innovation.md) |
| how to test safely on a real printer | [docs/07-validation-plan.md](docs/07-validation-plan.md) |
| what to build next | [docs/08-roadmap.md](docs/08-roadmap.md), [docs/decisions/](docs/decisions/) |
| the data (printer, toolhead, filament, profiles, test parts) | [data/README.md](data/README.md) |

## Want smooth tops on your P1S *today*?

These exist already and are covered in the survey:
1. **OrcaSlicer 2.4 → Z anti-aliasing (Z contouring)** — one checkbox; removes sub-layer jaggies at any slope.
2. **fich-l/OrcaSlicer-Nonplanar** — non-planar top shells, verified up to 12° / 5 mm on a P1S.
3. **PancakeSlicer** — conformal top layers with a directional head model.

anyplanar targets what those don't do: a measured, directional head model; rotating the part for the head;
optimising the layers against the real clearance; curved layers *plus* ZAA on whatever is left; Z-axis speed
and flow planning; and a simulation/benchmark loop ([docs/06-innovation.md](docs/06-innovation.md)).

## How it works (one paragraph)

Read the 3MF → rasterise the top surface as a height field → compute the **printable envelope** (the highest
surface the P1S head can trace without the cone, silicone sock or fan ducts touching the part — exact grayscale
morphology with a directional head model) → build a **layer field** that maps real z to "slicer z" so the
envelope becomes flat → warp the mesh → slice it with the **stock** Bambu Studio / OrcaSlicer P1S profile →
**unwarp** the G-code (bend layers back, scale extrusion by local layer thickness, cap Z speed to 20 mm/s and
flow to 21 mm³/s) → swap the G-code into the sliced `.gcode.3mf` (uppercase MD5) → Send from Bambu Studio.

## Quickstart (development)

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,viz]"
pytest -q                                    # 22 tests, ~25 s
```

```bash
anyplanar inspect data/models/dome.3mf       # relief, slopes, how much the P1S head can follow
```

```bash
anyplanar plan data/models/wave.3mf -o out/  # out/warped.3mf + field.npz + plan.json
```

Slice `out/warped.3mf` in Bambu Studio or OrcaSlicer with the P1S 0.4 profile **and the overrides listed in
`out/plan.json`** (arc fitting off, ironing off, ≥ 4 top shells), export the plate as `.gcode.3mf`, then:

```bash
anyplanar unwarp out/warped.gcode.3mf --field out/field.npz -o out/wave_nonplanar.gcode.3mf
```

Open the result in Bambu Studio, check the preview, and **Send**. ⚠️ Untested on hardware: read the safety
checklist in [docs/07-validation-plan.md](docs/07-validation-plan.md) first.

Regenerate the figures and numbers below:

```bash
python scripts/demo_report.py
```

## What the simulation shows so far

Toy raster slicer + bead-top deposition model on a 0.25 mm grid, P1S head estimate
(`docs/img/demo_results.json`). Use these to compare strategies, not to predict print quality.

| part | top relief | RMS top error, planar | RMS, anyplanar v0 | why |
|---|---|---|---|---|
| wave (±2 mm sine) | 4.0 mm | 0.092 mm | **0.030 mm** (3× better) | fully inside the head's reach |
| dome (6 mm sag, Ø60) | 6.0 mm | 0.088 mm | **0.061 mm** | 14 % of the top is out of reach of the fan ducts |
| sunglass-like rim | 5.9 mm | 0.096 mm | 0.100 mm (no gain) | half-round crown is 34–65° steep → needs ZAA on the residual (M2) |

**Orientation matters:** the P1S ducts sit left and right of the nozzle. A 14° ramp rising left-to-right has
1267 mm³ the head can't follow; rotated 60–90° (rising front-to-back) it has **0 mm³**.

![P1S clearance map](docs/img/p1s_clearance_map.png)

## Repository layout

```
src/anyplanar/
  io/          threemf.py (3MF read/write) · gcode.py (parse/emit) · bambu.py (.gcode.3mf repack)
  geometry/    heightfield.py (top-surface raster) · clearance.py (toolhead model, envelope, rotation)
  layers/      field.py (real z ↔ slicer z, Jacobian)
  toolpath/    warp.py (refine/warp/unwarp) · zaa.py (Z anti-aliasing) · toy_slicer.py (sim only)
  planning/    feed.py (Z-speed / volumetric caps)
  sim/         deposition.py · metrics.py
  slicer.py    Bambu Studio / OrcaSlicer CLI wrapper   cli.py   testmodels.py
data/          printers · toolheads · filaments · process · gcode templates · vendor profiles · models · references
docs/          00–08 + decisions/ (ADRs) + img/
scripts/       fetch_vendor_profiles.py · extract_gcode_templates.py · make_test_models.py · demo_report.py
tests/         22 tests
```

## Next steps

1. Get an OrcaSlicer / Bambu Studio CLI into the dev environment and run plan → slice → unwarp end-to-end (M1).
2. Measure the real P1S toolhead (tip flat, sock, duct heights) and print the ramp coupon rotated 90°.
3. Chain ZAA on the residual after unwarp; add automatic rotation to `plan` (M2).

## Licence

Not chosen yet — see [ADR 0003](docs/decisions/0003-licensing.md) (AGPL-3.0 recommended).
`data/vendor/bambustudio/` and `data/gcode/*.tpl` are Bambu Studio files under AGPL-3.0, and
`data/toolheads/bambu_p1s_stock.json` is derived from PancakeSlicer data (AGPL-3.0).
