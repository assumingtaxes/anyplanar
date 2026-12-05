# anyplanar

**Non-planar top surfaces from any 3MF, for a stock Bambu Lab P1S (0.4 mm nozzle, PLA).**
Export a part from Fusion 360, and anyplanar bends the top layers so they follow the curved surface (no
stair-stepping) where the P1S toolhead can physically reach, then hands the job back as a normal
`.gcode.3mf` you send from Bambu Studio.

> **Status: app ready to try, nothing printed yet.** The full loop (analyse → squash → slice → bend back →
> polish → collision check) runs end to end in the app, tested with PrusaSlicer standing in for Bambu Studio.
> The Bambu Studio hand-off and a real print are the next milestone ([docs/09-app.md](docs/09-app.md#what-has-and-hasnt-been-verified)).

## Use the app (no command line)

![anyplanar after analysing a dome](docs/img/app_review.jpg)

1. **Drop a model** (3MF / STL / OBJ). Green areas will print smooth; orange ones are out of the print
   head's reach and get edge polishing.
2. Press **Make it smooth**. anyplanar has your own Bambu Studio slice it in the background with the stock
   P1S 0.4 / PLA Basic settings, bends the layers into curves, and checks every move against the P1S head.
3. Press **Open in Bambu Studio**, then **Print plate**, as usual.

**Download:** open the [latest release](https://github.com/assumingtaxes/anyplanar/releases/latest) and, under
**Assets**, pick `anyplanar-setup-windows.exe` (Windows), `anyplanar-macos-apple-silicon.zip` /
`anyplanar-macos-intel.zip` (Mac) or `anyplanar-linux.tar.gz`. (The "Source code" downloads are for developers.)
Or run it from source with `pip install -e ".[app]"` then `anyplanar-app`. Guide, troubleshooting and
how it's built: **[docs/09-app.md](docs/09-app.md)**.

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
| the desktop app (use, troubleshoot, how it's built) | [docs/09-app.md](docs/09-app.md) |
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
pytest -q                                    # 38 tests, ~45 s
anyplanar-app                                # the desktop app (browser tab without pywebview)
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
  engine.py    jobs: create → analyze → prepare → finish (shared by app, CLI and Bambu hook)
  safety.py    replays the finished G-code against the physical P1S head
  postprocess.py  Bambu Studio post-processing hook
  app/         launcher.py (window / browser) · server.py (local API) · web/ (page, three.js viewer)
  integrations/bambu_studio.py   find Bambu Studio, CLI slice, open files, editable project
  io/          threemf.py (3MF read/write) · meshio.py (STL/OBJ) · gcode.py (parse/emit) · bambu.py (.gcode.3mf repack)
  geometry/    heightfield.py (top-surface raster) · clearance.py (toolhead model, envelope, rotation)
  layers/      field.py (real z ↔ slicer z, Jacobian)
  toolpath/    warp.py (refine/warp/unwarp) · zaa.py (Z anti-aliasing) · toy_slicer.py (sim only)
  planning/    feed.py (Z-speed / volumetric caps)
  sim/         deposition.py · metrics.py
  slicer.py    Bambu Studio / OrcaSlicer CLI wrapper   cli.py   testmodels.py
data/          printers · toolheads · filaments · process · gcode templates · vendor profiles · models · references
docs/          00–08 + decisions/ (ADRs) + img/
scripts/       fetch_vendor_profiles.py · extract_gcode_templates.py · make_test_models.py · demo_report.py
tests/         38 tests
packaging/     PyInstaller spec, Windows installer, smoke test (.github/workflows/build-app.yml builds it)
```

## Next steps

Done since v0: the end-to-end loop with a real slicer, automatic rotation, ZAA chained on the residual,
the final collision check, and the desktop app.

1. Run the app against a real Bambu Studio install (CLI slice, `--curr_bed_type`, the editable project and
   its post-processing hook) and fix whatever differs from the source code it was written from.
2. Measure the real P1S toolhead (tip flat, sock, duct heights) and print the ramp coupon rotated 90°
   ([docs/07-validation-plan.md](docs/07-validation-plan.md)).
3. Multi-patch / QP layer field to reach more of steep parts like the rim (M2).

## Licence

Not chosen yet — see [ADR 0003](docs/decisions/0003-licensing.md) (AGPL-3.0 recommended).
`data/vendor/bambustudio/` and `data/gcode/*.tpl` are Bambu Studio files under AGPL-3.0, and
`data/toolheads/bambu_p1s_stock.json` is derived from PancakeSlicer data (AGPL-3.0).
