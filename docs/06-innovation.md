# 06 — Where the existing tools fall short, and what anyplanar adds

## What already exists (Dec 2026) — try these first

| tool | what it does on a P1S today | gap |
|---|---|---|
| **OrcaSlicer 2.4 "Z contouring / anti-aliasing"** | ZAA on top surfaces and walls, built in, one checkbox | sub-layer only; terraces > 1 layer remain on gentle slopes |
| **fich-l/OrcaSlicer-Nonplanar** (fork) | projects the top shells onto the surface; verified 12° / 5 mm on P1S | single global slope/height limit, isotropic; top shells only |
| **PancakeSlicer** | conformal top layers with a directional head model (incl. P1S JSON) | head model unmeasured; no rotation optimisation; no optimised field |
| **FullControl** (+ the CodePen splice in your screenshot) | hand-designed non-planar toolpaths | not for arbitrary CAD parts |
| CurviSlicer / QuickCurve (research) | optimised curved-layer fields | research code, Prusa-era printers, slope proxy for collisions |

## Gaps → anyplanar ideas

### G1. The head model is a guess, and it's anisotropic

Everyone uses either one max-slope number (12°) or an unmeasured box model. The P1S head is strongly
directional (ducts at |x| 10–24 mm, 5 mm above the tip; front/back open).
**anyplanar:** a directional, margin-carrying toolhead JSON + exact grayscale morphology (dilation/erosion
via box/disk decomposition, §2 of [05](05-algorithms.md)), and a **calibration print** that measures it (I1).

### G2. Nobody optimises orientation for the head

**anyplanar:** `best_rotation` — rotate the part about Z so long rises run front-to-back. 14° ramp: 1267 mm³
clamped → **0 mm³** at 60–90°. Cheap, big win, zero hardware risk. Next: include it in `plan` automatically,
and score with the time-ordered clearance (G3).

### G3. Fields are limited by a slope proxy, not the real geometry

CurviSlicer/QuickCurve constrain slope; fich-l clamps height. **anyplanar:** the envelope T is the exact
"what can this head trace" surface; v1 field optimises layers *against T with time-ordered clearance*
(earlier layers are lower than the final shape, so more is reachable), solved as a sparse QP with lazily
added constraints ([05](05-algorithms.md) §5).

### G4. Curved layers and ZAA are used separately

Curved layers fix the macro shape where reachable; ZAA fixes sub-layer error anywhere. **anyplanar:** relief
decomposition **S = T + R** — conformal layers follow T, ZAA polishes R (the clamped crown of the sunglass rim,
dome rim beyond the duct reach). Collision-safe because |dz| < t.

### G5. Z kinematics and flow are ignored

The P1S Z axis is 20 mm/s and 500 mm/s²; combined XYZ moves are clamped per axis by firmware, silently
changing speed and therefore extrusion pressure. **anyplanar:** explicit feed planning (Z-speed cap,
volumetric cap, planned Z-acceleration check) and E scaling by the field Jacobian; flow coupons to validate
the bead model at 0.08–0.28 mm.

### G6. CAD faceting shows up as ridges

Curved layers *follow* the mesh, so a coarse Fusion 360 export (facets every few degrees) becomes visible
facets in the top layer. **anyplanar:** fine-refine the export (Fusion "High" refinement / STEP → tessellate at
0.01 mm chord, M5), and smooth the height field T with a small Gaussian (`envelope_smoothing_sigma_mm`) before
building the field.

### G7. No closed-loop benchmark

Claims are made from photos. **anyplanar:** a deposition simulation + metrics (RMS top-surface error, clamped
volume, J range) on a fixed set of test parts (`data/models/`), plus physical coupons with a measurement
protocol ([07](07-validation-plan.md)).

## Genuinely new ideas worth prototyping

- **I1. Self-calibrating toolhead print.** A coupon with tapered ribs at known heights and spacings in X and
  Y; the printer prints conformal passes over them at decreasing clearance; the first scuff mark (or the
  "chirp" in the accelerometer if exposed) gives the real duct height per direction. Output → updates the
  toolhead JSON (`calibrated: true`).
- **I2. Clearance-aware print ordering.** For multi-patch parts, print patches in order of increasing
  envelope height and allow the head to pass over finished low patches — a scheduling problem on the patch
  adjacency graph using the dilation test.
- **I3. Dual-direction top layers.** Top-skin raster direction chosen per patch so the nozzle travels *along*
  the gradient's low-clearance axis (Y on the P1S), reducing duct sweep over high material.
- **I4. "Non-planar budget" in the design tool.** Report back to the designer (a Fusion 360 add-in or a
  simple viewer) which faces are reachable, with a heat-map of clamped height — designing for the head the
  way you design for overhangs.
- **I5. Learned flow correction.** Fit E(t, φ, v) from coupon scans to correct the bead model for thin layers
  and slopes.

## Build beside vs. contribute

anyplanar stays a pre/post-processor around the stock slicer (no fork to maintain). Pieces that would
benefit everyone — the directional P1S head JSON with measured values, the rotation search, ZAA-on-residual
— are good upstream contributions to PancakeSlicer / OrcaSlicer later ([ADR 0004](decisions/0004-build-beside-slicers.md)).
