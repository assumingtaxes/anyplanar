# 01 — Survey of non-planar / curved-layer / Z-anti-aliasing methods (3-axis FDM)

*Researched 2026-12-04. Code-level claims were checked by reading the source (marked **(code)**);
claims that come only from search-engine snippets are marked **(snippet)**. Hosts that could not be
reached from the research environment: arxiv, reddit, codepen, makerworld, forum/wiki.bambulab.com,
orcaslicer.com. Full source list at the end and in `data/references/sources.md`.*

## TL;DR — the state of the art in December 2026

| You want… | Use today | Notes |
|---|---|---|
| Smoother top surfaces **now**, zero risk | **OrcaSlicer ≥ 2.4 "Z contouring" (ZAA)**, Expert mode (`zaa_enabled`) | Sub-layer Z (|dz| < layer height) ⇒ cannot collide. Removes aliasing, not big terraces. |
| Real curved top layers on a stock P1S | **fich-l/OrcaSlicer-Nonplanar v0.1** | Community-verified on P1S/X1C/A1/A1 mini at **12° / 5 mm** limits. |
| Most complete open system (curved tops, morph, conformal, ZAA, head models, Bambu export, LAN send) | **PancakeSlicer** (AGPL, ~1k★, v0.5.10 on 2026-12-03) | P1S head geometry is a photo estimate (`calibrated=false`); 30° default angle is a software default, not a verified P1S limit. |
| Hand-designed non-planar toolpaths | **FullControl** (+ CodePen "cube merge" or `bambox` to package for Bambu) | Not "any model"; you program the path. |

**What this means for anyplanar:** "any 3MF → non-planar G-code for a P1S" is no longer an empty
field. The gaps that remain (and that anyplanar targets) are listed in §12 and developed in
[06-innovation.md](06-innovation.md): calibrated **direction-dependent** head clearance, layer fields
optimised against the **real** clearance (not a slope proxy), **orientation about Z**, curved layers **+**
ZAA on the residual, Z-kinematics-aware feeds, flow modelling, and validation.

---

## 1. Ahlers et al. — non-planar Slic3r (Univ. Hamburg; MSc 2018, IEEE CASE 2019)

- **Idea:** keep the part planar; detect shallow up-facing surfaces; print the top N solid layers of each
  as *vertical copies* of that surface.
- **Algorithm (code, `Zip-o-mat/Slic3r` branch `nonplanar`):**
  1. Keep facets with `normal.z ≥ cos(min(angle, collision_angle))`; flood-fill into connected surfaces.
  2. Drop surfaces whose Z-span > `nonplanar_layers_height`, area < `nonplanar_minimal_area`, or that fail
     the collision test (a cone: offset the surface region by Δz·cot θ per lower layer, intersect with lower
     slices; reject if the colliding area > `ignore_collision_size`).
  3. Attach the surface to its "home" layer and the `top_solid_layers` below; layer *j* is offset down by
     (i−j)·h. Generate perimeters/fill normally, then project every point onto its facet plane and lower it;
     split segments at facet edges.
  4. Flow: E = e_per_mm × L₃D × cos(slope) (= XY length; vertical thickness constant).
  5. Travel: Z-hop when passing over a point lower than the current layer.
- **Defaults (code):** angle 5°, collision angle 8°, max height 10 mm, min area 20 mm², ignore-collision 10 mm².
  Paper used θ = 8° on an Ultimaker 2.
- **Licence/status:** GPLv3, Perl/C++, dormant (last commit 2023-12). PrusaSlicer ports: EiNSTeiN- /
  `DrEricEbert/Slic3r_NonPlanar_Slicing`; `teachingtechYT/PrusaSlicer` (PS 2.6 build).
- **Weak points:** constant offset (no thickness variation), isotropic cone, ignores real head geometry,
  O(n·m) facet projection, faceting shows through.

## 2. CurviSlicer (Etienne, Ray, Panozzo, Hornus, Wang, Martínez, McMains, Alexa, Wyvill, Lefebvre — ACM TOG 38(4), SIGGRAPH 2019)

- **Idea:** optimise a *deformation of the whole part* so that planar slicing of the deformed part, mapped
  back, gives curved layers everywhere; near-flat tops become exactly one layer.
- **Formulation (code, `mfx-inria/curvislicer`):** tet mesh (TetWild) of part + surroundings; one new height
  *h* per vertex, map (x,y,z) → (x,y,h), gradient constant per tet.
  - thickness: `1 ≤ ∂h/∂z ≤ τmax/τmin` (defaults τmin 0.1, τmax 0.6 mm)
  - collision/slope: `|∂h/∂x|, |∂h/∂y| ≤ tan θ · ∂h/∂z`, θ = 30° (per-axis L∞ approximation)
  - no fold-over (∂h/∂z ≥ 0); bottom held flat
  - objectives: flatten near-horizontal tops (w 30), surface slope (0.1), gradient smoothness (0.02)
  - iterate: snap flat components to multiples of the layer height, re-solve. QP (Gurobi in paper, OSQP on master)
- **Pipeline:** slice `after.stl` flat in IceSL → `uncurve` maps G-code back through the tets → **E ÷ ∂h/∂z**
  (flow follows local thickness) → feed scaled & clamped 10–30 mm/s → optional "reflow" QP smoothing E for
  extruder lag.
- **Licence/status:** AGPL-3.0, C++, research prototype, Windows/MSYS2; no printer header/footer.
- **For anyplanar:** the *concepts* are exactly right (map h, thickness bounds, slope bound, E/J); the
  implementation is too heavy and its 30° isotropic cone is far beyond a Bambu head.

## 3. QuickCurve / Double QuickCurve (Ottonello, Hugron, Parmiggiani, Lefebvre; arXiv 2406.03966, 2024; EG 2025 short) — *(snippet)*

- Slicing surface = **discretised height field S(x,y)**, solved as one least-squares problem aligning it with
  top surfaces; post-process lowers it until no slope exceeds θmax. Double QuickCurve interpolates between an
  optimised bottom and top surface and orients paths along curvature. **No code found.**
- **For anyplanar:** the closest published algorithm to what a 3-axis Bambu needs (height-field native,
  cheap). anyplanar's v1 field ([05-algorithms.md §3](05-algorithms.md)) is in this family but replaces the slope
  bound with the true clearance map.

## 4. Multi-axis deformation slicers (ideas only)

- **S³-Slicer** (Zhang, Fang, Huang, Dutta, Lefebvre, Kilic, Wang; TOG 41(6), SIGGRAPH Asia 2022, Best Paper):
  quaternion-field deformation of a tet mesh; curved layers = isosurfaces of the deformed height; objectives
  for support-free, strength, surface quality. `zhangty019/S3_DeformFDM`, BSD-3.
- **Neural Slicer** (Liu, Zhang, Chen, Huang, Wang; TOG 43(4), SIGGRAPH 2024): neural cage deformation, losses on
  the field gradient, representation-agnostic. `RyanTaoLiu/NeuralSlicer`, GPL-3.0.
- **S4 Slicer** (Joshua Bird): "simple S³" in Python — tetrahedralise, optimise rotations, deform, slice
  normally, back-map barycentrically. GPL-3.0.
- **Transferable to 3-axis:** layers as level sets of a scalar field G with a *cone constraint* on ∇G (layers
  are then height-field graphs a 3-axis head can follow); surface-quality term aligning layers with the skin
  near boundaries; deform → planar slice → back-transform pipeline.

## 5. Conical / radial slicing (RotBot — Wüthrich, Gubser, Elspass, Jaeger; Appl. Sci. 11(18), 2021)

- `CNCKitchen/ConicalSlicer` (code, GPL-3.0): refine STL; transform (x′,y′,z′) = (√2x, √2y, z ± √(x²+y²)) for a
  45° cone; slice in any slicer; back-transform (split segments, z = z_layer + c·r, E rescaled). ~15° suggested
  for ordinary printers. **Slicer4RTN** (Spiritdude, LGPL-3.0) wraps Slic3r/CuraEngine with `--axis/--angle`.
- **Key takeaway:** the *transform → stock slicer → back-transform* architecture — the way to reuse a mature
  slicer (and its Bambu output) instead of re-writing perimeters/infill/seams. anyplanar uses it.

## 6. Z anti-aliasing (ZAA, "Z contouring")

- **Origin:** Song, Ray, Sokolov, Lefebvre, *Anti-aliasing for fused filament deposition*, CAD 89 (2017),
  arXiv 1609.03032 — sub-layer Z changes bounded by ½ layer, path splitting/ordering to limit interference;
  IceSL + Ultimaker 2; print time ~unchanged.
- **OrcaSlicer native (code, `src/libslic3r/ContourZ.cpp`, PR #12736 by adob, merged 2026-05-02, shipped
  2.4.0-alpha):** post-toolpath step; roles: top solid infill, ironing, perimeters. Paths resampled every
  0.1 mm, ray cast **upward** from `slice_z` into the mesh; offset clamped to [−(h−min_z), +min_z] (ironing
  [−(h+0.1), +h]); perimeters are never raised (avoids seams/collisions); perimeters steeper than 35°
  (`zaa_minimize_perimeter_height`) pushed down by (w/2)·sin(slope); slicing plane moved to `lo + zaa_min_z`
  (0.05 mm); **E × (h+dz)/h**; arc fitting off for contoured paths. Settings: `zaa_enabled`, `zaa_min_z`,
  `zaa_minimize_perimeter_height`, `zaa_dont_alternate_fill_direction`. Tested by the author on an X1C.
- **adob/BambuStudio-ZAA** (AGPL, fork, v1.0.3): 20 mm/s walls/top recommended; collisions not handled.
  Bambu Studio upstream PR #10141 **closed** 2026-05-06 ("complexity for end users is too big"); #9727 open.
- **GCodeZAA** (Theaninova, GPL-3.0, Python): open3d ray casts every 0.1 mm, d ∈ [−h/2, +h/2], E × (h+d)/h;
  Klipper + Orca only; needs per-object STL; disable arc fitting.
- **JonasMerrell/OrcaSlicer fork** (Nov 2026, 0★): `zaa_max_dz`, `zaa_min_slope`, a `ToolheadClearance` API
  (stepped cone / mesh height field, G-code replay collision check → JSON).
- **Limits:** removes sub-layer aliasing; users report surfaces *feel* smoother but layer lines remain
  visible. It does not fix large-scale terracing on shallow slopes (that needs curved layers).

## 7. TengerTechnologies (TenTech) post-processors (Python, GPL-3.0) — pattern reference only

Smoothificator (outer walls re-sliced at finer height — planar), NonPlanarInfill (sine Z on infill),
Bricklayers (Z-shifted alternate walls; README: doesn't work with Bambu yet), non-planar ironing experiment
(Hackaday 2025-09-17). Useful for G-code parsing/segmentation/E-rescaling patterns; they do not follow the
mesh surface.

## 8. FullControl (Andrew Gleadall, Loughborough)

`fullcontrol` (pip, GPL-3.0): design the toolpath directly (points with explicit Z, width, height). Non-planar
demos (`nonplanar_spacer`, `ripple_texture`). Has a `bambulab_x1` community device (generic start G-code,
`G92 X0 Y0` offset; warns the first custom-G-code print may stop extruding — just re-print).

**The Reddit workflow in your screenshot** (u/johndowlelxdxdxdxd, CodePen `Boaztheostrich/JoKygVL`): read
the FullControl G-code → tells you what size cube to slice in Bambu Studio → splice the cube's Bambu
header/start/end around the FullControl moves → import in Bambu Studio → **Send** (not Print) → start from
Device › Storage. *(snippet; CodePen itself was unreachable.)* The creator warns the silicone sock hits the
last ridges — i.e. exactly the clearance problem in §11. The packaging part of that hack is what
anyplanar's `io/bambu.py` does properly (keep a real sliced package, swap the G-code, fix the MD5).

## 9. Classic & adjacent literature (one line each)

- **Chakraborty, Reddy, Choudhury, CAD 40 (2008)** — original curved-layer FDM (CLFDM) over a parametric surface.
- **Allen & Trask, Addit. Manuf. (2015)**; **Llewellyn-Jones, Allen, Trask, 3DP+AM 3(4) (2016)** — curved
  layers on delta printers; *planar core + curved skins* (same architecture as Ahlers / anyplanar v0).
- **Huang & Singamneni, RPJ 21(4) (2015)** — adaptive flat + curved layers (CLAS).
- **Jin et al., IJAMT 91 (2017)** — curved-layer process planning.
- **Alexa, Hildebrand, Lefebvre, TOG 36(1) (2017)** — optimal discrete (adaptive) slicing; use for the planar core.
- **Zhong et al., TOG 42(3) (2023), ACAP** — curved layers for shell models on 3-axis printers.
- **Shahid, arXiv 2411.07225 (2024)** — threshold-angle up-facing facets → non-planar; Chamfer-distance evaluation.
- **Bengtsson, Nordin, Tavčar, DESIGN 2024** — 3-axis DOE: a **longer nozzle** allows steeper/larger non-planar regions.
- **MDPI JMMP 8(6):270 (2024, ZHAW)** — adapting conventional slicers for CLFDM through G-code transformation.
- **Non-planar ironing** (ISAM 2024; `etinaude/Non-planar-ironing`) — planar print + curved ironing passes.
- **makertum/non-planar-layer-fdm (2016)**, **CNCKitchen/GCodeBending (2022)** — G-code warping with E compensation.
- **Variable-width contouring / Arachne** (Kuipers et al., CAD 2020) — needed where curved shells thin out.

## 10. Late-2026 slicer landscape

- **PrusaSlicer:** no native support; non-planar issues open since 2019; several bot-closed 2026-09.
- **OrcaSlicer:** native ZAA only (2.4). Non-planar (#5053), conical (#7541), non-planar infill (#8305) requests open.
- **Bambu Studio:** none (ZAA PR closed by maintainers).
- **Cura, Kiri:Moto, Simplify3D, SuperSlicer:** no native support found (negative result, unverified).
- **fich-l/OrcaSlicer-Nonplanar v0.1** (2026-10-31, AGPL; Orca 2.4.2 + patch; Ahlers/TeachingTech lineage):
  12° / 5 mm defaults, 3 curved shells, top ≤ 50 mm/s; hotend model Ø1.1 mm tip flat, cone, heater block as
  truncated pyramid 2.5–7.5 mm, *anything > 7.5 mm above the tip = collision*; `NonplanarSchedule` reorders
  printing with deferred slots and checks clearance on 0.25/0.5/2 mm grids, errors if no safe order; checks no
  move is steeper than 12°. **Community-confirmed on A1 mini, A1, P1S, P2S, X1C, X2D, H2D, MK4S, CORE One.**
- **PancakeSlicer** (Zimeng Xiong, AGPL, OrcaSlicer engine + Go server + web/Electron UI, v0.5.10 2026-12-03):
  modes Curved tops (fich-l port), Smooth morph (`ColumnScaleField`: above z0, z = z0 + (level−z0)·ρ(x,y),
  ρ = (top−z0)/D, Lipschitz-capped by max slope, blurred, clamped — *thin layers in depressions are a known
  weakness*), Slant, Conformal, Auto, ZAA, waves. **54 head models** (P1S = box-union envelope,
  `calibrated=false`), FlowMod (0.05–0.75 mm thickness clamp + tip-flat reach model), `limit_feedrates`
  (Z velocity/accel/jerk), Bambu time estimator, 8-cone head-clearance calibration print, Bambu `.gcode.3mf`
  export + LAN send. Defaults: 30° curved max angle (steps down 40→12° on collision), 0.05 mm tolerance,
  16 mm² min patch.
- **discojon/nonplanar-top** (AGPL, 2026-11): PrusaSlicer post-processor that rebuilds the surface from the
  G-code layer steps alone (no mesh), adds levelling + 0.2 mm finish pass, simulates the whole file for
  clearance. Core One INDX head only.

## 11. What limits a stock P1S (summary — details in [02-bambu-p1s.md](02-bambu-p1s.md))

- Z max 20 mm/s, 500 mm/s² ⇒ path speed on a slope ≤ 20/tan θ (94 mm/s @12°, 55 @20°, 35 @30°).
- Head clearance is **direction-dependent**: duct outlets ≈5 mm above the tip at |x| = 10–24 mm ⇒ rises
  *along X* reaching under a duct ≈ ≤ 11–12°; front/back (±Y) is open to ≈18 mm except the sock (4 mm within
  ~5 mm). Matches fich-l's community-verified 12° / 5 mm. PancakeSlicer's 30° is not a hardware proof.
- Arc fitting must be off for any 3D move.

## 12. Comparison & open gaps

| Method | Scope | Slope / height | Collision model | Flow comp. | Code / licence | Stock P1S |
|---|---|---|---|---|---|---|
| Ahlers Slic3r | top N shells, constant offset | 5–8°, ≤10 mm | cone, area test | E ∝ XY length | GPLv3, dormant | crude |
| fich-l Orca-Nonplanar | top 3 shells | 12° / 5 mm | hotend solid + print-order planner | flow ratio | AGPL, v0.1 | **verified** |
| PancakeSlicer | tops, morph, conformal, ZAA… | 30° default (steps down) | 3D box envelopes + verifier | bead-model FlowMod | AGPL, active | supported (uncalibrated) |
| CurviSlicer | whole part | 30°, t 0.1–0.6 | slope bound only | E/∂h/∂z + reflow | AGPL, prototype | concepts |
| QuickCurve | top/whole, height field | θmax post-process | slope bound only | ? | no code | algorithm to re-implement |
| S³ / Neural / S4 | multi-axis | — | — | — | BSD/GPL | ideas |
| Conical | cone | fixed angle | none | length ratio | GPL | niche |
| ZAA (Song / Orca) | tops + walls, |dz|<h | any slope | not needed | E·(h+dz)/h | AGPL, Orca native | **safe now** |
| FullControl | hand-designed | user | none | explicit | GPL | needs packaging |
| **anyplanar (this repo)** | warp band + (planned) ZAA residual | from calibrated clearance map | exact morphology on anisotropic head | E·J + feed caps | v0, simulation only | target |

**Gaps (what nobody does well yet):**
1. Arbitrary CAD 3MF input: units/transforms/multiple bodies; **faceted tessellation** aliasing into heights/normals.
2. **Real, calibrated, direction-dependent head geometry**; no tool optimises **part rotation about Z** or path
   direction against an asymmetric duct layout; no auto-calibration from a printed test.
3. **Layer fields optimised against true clearance** (CurviSlicer/QuickCurve use a uniform slope proxy).
4. **Flow** for varying thickness and slope (bead cross-section on slopes, pressure-advance/extruder lag under fast E change).
5. **Z kinematics** (20 mm/s, 500 mm/s²) — mostly ignored; ZAA's 0.1 mm dither can be acceleration-limited.
6. **Curved layers + ZAA on the residual** as one design, not a fallback.
7. **Print-order planning and lifted travels** over curved material.
8. **Bambu packaging/firmware** quirks (MD5, M73/M991, first-print extrusion stop).
9. **Validation:** no standard metric/benchmark; no published G-code-level safety proofs for Bambu.
10. **Morph artefacts:** thin layers in concave regions; seams where curved tops blend into the planar core.

## Sources

Papers / project pages:
[Ahlers CASE 2019](https://tams-www.informatik.uni-hamburg.de/publications/2019/case_ahlers_2019.pdf) ·
[Ahlers MSc 2018](https://tams.informatik.uni-hamburg.de/publications/2018/MSc_Daniel_Ahlers.pdf) ·
[Hamburg project page](https://tams-www.informatik.uni-hamburg.de/research/3d-printing/nonplanar_printing/) ·
[CurviSlicer paper](https://cims.nyu.edu/gcl/papers/2019-CurviSlicer.pdf) ·
[CurviSlicer page](https://mfx.loria.fr/software/2020/03/23/curvislicer.html) ·
[QuickCurve arXiv 2406.03966](https://arxiv.org/abs/2406.03966) ·
[Double QuickCurve EG 2025](https://diglib.eg.org/handle/10.2312/egs20251052) ·
[Song et al. ZAA arXiv 1609.03032](https://arxiv.org/abs/1609.03032) / [HAL](https://hal.archives-ouvertes.fr/hal-01400686) ·
[S³-Slicer](https://dl.acm.org/doi/10.1145/3550454.3555516) ·
[Neural Slicer arXiv 2404.15061](http://arxiv.org/abs/2404.15061) ·
[RotBot conical](https://www.researchgate.net/publication/354726760_A_Novel_Slicing_Strategy_to_Print_Overhangs_without_Support_Material) ·
[CLFDM Chakraborty](https://homes.cs.washington.edu/~ztatlock/599z-17sp/papers/clfdm-chakraborty-cad07.pdf) ·
[Allen & Trask](https://research-information.bris.ac.uk/en/publications/an-experimental-demonstration-of-effective-curved-layer-fused-fil/) ·
[Huang & Singamneni](https://www.emerald.com/insight/content/doi/10.1108/RPJ-06-2013-0059/full/html) ·
[Optimal discrete slicing](https://hildebrand.bht-berlin.de/3dprinting/ods.pdf) ·
[arXiv 2201.02374](https://arxiv.org/abs/2201.02374) ·
[Shahid arXiv 2411.07225](https://arxiv.org/abs/2411.07225) ·
[Bengtsson et al. DESIGN 2024](https://www.cambridge.org/core/journals/proceedings-of-the-design-society/article/design-and-evaluation-of-nonplanar-material-extrusion-on-a-3axis-printer/B68255E26603A692C99FFF47BFE047E8) ·
[MDPI JMMP 8(6):270](https://mdpi.com/2504-4494/8/6/270) ·
[ISAM 2024 non-planar ironing](https://isam2024.exordo.com/files/papers/41/final_draft/ISAM_Paper.pdf)

Repositories:
[Zip-o-mat/Slic3r nonplanar](https://github.com/Zip-o-mat/Slic3r/tree/nonplanar) ·
[DrEricEbert/Slic3r_NonPlanar_Slicing](https://github.com/DrEricEbert/Slic3r_NonPlanar_Slicing) ·
[teachingtechYT/PrusaSlicer](https://github.com/teachingtechYT/PrusaSlicer) ·
[mfx-inria/curvislicer](https://github.com/mfx-inria/curvislicer) ·
[zhangty019/S3_DeformFDM](https://github.com/zhangty019/S3_DeformFDM) ·
[RyanTaoLiu/NeuralSlicer](https://github.com/RyanTaoLiu/NeuralSlicer) ·
[jyjblrd/S4_Slicer](https://github.com/jyjblrd/S4_Slicer) ·
[CNCKitchen/ConicalSlicer](https://github.com/CNCKitchen/ConicalSlicer) ·
[Spiritdude/Slicer4RTN](https://github.com/Spiritdude/Slicer4RTN) ·
[CNCKitchen/GCodeBending](https://github.com/CNCKitchen/GCodeBending) ·
[makertum/non-planar-layer-fdm](https://github.com/makertum/non-planar-layer-fdm) ·
[Theaninova/GCodeZAA](https://github.com/Theaninova/GCodeZAA) ·
[adob/BambuStudio-ZAA](https://github.com/adob/BambuStudio-ZAA) ·
[OrcaSlicer PR #12736](https://github.com/OrcaSlicer/OrcaSlicer/pull/12736) ·
[OrcaSlicer issue #5053](https://github.com/OrcaSlicer/OrcaSlicer/issues/5053) ·
[BambuStudio PR #10141](https://github.com/bambulab/BambuStudio/pull/10141) ·
[BambuStudio PR #9727](https://github.com/bambulab/BambuStudio/pull/9727) ·
[JonasMerrell/OrcaSlicer PR 5](https://github.com/JonasMerrell/OrcaSlicer/pull/5) / [PR 6](https://github.com/JonasMerrell/OrcaSlicer/pull/6) ·
[fich-l/OrcaSlicer-Nonplanar](https://github.com/fich-l/OrcaSlicer-Nonplanar) ·
[ZimengXiong/PancakeSlicer](https://github.com/ZimengXiong/PancakeSlicer) ·
[discojon/nonplanar-top](https://github.com/discojon/nonplanar-top) ·
[etinaude/Non-planar-ironing](https://github.com/etinaude/Non-planar-ironing) ·
[TengerTechnologies/Smoothificator](https://github.com/TengerTechnologies/Smoothificator) ·
[TengerTechnologies/Bricklayers](https://github.com/TengerTechnologies/Bricklayers) ·
[TengerTechnologies/NonPlanarInfill](https://github.com/TengerTechnologies/NonPlanarInfill) ·
[FullControlXYZ/fullcontrol](https://github.com/FullControlXYZ/fullcontrol) ·
[3D-Printing-Discord wiki: Non-Planar Printing](https://github.com/3D-Printing-Discord/wiki/wiki/Non-Planar-Printing)

Community / press (mostly snippet-only):
[bambox](https://pypi.org/project/bambox/) ·
[MakerWorld FullControl spacer (A1 mini)](https://makerworld.com/en/models/2294459-fullcontrol-nonplanar-spacer-for-a1-mini) ·
[CodePen cube-merge tool](https://codepen.io/Boaztheostrich/full/JoKygVL) ·
[r/BambuLab "Nonplanar slicing integrated into Orca Slicer"](https://www.reddit.com/r/BambuLab/comments/1xgvw6e/nonplanar_slicing_integrated_into_orca_slicer/) ·
[Bambu forum: anti-aliasing for FDM](https://forum.bambulab.com/t/anti-aliasing-for-fdm-3d-printing-is-finally-here/232671) ·
[3dbite PancakeSlicer explainer](https://3dbite.com/non-planar-3d-printing-explained-pancakeslicer/) ·
[lemondedu3d Bambu non-planar](https://www.lemondedu3d.com/en/non-planar-3d-printing-bambu-lab) ·
[Tom's Hardware on PancakeSlicer](https://www.tomshardware.com/3d-printing/3d-printing-developer-creates-self-hostable-non-planar-printing-slicer-pancakeslicer-makes-non-planar-3d-printing-accessible-potentially-leading-to-rapid-community-development) ·
[Hackaday non-planar infill](https://hackaday.com/2025/04/23/improved-and-open-source-non-planar-infill-for-fdm/) ·
[Hackaday non-planar ironing 2025](https://hackaday.com/2025/09/17/smooth-non-planar-3d-ironing/) ·
[Hackaday non-planar ironing 2024](https://hackaday.com/2024/09/15/non-planar-ironing-makes-smooth-prints) ·
[Printables test models 848822](https://www.printables.com/model/848822-non-planar-3d-printing-test-models) ·
[Printables test print 1892634](https://www.printables.com/model/1892634-nonplanar-test-print)
