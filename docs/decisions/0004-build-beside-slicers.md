# ADR 0004 — Build beside PancakeSlicer / fich-l / Orca ZAA, contribute selectively

- Status: accepted (v0)
- Date: 2026-12-04

## Context
OrcaSlicer 2.4 ships ZAA; fich-l's fork projects top shells (12° / 5 mm verified on P1S); PancakeSlicer has a
directional head model including a P1S estimate. Duplicating them has no value; the gaps are listed in
[06-innovation.md](../06-innovation.md).

## Decision
anyplanar stays a standalone pre/post-processor focused on the gaps: measured directional head + exact
morphology, rotation optimisation, true-clearance field optimisation, curved layers + ZAA on the residual,
Z kinematics/flow, validation. Reusable pieces (measured P1S head JSON, rotation search) are offered upstream
once validated on a printer.

## Consequences
- + Small codebase; users can keep their slicer.
- + Results are comparable against those tools on the same parts (benchmark set in `data/models/`).
- − Users run two tools (slicer + anyplanar) until M6 automates the slice step.
