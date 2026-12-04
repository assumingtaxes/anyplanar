# 08 — Roadmap

> **Status (December 2026):** M0 is done. The app milestone (below) is done: the whole loop runs end to
> end with a real slicer (PrusaSlicer as a stand-in), with auto-rotation, ZAA on the residual and a final
> collision check. M1 still needs a real Bambu Studio and a real print. See
> [09-app.md](09-app.md#what-has-and-hasnt-been-verified).

| milestone | goal | key work | done when |
|---|---|---|---|
| **M0** | research + scaffold | survey, P1S constraints, data, height field, clearance morphology, column-ramp field, warp/unwarp, ZAA unit, feed caps, `.gcode.3mf` repack, simulation, 22 tests | ✅ |
| **App** | anyone can use it | job engine, safety check, Bambu Studio integration (CLI slice, open, post-processing hook), desktop app, installers via CI, 38 tests | ✅ (Bambu Studio parts untested on a real install) |
| **M1 — first real slice** | prove the loop with the real slicer | install OrcaSlicer/Bambu Studio CLI (AppImage or Docker); slice `warped.3mf` with the flattened P1S profile; verify placement (`--arrange 0`, plate offset, extruder offset Y−2); unwarp; open in Bambu Studio; print `ramp` at 90° | a ramp printed conformally on a P1S |
| **M2 — better field + residual** | cover more of the top surface | auto rotation in `plan`; ZAA on S − T chained after unwarp; multi-patch segmentation; QP field with time-ordered clearance (OSQP), lazy constraints | dome clamped volume ↓ ≥ 50 % in sim; rim RMS < planar |
| **M3 — safety** | never crash the head | time-ordered collision simulator on the final G-code; travel lift from `Z_safe`; Z-accel check; CLI refuses unsafe output | collision check passes on all test parts; fails on a deliberately bad field |
| **M4 — calibration** | measured head + flow | clearance-rib coupon (I1), flow coupons, update JSON `calibrated: true`; E(t) correction | measured values replace estimates |
| **M5 — CAD input** | Fusion 360 workflow | 3MF export guidance (refinement "High"), STEP → tessellation via OCP/gmsh, height-field smoothing; Fusion add-in (I4) maybe | a Fusion part goes from export to `.gcode.3mf` with one command |
| **M6 — delivery** | one-click | LAN send (FTPS 990 + MQTT 8883, Developer Mode) or Bambu Studio "Send"; simple viewer of the reachable heat-map | `anyplanar print part.3mf` |

## Next three concrete tasks

1. **Get a slicer binary into the dev environment** (OrcaSlicer AppImage `--appimage-extract` or the Docker
   image) and add an integration test: `plan` → slice → `unwarp` on `ramp.3mf`.
2. **Wire ZAA after unwarp** in `cmd_unwarp` with the original S (store S in `field.npz`).
3. **Add `--rotate auto`** to `plan` using `best_rotation` with 0–165° in 15° steps, and write the chosen angle to
   `plan.json` (the slicer receives the rotated mesh, so no slicer-side rotation is needed).

## Open questions (decide before M2)

- Licence: AGPL-3.0 recommended ([ADR 0003](decisions/0003-licensing.md)) — needs your decision.
- Upstream: contribute the head model / rotation search to PancakeSlicer or OrcaSlicer ([ADR 0004](decisions/0004-build-beside-slicers.md)).
- Does the printer accept a `.gcode.3mf` whose G-code changed but `slice_info.config` (time, weight) did not?
  (Expected yes, display only — verify in M1.)
