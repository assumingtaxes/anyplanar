# 07 — Validation plan (before and during the first real prints)

**Status: nothing has been printed yet.** All numbers in the docs come from simulation. Treat the toolhead
model as unverified until §1 is done.

## 0. Safety checklist (every non-planar job)

- [ ] `anyplanar inspect` run; `conformal_fraction_of_top` and `clamped_volume_mm3` read and understood.
- [ ] Head model: until calibration is done use the default directional model with its margin raised to
      1.0 mm (`"collision_margin_mm"` in `data/toolheads/bambu_p1s_stock.json`). The **conservative** model
      (`toolhead_models.conservative` = Bambu's own 4.2 mm / r 68 mm keep-out) is the zero-risk option, but it
      only allows ≈4 mm of relief under the whole head, so it clamps most of the coupons.
- [ ] Preview the final G-code in Bambu Studio (open `.gcode.3mf` → preview): no layer jumps, travels above the
      part, first layers identical to a normal slice.
- [ ] Max Z in the file ≤ part height + 2 mm; X/Y inside the plate; soft endstops are OFF on Bambu firmware,
      so this check is ours.
- [ ] Watch the first non-planar layer in person (camera is not enough); hand near the stop button.
- [ ] Silicone sock fitted (it's part of the model); nozzle clean (a blob adds height).

## 1. Toolhead measurement (calibration item #1)

Goal: replace the PancakeSlicer estimate in `data/toolheads/bambu_p1s_stock.json`.

1. **Tip flat diameter:** print a single 0.2 mm line on glass/tape, then lower the cold nozzle on carbon
   paper / Prussian blue; measure the imprint with calipers or a phone macro photo next to a scale.
2. **Cone + sock + duct heights:** home, `G1 Z10`, put a stack of feeler gauges / 1-2-3 block under each
   feature, jog Z down (`G1 Z…` in 0.1 mm steps from the Bambu Studio device tab) until a 0.1 mm shim drags;
   record z per feature at the corresponding XY offset. Repeat for left duct, right duct, front, rear.
3. **Directional probe coupon (I1):** `data/models/` will get `clearance_ribs.3mf` (M1): ribs of height 1–8 mm
   at offsets 6–30 mm in ±X and ±Y; a conformal pass at decreasing clearance; first scuff = measured clearance.
4. Update the JSON, set `calibrated: true`, add the date and method to `meta`.

## 2. Slope / relief coupons (`data/models/`)

| model | tests | expected |
|---|---|---|
| `ramp.3mf` (14° × 50 mm) | X-rise vs Y-rise (print twice, rotated 0° and 90°) | 90° fully conformal (0 mm³ clamped in sim); 0° clamped near the top (1267 mm³ in sim) |
| `slope_steps.3mf` (2/5/10/15/20/30° ramps, 2 mm rise each) | where conformal breaks down | conformal ≤ ≈12° in X, more in Y |
| `wave.3mf` (±2 mm sine) | smoothness, flow at varying thickness | no terraces; no over/under extrusion bands |
| `dome.3mf` (6 mm sag) | duct reach on a closed shape | rim stepping where clamped (14 % in sim) |
| `rim.3mf` (sunglass-like arch + half-round crown) | curved layers on the arch + ZAA on the crown | arch smooth; crown improves only with ZAA residual (M2) |

Measure: photo under raking light (same setup every time), and a depth profile with a dial indicator on a
line, or a phone LiDAR / photogrammetry scan → compare to the CAD surface (`sim/metrics.py`).

## 3. Flow coupons

Single-layer conformal skins at constant thickness t ∈ {0.08, 0.12, 0.16, 0.20, 0.24, 0.28} over a printed
wedge: weigh each (±0.01 g) against the expected mass from E; look for gaps (under) or ridges (over).
Fit the E(t) correction (I5) if the error exceeds ±5 %.

## 4. Simulation metrics (CI)

Tracked by `scripts/demo_report.py` → `docs/img/demo_results.json`:

| part | relief | clamped (P1S estimate) | clamped (Bambu cylinder) | RMS planar | RMS warped |
|---|---|---|---|---|---|
| wave | 4.0 mm | 0 mm³ | 2.6 mm³ | 0.092 | 0.030 |
| dome | 6.0 mm | 355 mm³ (14 % of top) | 1069 mm³ | 0.088 | 0.061 |
| rim | 5.9 mm | 443 mm³ (27 %) | 740 mm³ | 0.096 | 0.100 |
| slope_steps | 9.5 mm | 26 mm³ | 1856 mm³ | — | — |

Regression rule: a change may not increase clamped volume or warped RMS on any part without an ADR.

## 5. First-print sequence

1. `ramp.3mf` rotated 90°, default head with 1.0 mm margin, PLA Basic, textured PEI → expect a fully conformal top.
2. Same at 0° → see the duct limit.
3. `wave.3mf` → smoothness + flow.
4. Calibrate the head (§1), switch to the calibrated model, re-run `dome`.
5. Your own Fusion 360 part.
