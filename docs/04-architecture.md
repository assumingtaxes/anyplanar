# 04 — Architecture

## Design principles

1. **Reuse the stock slicer for everything planar.** Walls, infill, seams, supports, cooling, start/end G-code,
   Bambu metadata: OrcaSlicer / Bambu Studio already do this well and are tuned for the P1S. anyplanar only
   owns the geometry transform and the G-code post-pass. (ADR [0001](decisions/0001-warp-slice-unwarp.md).)
2. **Height fields first.** Every "is this printable" question in a 3-axis machine is a question about the
   highest material under the head, i.e. a 2.5-D height field. Rasterising lets us use exact, fast grayscale
   morphology instead of mesh–mesh collision tests. (ADR [0002](decisions/0002-python-first.md).)
3. **Measure the head, don't guess it.** The toolhead is data (`data/toolheads/*.json`), directional, with a
   margin, and flagged `calibrated: false` until measured ([07](07-validation-plan.md) §1).
4. **Simulation before plastic.** Every stage has a metric; the CLI refuses to emit G-code that fails the
   collision check (planned M3 gate).
5. **Bambu-native output.** Final artefact is a `.gcode.3mf` the printer accepts (swap `plate_1.gcode` in a
   real sliced package + uppercase MD5), sendable from Bambu Studio, SD or LAN.

## Pipeline

```mermaid
flowchart TD
  subgraph IN[Input]
    A1[3MF from Fusion 360 / CAD<br/>io/threemf.py]:::done
    A2[STEP → tessellate<br/>planned M5]:::plan
  end
  subgraph AN[Analysis]
    B1[Upper-envelope height field S<br/>geometry/heightfield.py]:::done
    B2[Toolhead model + clearance C<br/>geometry/clearance.py]:::done
    B3[Best Z rotation<br/>clearance.best_rotation]:::done
    B4[Printable envelope T<br/>printable_envelope]:::done
  end
  subgraph FIELD[Layer field]
    C1[Column ramp v0<br/>layers/field.py]:::done
    C2[Optimised field v1:<br/>QP on T, multi-patch, time-ordered<br/>planned M2]:::plan
  end
  subgraph SL[Slice]
    D1[Refine + warp mesh<br/>toolpath/warp.py]:::done
    D2[OrcaSlicer / Bambu Studio CLI<br/>slicer.py]:::part
    D3[Toy raster slicer<br/>simulation only]:::done
  end
  subgraph POST[Post-process]
    E1[Parse G-code, linearise arcs<br/>io/gcode.py]:::done
    E2[Unwarp + flow ×J<br/>warp.unwarp_gcode]:::done
    E3[ZAA on residual R = S − T<br/>toolpath/zaa.py]:::part
    E4[Travel lift via safe_nozzle_z<br/>planned M3]:::plan
    E5[Feed limits Z / volumetric<br/>planning/feed.py]:::done
  end
  subgraph VER[Verify]
    F1[Deposition sim + RMS error<br/>sim/]:::done
    F2[Time-ordered collision check<br/>planned M3]:::plan
  end
  subgraph OUT[Output]
    G1[.gcode.3mf repack<br/>io/bambu.py]:::done
    G2[Bambu Studio Send / SD / LAN]:::ext
  end
  A1 --> B1
  A2 -.-> B1
  B1 --> B3 --> B4
  B2 --> B3
  B2 --> B4
  B4 --> C1
  B4 -.-> C2
  C1 --> D1
  C2 -.-> D1
  D1 --> D2 --> E1
  D1 --> D3 --> E1
  E1 --> E2 --> E3 --> E4 --> E5 --> F1 --> F2 --> G1 --> G2
  classDef done fill:#d9f2d9,stroke:#2b7a2b
  classDef part fill:#fff3c4,stroke:#a68a00
  classDef plan fill:#eeeeee,stroke:#888,stroke-dasharray:4 3
  classDef ext fill:#dde8ff,stroke:#3355aa
```

Green = implemented and tested; yellow = implemented but not yet exercised end-to-end (needs the slicer binary
or the residual wiring); grey = planned.

## Repository map

| path | role | status |
|---|---|---|
| `src/anyplanar/io/threemf.py` | 3MF read (components, production-extension paths, units, build transforms), core 3MF write | ✅ tested |
| `src/anyplanar/io/gcode.py` | G-code parse (G90/91, M82/83, G92, Bambu + Prusa annotations, G2/G3 linearisation), emit (verbatim passthrough of untouched lines) | ✅ tested |
| `src/anyplanar/io/bambu.py` | `.gcode.3mf` plate listing, read, header patch, repack with uppercase MD5 | ✅ tested (synthetic package) |
| `src/anyplanar/geometry/heightfield.py` | grid, upper-envelope z-buffer rasteriser, sampling, slope | ✅ |
| `src/anyplanar/geometry/clearance.py` | directional toolhead model, component decomposition, `safe_nozzle_z` (dilation), `printable_envelope` (iterated erosion), rotation search | ✅ tested vs brute force |
| `src/anyplanar/layers/field.py` | `ColumnRampField` real↔slicer z map, Jacobian, feasibility report | ✅ |
| `src/anyplanar/toolpath/warp.py` | red/green conforming refinement, mesh warp, G-code unwarp with flow scaling | ✅ |
| `src/anyplanar/toolpath/zaa.py` | sub-layer Z offsets + E scaling on selected features | ✅ unit; not yet chained after unwarp |
| `src/anyplanar/toolpath/toy_slicer.py` | raster "slicer" for simulation without a binary | ✅ sim only |
| `src/anyplanar/planning/feed.py` | Z-speed and volumetric feed caps on modified moves | ✅ |
| `src/anyplanar/sim/` | bead-top deposition model, cusp/terrace metrics | ✅ |
| `src/anyplanar/slicer.py` | Bambu Studio / OrcaSlicer CLI wrapper | ⚠️ untested (no binary in CI) |
| `src/anyplanar/cli.py` | `anyplanar inspect | plan | unwarp` | ✅ inspect/plan tested |
| `data/` | printer, toolhead, filament, process, G-code templates, vendor profiles, test models | see [data/README.md](../data/README.md) |
| `scripts/` | vendor profile fetch/flatten, template extraction, test-model generation, demo report | ✅ |
| `tests/` | 22 tests, ~25 s | ✅ |

## Data flow & file contracts

```
part.3mf ──plan──▶ out/warped.3mf      (mesh in slicer space; slice this with the stock P1S profile)
                   out/field.npz       (Grid + T + z_base + z_top_slicer; everything unwarp needs)
                   out/plan.json       (field report: z_base, Z′, band layers, J/t range, feasible; + slicer overrides)
warped.gcode.3mf ──unwarp --field──▶ part.nonplanar.gcode.3mf   (same package, plate_1.gcode swapped)
```

- **Coordinates:** everything is in *plate* coordinates (mm, origin at the front-left of the build plate)
  until the final emit. Bambu's `extruder_offset` (Y − 2) is already applied by the slicer in its G-code, so
  unwarp operates in G-code coordinates and the field must be built in the same frame: `plan` stores the grid in
  the frame the warped mesh is placed in, and the slicer is run with `--arrange 0` so it does not move the part.
  (⚠️ to verify on the first real slice: if Bambu Studio recentres the part, `unwarp` must read the object's
  placement from `Metadata/plate_1.json` / `model_settings.config` and shift the field.)
- **E is relative** throughout (Bambu requires M83); `emit(absolute_e=True)` exists for other firmware.
- **Untouched lines are emitted verbatim**, so everything the slicer wrote (M73 progress, M991 layer notify,
  M624/M625 object labels, timelapse) survives.

## Where each method from the survey fits

| method ([01](01-research-survey.md)) | anyplanar stage | status |
|---|---|---|
| CurviSlicer / conical slicing warp→slice→unwarp | `plan` + `unwarp` | ✅ v0 (column ramp) |
| QuickCurve / CurviSlicer optimised field | layer field v1 | planned M2 |
| PancakeSlicer / fich-l top-layer projection | equivalent to field with band = top shells | covered by v0 when band ≈ top shells |
| ZAA (Song 2017, Orca 2.4 ContourZ) | post-pass on residual | ✅ unit, wiring M2 |
| Ahlers / Zhao surface fitting & collision checks | `safe_nozzle_z`, envelope | ✅ (morphology instead of mesh tests) |
| Adaptive layer height | complementary — use Orca's variable layer height on the planar part | via slicer |
| FullControl direct toolpaths | out of scope (design tool); FC lattice export for calibration coupons | maybe M4 |
| 5-axis / rotary (S4, RotBot) | out of scope on a P1S | — |

## Extension points

- **New printer:** add `data/printers/<name>.json` + `data/toolheads/<name>.json` (+ templates). Nothing in the
  code is P1S-specific except the defaults the CLI loads.
- **New field algorithm:** implement `to_slicer(x, y, z)`, `to_real(x, y, z′)`, `jacobian(x, y, z′)` and
  `save/load` — `warp_mesh` and `unwarp_gcode` only use that interface.
- **New slicer:** anything that writes Bambu/Prusa-style `;TYPE:`/`; FEATURE:` + layer annotations parses; the
  only hard requirement is linear or XY-arc moves (no helical arcs inside the warped band).
