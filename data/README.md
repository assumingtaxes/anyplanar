# data/ — everything the system needs, machine-readable

All lengths in mm, speeds in mm/s unless a key says otherwise. Coordinates: plate frame (origin front-left of
the build plate, +X right, +Y to the rear, +Z up) unless stated.

| path | what | source / provenance | licence |
|---|---|---|---|
| `printers/bambu_p1s_0.4.json` | normalised P1S 0.4 machine spec: build volume, motion limits, bed exclude area, `extruder_offset` 0×2, nozzle height 4.2, retraction, clearances, which toolhead models to use, template paths, firmware notes | flattened Bambu Studio system profile + docs in [docs/02-bambu-p1s.md](../docs/02-bambu-p1s.md) | facts; values from Bambu Studio (AGPL-3.0) |
| `toolheads/bambu_p1s_stock.json` | **directional** toolhead lower boundary (tip flat, cone, boxes for sock, clip, ducts, fan, housing, carriage, gantry), margin 0.5 mm, `calibrated: false` | dimensions follow PancakeSlicer `engine/resources/nonplanar/heads/bambu-p1s.json` (photo/CAD estimate), simplified | derived from AGPL-3.0 data |
| `toolheads/bambu_keepout_cylinder.json` | Bambu's own conservative model: nothing above 4.2 mm within r = 68 mm | Bambu Studio `nozzle_height`, `extruder_clearance_max_radius` | facts |
| `filaments/bambu_pla_basic.json` | Bambu PLA Basic @ P1S 0.4: 220 °C, bed 55 °C, flow 0.98, 21 mm³/s, fan, density | flattened Bambu Studio filament profile | facts |
| `process/nonplanar_defaults.json` | anyplanar's own defaults: h 0.2, t ∈ [0.08, 0.28], grid resolutions, layer allowance, ZAA settings, speed caps, **slicer overrides for the warped slice** (arc fitting off, ironing off, ≥4 top shells, 2 walls, monotonic lines, Normal Lift) | this project | project licence |
| `gcode/p1s_0.4_{start,end,layer_change,time_lapse}.gcode.tpl` | verbatim P1S G-code templates with a provenance header | Bambu Studio `resources/profiles/BBL/machine/*template*.json` via `scripts/extract_gcode_templates.py` | **AGPL-3.0** (Bambu Lab) |
| `vendor/bambustudio/` | upstream machine/process/filament JSON for P1S 0.4 + their `inherits` chain; `flattened/{machine,process,filament}.json` ready for `--load-settings` | `scripts/fetch_vendor_profiles.py --ref master` (see `SOURCE.txt`) | **AGPL-3.0** (Bambu Lab) |
| `models/*.3mf` | parametric test parts: `dome`, `wave`, `rim` (sunglass-like), `slope_steps` (2–30°), `ramp` (14°), `corrugated` (5 mm waves) | `scripts/make_test_models.py` (`src/anyplanar/testmodels.py`) | project licence |
| `references/sources.md` | categorised index of every paper, repo, profile and community source used | — | — |

## Regenerating

```bash
python scripts/fetch_vendor_profiles.py --ref master     # needs network: raw.githubusercontent.com
python scripts/extract_gcode_templates.py
python scripts/make_test_models.py
python scripts/demo_report.py                            # docs/img/*.png + demo_results.json
```

## Status of each number

- **Measured on a real P1S:** none yet.
- **Official (Bambu profiles/source):** motion limits, nozzle height 4.2, clearance radii, extruder offset,
  filament temperatures/flow/volumetric limit, templates.
- **Estimated (needs calibration):** every box and the cone in `toolheads/bambu_p1s_stock.json`, tip flat
  radius 0.3 mm (fich-l uses Ø1.1 mm — they disagree). See [docs/07-validation-plan.md](../docs/07-validation-plan.md) §1.
- **Project choices:** everything in `process/nonplanar_defaults.json`.
