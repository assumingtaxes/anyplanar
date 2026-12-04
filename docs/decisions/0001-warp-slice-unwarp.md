# ADR 0001 — Warp → slice with the stock slicer → unwarp

- Status: accepted (v0)
- Date: 2026-12-04

## Context
A non-planar pipeline needs walls, infill, seams, supports, cooling, start/end G-code and the Bambu file
format. Writing a slicer is years of work; OrcaSlicer / Bambu Studio already do all of this for the P1S.
Options considered:
1. Own slicer (like FullControl or a research prototype): full control, huge scope, poor parity with Bambu.
2. Fork OrcaSlicer (like fich-l): deep integration, but a large C++ fork to keep rebased.
3. **Warp the mesh, slice with the stock CLI, unwarp the G-code** (CurviSlicer, conical slicing, PancakeSlicer-like).

## Decision
Option 3. anyplanar owns only the vertical warp z ↔ z′, the G-code post-pass and the checks.

## Consequences
- + Any slicer feature works unchanged on the planar part; Bambu metadata is preserved.
- + Slicer upgrades don't break us (G-code annotations are stable).
- − Only *vertical* warps (monotone per column) are possible: no layer can fold over itself. That is the
  3-axis limit anyway.
- − Arc fitting and ironing must be off for the warped slice; helical arcs cannot be unwarped exactly.
- − Flow is scaled after the fact (E × J), so the slicer's own volumetric limits are approximate in the band;
  `planning/feed.py` re-applies them.
