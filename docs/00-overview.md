# 00 — How non-planar printing works (plain-language overview)

## The problem: terraces

A normal slicer cuts the model into flat horizontal slices (0.2 mm on a P1S by default) and prints them one
on top of the other. A curved top surface — a dome, a lens, the brow of a sunglass frame — therefore comes out
as a staircase of flat terraces. The steps are worst on **gentle** slopes: at 5° the 0.2 mm steps are 2.3 mm
wide, so you see a contour map. On steep walls the steps are tiny and barely visible.

![stair-stepping vs slope](img/stairstep_vs_slope.png)

## The fix: let the nozzle go up and down inside a layer

There are three families of fixes, and they cover different slopes:

1. **Curved (conformal) layers** — the last few layers (or a whole band of layers) are bent so that they
   follow the surface. The top layer *is* the surface, so there are no terraces at all. A 3-axis printer can
   only do this where the surface is gentle enough that the hotend, silicone sock and fan ducts don't hit what
   is already printed. On a stock P1S that's roughly ≤ 11–12° for rises that run left-right (into the ducts) and
   more for rises that run front-back (open side of the head).
2. **Z anti-aliasing (ZAA)** — layers stay flat on average, but along the top surface and outer wall the
   nozzle moves up or down by *less than one layer* to land exactly on the true surface. Can't collide (the
   offset is smaller than a layer), works at any slope, removes the "jaggies" but not big terraces.
   OrcaSlicer 2.4 now has it built in.
3. **Hand-made toolpaths** (FullControl) — you write the path yourself. Great for art pieces and the demo
   models in your screenshot; not a way to print an arbitrary Fusion 360 part.

## What anyplanar does (the pipeline in one picture)

```mermaid
flowchart LR
  A[Fusion 360 / CAD<br/>3MF] --> B[Read mesh<br/>units + transforms]
  B --> C[Top-surface height field<br/>S x,y]
  C --> D[Printable envelope T<br/>= what the P1S head can follow<br/>grayscale morphology]
  D --> E[Layer field<br/>real z ↔ slicer z']
  E --> F[Warp mesh<br/>top band flattened]
  F --> G[OrcaSlicer / Bambu Studio CLI<br/>stock P1S profile]
  G --> H[Unwarp G-code<br/>bend layers back, scale E by thickness]
  H --> I[ZAA on the residual<br/>(planned)]
  I --> J[Feed limits: Z 20 mm/s,<br/>volumetric 21 mm³/s]
  J --> K[Collision + quality check<br/>simulation]
  K --> L[Repack .gcode.3mf<br/>uppercase MD5] --> M[Bambu Studio Send /<br/>LAN / SD]
```

The trick that makes this practical is **warp → slice → unwarp**: anyplanar squashes the curved top band of
the model flat, lets the real Bambu/Orca slicer do everything it is good at (walls, infill, seams, cooling,
start/end G-code, the Bambu file format), then bends the result back and fixes the extrusion amounts. No need
for the "slice a cube and splice the G-code" hack.

![planar vs warped layers on a dome](img/cross_section_dome.png)

## What the simulation says so far (v0, no real print yet)

| test part | relief | simulated top-surface RMS error, planar | anyplanar warp | note |
|---|---|---|---|---|
| wave (±2 mm sine) | 4.0 mm | 0.092 mm | **0.030 mm** | fully printable conformally with the P1S head estimate |
| dome (6 mm sag, Ø60) | 6.0 mm | 0.088 mm | **0.061 mm** | 14 % of the top is out of reach of the ducts → clamped |
| sunglass-like rim (half-round crown) | 5.9 mm | 0.096 mm | 0.100 mm | crown flanks are 34–65° steep: needs ZAA, not curved layers |

*(toy raster slicer + bead-top deposition model, 0.25 mm grid; see `scripts/demo_report.py` and
[07-validation-plan.md](07-validation-plan.md). These compare strategies; they are not print predictions.)*

Two practical lessons already:
- **Orientation on the bed matters.** A 14° ramp rising left-to-right loses 1267 mm³ to clamping; the same ramp
  turned 60–90° (rising front-to-back) loses none — because the P1S ducts sit left and right of the nozzle.
- **Sunglass-style rounded edges** are a ZAA job; curved layers handle the gentle arch along the frame.

## Where to read next

- [01-research-survey.md](01-research-survey.md) — every known method, who built it, what's open source.
- [02-bambu-p1s.md](02-bambu-p1s.md) — the printer's real limits and file format.
- [03-stairstep-math.md](03-stairstep-math.md) — the error model behind the plots.
- [04-architecture.md](04-architecture.md) / [05-algorithms.md](05-algorithms.md) — how the system is built.
- [06-innovation.md](06-innovation.md) — what's new here vs. PancakeSlicer / fich-l / Orca ZAA.
- [07-validation-plan.md](07-validation-plan.md) — calibration prints and safety checks before the first real print.
- [08-roadmap.md](08-roadmap.md) — what to build next, in order.
