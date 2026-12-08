# 05 — Algorithms

Notation: plate coordinates (x, y, z) in mm; slicer space z′; nominal layer height h = 0.2;
thickness bounds [h_min, h_max] = [0.08, 0.28] (`data/process/nonplanar_defaults.json`); grid resolution r
(0.25 mm for planning, finer for verification).

## 1. Upper-envelope height field S(x, y) — `geometry/heightfield.py`

For each grid cell centre, S = max z over all triangles covering it (a z-buffer that keeps the *highest*
fragment). Optionally only upward-facing triangles (n_z > 0) are rasterised, which yields the *top skin* even
for parts with overhangs/undercuts. NaN = no material in that column.

- Cost: O(Σ triangle bbox cells); vectorised per triangle in NumPy. 60k-triangle parts rasterise in ~1 s at 0.25 mm.
- Limitation: a 2.5-D field cannot represent several top surfaces stacked in one column (a mushroom). The
  planned multi-patch field (§5) handles that by working per connected *top patch*, not per column.

## 2. Toolhead clearance and the printable envelope — `geometry/clearance.py`

### 2.1 Clearance map

C(dx, dy) = height of the lowest toolhead point above the nozzle tip at horizontal offset (dx, dy). The P1S
model = a radial cone profile (tip flat r_f, cone to r = 3.5 mm) ∪ axis-aligned boxes (sock, clip, ducts,
fan, housing, carriage, gantry) — see `data/toolheads/bambu_p1s_stock.json` and the map in
[02](02-bambu-p1s.md). A safety margin m is subtracted from every component (C ← C − m, floored at 0 outside
the tip flat).

### 2.2 Safe nozzle height over printed material (dilation)

With printed height H(q), the nozzle at p is collision-free iff for all q: z_nozzle + C(q − p) ≥ H(q), so

  **Z_safe(p) = max_q [ H(q) − C(q − p) ]**  — a grayscale **dilation** of H by the structuring function −C.

### 2.3 Printable envelope (erosion, iterated)

We want the highest surface T ≤ S that the nozzle can trace while every *other* point of T is already
printed (worst case: everything else at its final height). With per-layer allowance t (the nozzle prints a
bead of thickness t on top of what is there, so the material near the nozzle is t lower than T at most):

  T(p) ≤ T(q) + C(q − p) + t   ∀ q  ⇔  **T ≤ erosion(T; C) + t**,  and T ≤ S.

The largest such T is the fixpoint of T ← min(S, erode(T, C) + t), iterated until nothing changes (it is
monotone decreasing and bounded, so it converges). The reflection of C is handled by `reflect=True` in the
component filters. Up to 0.1.14 the loop stopped once a pass lowered no cell by more than 1e-6 mm; on
slope_steps that left 117 cells 1 to 3 units in the last place (at most 5e-15 mm) above the fixpoint, the
only sample where it showed.

Only the tip flat (a disk of 1 or 2 cells) moves T in small steps, a cell or two per pass, so it runs on its
own until it settles; then the rest of the head makes one pass, and the two repeat until a pass of the rest
moves nothing. Components that a chain of the flat's steps reaches as low (the cone beyond the flat, the
heater clip, the hotend fan) never decide the minimum at the fixpoint and are left out (`_envelope_plan`).
A pass can only lower a cell near one that dropped since the component last read it, so each pass works on
4 mm tiles: those within the component's reach of a tile that changed, and for the rest of the head only
those where the lowest T it reaches, plus its height and t, is below the tile's highest T (`_Relax`). Each
pass leaves T bit for bit as a pass over the whole grid would. On the Dome at 400 % (976 × 976 cells) the
envelope takes about 0.6 s.

**How steep, on the grid.** Each ring of cells gets C at its inner edge (conservative), so on the 0.25 mm
analysis grid the tip flat (r_f = 0.3 mm, C = 0) holds every cell within 0.5 mm: with t = 0.2 the top may rise
0.2 mm per 0.5 mm along X and Y (21.8°) and per 0.35 mm diagonally (29.5°). Under a 0.3 mm flat a continuous
surface could rise at 33.7°; but lines are 0.42 mm apart, so the next line's edge sits 0.21 mm from the
nozzle, under the flat, and a slope that never plows a neighbouring line is about atan(0.2/0.42) = 25.5°. A
version that modelled the flat exactly (33.7° every way; 0.1.7 development) reached 38 % of the ring sample's
curved top instead of 2 %, but replaying its program with 0.42 mm beads at exact distances put the nozzle
cone up to 0.22 mm into them (the grid's limits: 0.14 mm, at 4 of 15,681 sampled points), and the safety
check refused it. The grid's limits stay until `slope_steps` (2–30° ramps) has been printed.

### 2.4 Exact fast morphology by decomposition

C is a min over components, each either a **disk** of radius ρ at height h_ρ (cone staircase, quantised
*down* to the grid → conservative) or an **axis-aligned box** at height h_b. Then

  dilate(H; −C) = max over components k of [ maxfilter_k(H) − h_k ]

and each component filter is cheap. A window [lo, hi] along one axis is taken by doubling: the min (or max)
over 2, 4, 8 … neighbours, each from two of the step before, then any window from two overlapping powers of
two, so log2(width) + 1 passes over the grid whatever its offset, the steps shared by every window along the
same axis (`_range_filters`). A box is a window along X, then one along Y. A disk is one window per row (a
digital disk's rows are runs centred on its axis), the rows' windows shared by every disk of the cone; disks
over 12 cells are replaced by a conservative union of rectangles (`_disk_as_strips`). A component that
another covers at the same height or lower never decides the result and is left out (`_undominated`). A
min or max doesn't round, so every filter gives exactly the values of the plain one (scipy's footprint and
1-D filters up to 0.1.14). Verified against brute-force max over all offsets in `tests/test_clearance.py`.

### 2.5 Rotation search

Because the P1S head is anisotropic (ducts in ±X), the clamped volume ∫(S − T) depends on the part's Z
rotation. `best_rotation` rasterises S for each candidate angle and picks the
minimum (the caller passes the candidate angles; the demo uses 0/30/60/90°). Result on the 14° ramp: 1267 mm³ clamped at 0°, 868 at 30°, **0 at 60° and 90°**.

## 3. Layer field v0: column ramp — `layers/field.py`

Per column, piecewise-linear map between real z and slicer z′:

```
z′ = z                                     for z ≤ z_b
z′ = z_b + (z − z_b)·(Z′ − z_b)/(T − z_b)  for z_b < z ≤ T     (the band: N layers bent to follow T)
z′ = Z′ + (z − T)                          for z > T           (residual above the envelope)
```

Jacobian in the band: J = dz/dz′ = (T − z_b)/(Z′ − z_b); real thickness t = J·h.

**Choosing z_b and Z′.** Let D = T_max − T_min across the part and B = Z′ − z_b the band height in slicer
space. Need J ∈ [j_min, j_max] = [h_min/h, h_max/h] = [0.4, 1.4] for every column:

  J_min = (T_min − z_b)/B ≥ j_min,  J_max = (T_max − z_b)/B ≤ j_max

Write a = T_min − z_b (the band's real depth at the lowest column). Then D + a ≤ j_max·B and a ≥ j_min·B ⇒
B ≥ D/(j_max − j_min) and a = j_min·B works; equivalently the band must reach down
**B_needed ≥ D·j_min/(j_max − j_min)** below T_min. For the dome (D ≈ 6 mm): B = 6/(1.0) = 6 mm → 30 layers,
z_b = 2.6, matching the demo report. Z′ − z_b is set to the geometric mean of the two bounds and rounded to
whole layers; z_b is snapped down to a layer boundary and never below the first layer. When the part is too
thin (z_b would go below the first layer) the report says `feasible: false` (rim, slope_steps) — the field is
still produced but some columns exceed the thickness bounds.

**Properties:** monotone per column (invertible), C⁰ (kinks at z_b and T — acceptable because they are layer
boundaries in slicer space), identity below z_b so the first layers and the bed adhesion are untouched.

**Even top skin (0.1.10)** — `skin`, `split_skin`. The band's layers are J·h thick, so the solid top the
slicer lays over the band followed that too. On the Dome in 0.1.9 the top layers ran 0.08–0.27 mm thick, and
13 solid layers made 1–3.5 mm of solid top: much stiffer than the sides of a TPU part. Now the top `skin`
mm (*Top skin*, 1 mm by default) is printed at J = 1, in 0.2 mm layers parallel to the surface. Each column
is a chain of knots: identity to z_b, the band to T − skin (all the squash is there), then the skin to T.
z_b moves down by the skin, so the band's J range holds as before: (T_min − skin − z_b)/B ≥ j_min. Where
the part is too thin for that (z_b would go below the first layer), the skin is cut to what fits. The ramp
gets none: its low end is 2 mm thick under a 9 mm rise, and its layers are already squashed.

With passes (§3.1), the skin is split between them column by column. The last pass takes as much as its
own band can give up while its other layers stay in [j_min, j_max]: with t, b its real and slicer heights
in that column, `(t − j_min·b)/(1 − j_min)` where t ≤ b, else `(j_max·b − t)/(j_max − 1)`. The pass
below takes the rest. So at the rim of pass 2, where it is thin, the top millimetre carries on through
pass 1's top layers. The slicer counts the solid top in layers (§4 step 3), so the top is now 1 mm thick
where the even skin holds, with 5 layers instead of 13 on the Dome.

### 3.1 Curved layers in passes (0.1.9) — `plan_passes`, `build_field`

The envelope of §2.3 assumes the worst case: every other point of the top already at its final height. On
a dome that keeps the middle out of reach. To print the crown, the fan ducts (about 5 mm above the tip,
10–24 mm out in ±X) pass over the flanks, which by then are printed up to the top. With one set of curved
layers the Dome sample was 70 % in reach (*Careful*), and its middle stair-stepped in flat layers.

Printing the middle **last** gets it in reach. When its layers go down the flanks are finished, so they are
lower than the middle and no longer grow; the head clears them by the same rule that made the flanks
printable. So the plan is made in passes (`max_curved_passes`, 2 by default):

1. **Pass 1** bends every column up to the printable envelope T₁ of S, as before. Where S stays more than
   0.05 mm above T₁, over pieces of at least 4 mm², is the *cap*: what pass 1 can't reach.
2. **Pass 2** covers the cap grown by the moat's reach (below), within the part: the region R. Its top T₂
   is the printable envelope of S over R alone. The finished rest is no obstacle there.
3. **The moat.** Pass 2 has L slicer layers (depth = the cap's largest S − T₁): its skin at J = 1, the
   rest at most j_max, so `L = ⌈(skin + max(depth − skin, 0)/j_max) / h⌉`, rounded up to an even
   number. Solid fill turns 90° every layer, so with an even count the middle's top lines run the same
   way as those around it. The TPU Dome in 0.1.9 had 7, and its top lines crossed at the pass edge.
   Each layer is at least h_min only if pass 1 stops at least
   `floor = min(skin, L·h) + j_min·max(L·h − skin, 0)` below T₂.
   So inside R pass 1's top is lowered: `carved = min(T₁, S − dd, T₂ − least)`. The drop
   `dd = clip(0.4·dist, 0, moat)` grows from the finished surface around R (`dist` = distance to it) at a
   slope of 0.4, which the head can follow. `least = floor·clip(dd/moat, 0, 1)` and
   `moat = max(depth/3, floor)`. Where R reaches the part's own edge there is nothing to meet, and the full
   moat goes to the edge. The envelope is run again on the carved top. A cell outside R that it lowers
   joins R (grown by 2 cells), and T₂ is worked out again, for at most 3 rounds.
4. **The rim.** Near R's edge the moat is shallow, too shallow for L layers of h_min. A column
   that ends in pass 2 keeps fewer slicer layers there, `b = min(L·h, th/j_min)`, with
   th = T₂ − carved, so each is h_min. The rim steps down in 0.08 mm steps instead of squeezing layers
   thinner than the printer can lay them. Where more is printed above the column (S − top > 0.05 mm, or a
   later pass covers it), the band stays whole. Otherwise the layers above would start at different slicer
   heights from column to column, and the slicer would print some of them while the pass below is still
   under way. On the ramp left unturned, an early plan with three passes did that, and the head went
   0.36 mm into the print at 2,237 points.
5. **The check.** `plan_clearance` follows the slicer layers above pass 1's top in print order. At each
   layer the printed height is H = min(S, real z of that layer) on the part. Every head component of §2.4
   must clear it: max-filter(H) − h_comp − allowance against the nozzle's height where the layer adds
   material. If anything is more than 0.05 mm short, the field is built again with one pass fewer
   (`report["dropped_passes"]`). A layer only changes the cells it adds to, and a column that has
   reached S above its last knot never changes again, so each layer is worked out over the cells that
   still can. On tiles of 4 × 4 cells, the highest printed cell within a component's reach, less its
   height and the allowance, against the lowest nozzle on the tile, bounds what the component can find
   there: what can't beat the worst so far is left out, the rest is computed exactly, and the result is
   the plain filter's bit for bit (`LayerReach`). On the Dome at 400 % its 77 layers take about 9 s.

A column is then a chain of knots: identity up to z_b, pass 1's band and its share of the skin to
(T₁, Z₁′), and on top of it pass 2's band and its share of the skin (th real, b slicer). Above the last
top the map is a shifted identity. If pass 1 can hold less skin than asked (the part is thin), the passes
are planned again for the skin it holds. The slicer slices one
model. Pass 2's layers are the only ones in R above Z₁′, and the tiers line up, so all of pass 2 comes
after all of pass 1 in the program. A third pass would have to lower pass 2 under it, where pass 2's
layers are already h_min thin, so two is the limit for now.

The Dome (*Careful*, 1 mm skin; 0.1.9's figures in brackets):

- pass 2 covers about r ≤ 20 mm around the middle: a cap of 846.6 mm², 1,273.4 mm² with the 1.24 mm moat
  (1,058.6 mm²);
- 1.74 mm deep, in 8 slicer layers (7): the top 1 mm in five 0.2 mm layers, the 0.74 mm under it in three
  of 0.08–0.25 mm (J 0.40–1.23), with 187.5 mm² of stepped rim; at worst the plan check finds the head
  0.003 mm short of clearing (it allows 0.05);
- all of the top is in reach (70 % in one pass), in 38 bent layers (36) over z_b = 2.0 mm (2.6).

*Standard* reaches the same with 6 layers over 919 mm². The ramp left unturned gets a second pass: 62 %
in reach instead of about 35 %. The wave, the ramp (turned), the rim and slope_steps get none.

## 4. Warp → slice → unwarp — `toolpath/warp.py`

1. **Refine** the mesh where it will bend (z > z_b) so straight edges stay accurate after warping:
   red/green conforming subdivision — each pass marks the longest edge of every triangle whose longest edge
   exceeds `max_edge` (default 1 mm, only near/above z_b); a marked edge is split for *both* triangles that
   share it, so each triangle ends up with 1, 2 or 3 split edges and is cut in the matching pattern (no
   T-junctions); repeat until no edge is too long. With passes (§3.1), edges near where a pass's layers
   end (pass edges and the stepped rim, plus 2 cells) are cut to 0.25 mm
   (`mesh_refine_detail_edge_mm`). With 1 mm edges, the bent rim cut corners by up to 0.22 mm; with
   0.25 mm edges, by 0.056 mm.
2. **Warp** vertices z → z′. 3MF written in slicer space.
3. **Slice** with the stock profile + overrides: arc fitting OFF (G2/G3 cannot be unwarped exactly),
   monotonic top lines, Z hop type "Normal Lift". `top_shell_layers` is counted on the real map
   (`engine.top_shell_layers`): ⌈skin / h⌉ layers make the even skin (§3), 5 for 1 mm. Where those
   layers don't reach the skin's depth (a part too thin for it, or the thin rim of a later pass, where
   they are squashed), the count grows until they reach min(skin, max(0.4 mm, 0.4·skin)) there, at
   most 40. Bambu Studio gets the count with `top_shell_thickness` 0, and PrusaSlicer with
   `--top-solid-min-thickness 0`, so neither adds layers to make up a thickness of its own. Up to
   0.1.9 the count was ⌈skin / (h · J_min)⌉, at least the vendor's 5: 13 on the Dome, 1–3.5 mm of solid
   top, and 29 on the ramp, up to 6 mm, far stiffer than the sides. Now the Dome and the wave get 5,
   slope_steps 7, the rim 6, and the ramp 12, which has no room for an even skin (0.4 mm of solid at its
   low end). With PrusaSlicer standing in, the prints take 20–30 % less time (the Dome 26 min 6 s against
   34 min 50 s). Ironing is OFF unless the app's *Iron the
   top* is Grip or Smooth; then it is `top` (every top surface), with Bambu Studio's own ironing
   settings (10 % flow, lines 0.15 mm apart, 30 mm/s). With *Top lines down the slope* and a top
   whose slope runs mostly one way (slope-weighted coherence of the doubled gradient angle ≥ 0.5),
   `infill_direction` is set so the topmost layer's lines run along the fall line: solid fill turns
   90° every layer (`FillBase::_layer_angle`), so it is the fall line minus 90° for an odd top
   layer. The sliced top is measured and, if it is more than 10° off, sliced once more with the
   difference (`bambu_studio.slice_model`).
4. **Unwarp** each move: resample to ≤ `max_seg` (0.5 mm), map every point z′ → z, and scale E by J at the
   segment midpoint (relative E). Moves entirely below z_b are untouched. Ironing keeps the slicer's E
   (J = 1): it only fills the top's fine gaps, which don't get deeper where the layers under it are
   thicker.
4b. **Curved ironing** (`toolpath/ironing.py`, only when the slice has ironing): the slicer irons the
   squashed model's flat top, and unwarping bends that pass onto the curved top like the top layer
   under it. On a slope the nozzle's flat tip (radius r = 0.3 mm on the P1S) is tilted against the
   surface: with its centre on the surface, its uphill edge would dig in by r·tan(slope), 0.09 mm at
   17°, and plough plastic downhill. So each ironing point is raised to the printed heights so far
   (in program order, on a 0.1 mm grid) dilated by a disc of radius r, minus 0.05 mm
   (`ironing.max_press_mm`): no part of the flat presses deeper than that. Flat tops are ironed at
   the top layer's own height as usual; nothing is ever lowered. Measured on the samples (PrusaSlicer
   stand-in): the ramp's ironing is lifted 0.01 mm typically, at most 0.06 mm; the dome's steeper rim
   at most 0.13 mm. Ironing presses less on steeper slopes (the downhill side of the flat is up to
   2r·tan(slope) above the surface), so it helps most on gentle tops. That is *Grip*.

   A level flat moving *across* a slope leaves a step at every line: points between lines are last
   touched by the line just below them, whose flat is lower, so the top becomes terraces
   spacing·tan(slope)·sin(φ) high, φ the angle between the lines and the fall line (0.15 mm ×
   tan 14° × sin 60° ≈ 0.03 mm on the first ramp print, at 0.15 mm pitch: "sandpaper"). Moving
   *along* the fall line, every point is passed by the uphill edge at the same depth, and adjacent
   lines differ only by (r − √(r² − (s/2)²))·tan(slope) ≈ 0.002 mm.

   *Smooth* (`smooth_ironing`): for each run of the slicer's ironing (first to last printing ironing
   move within one layer), the area it covered (its lines on a 0.05 mm grid, gaps closed) is ironed
   again with anyplanar's own lines along the fall line, which comes from the layer field's target
   top. How the lines are laid depends on how much the fall lines over the area agree
   (slope-weighted coherence of the doubled fall-line angle, 1 for a ramp, a roof or corrugated sheet):
   - **≥ 0.9, the top slopes one way** (the ramp; the corrugated sample, whose lines then run
     straight across its waves, down one side of each and up the next): cells are put into 8 direction classes (22.5°
     apart; a slope-weighted 3 × 3 majority keeps patches from splintering; flat cells join the main
     class) and each class is ironed with straight lines at its slope-weighted mean fall-line angle,
     back and forth, `spacing` apart, in 0.25 mm pieces.
   - **below, it curves every way** (waves, domes): evenly spaced streamlines of the slope (Jobard
     & Lefer 1997) on a 0.25 mm slope grid: each line is traced down and up the slope from its seed
     (RK2, 0.1 mm steps) until it leaves the area, turns back by more than 60° (a valley or ridge
     reached across a flat spot), or comes within 2/3 of the spacing of another line (or of itself,
     below); new seeds go `spacing` beside every other point of the lines already there, and any
     area left more than 1.5 spacings from a line is seeded afresh. Lines shorter than 0.6 mm are
     dropped. Where lines run together (up a dome) they end at 2/3 of the spacing and part to 4/3
     before a new one starts between, so they are `spacing` apart on average. With half (0.1.9) they were 0.5–1 × spacing
     apart: 10 % more line to iron on the TPU Dome. The 8-class straight lines this replaced on the wave
     (0.1.6) left a petal-shaped patchwork on the print: each patch caught the light its own way,
     with seams and line ends between them.

     *The crown* (0.1.10). Near a top's highest point the fall line turns fast, and the lines along it
     ran into the crown from every side. On the TPU Dome they ended there in spokes. Where the top
     is flatter than tan 1.5° the lines now run the slicer's way (its main ironing direction) instead,
     and where it is steeper than tan 6° along the fall line, turning smoothly between: the two
     directions are blended as doubled angles (a line and its reverse are the same), weighted by a
     smoothstep of the slope. A smooth blend of a fan of lines into parallel ones must leave two
     points where the directions cancel (a line field's index is conserved); lines stop short of
     them, and they are ironed by the lines beside them (the Dome: two spots about 0.5 × 0.3 mm,
     ironed only by the edge of the flat on either side). A blend is not the slope of any top, so
     its lines can also close on themselves. On the wave a line ran down a slope, across the flat
     pit at its foot (the slicer's way), up the slope beside it and back across the flat peak: a loop
     about 9 × 18 mm. 0.1.10's first build traced lines round such loops up to its step limit, 10 m
     each way, and Smooth ironed the wave for 173 minutes in Bambu Studio's estimate (182 m of
     line). A line now also stops where it comes back within 2/3 of the spacing of its
     own earlier points, more than twice that plus a step back along it, so only a line that has
     turned back on itself. The wave's lines come to 27.6 m, as without the blend (27.7 m), and
     the Dome's are unchanged.

     *Downhill only* (0.1.10). Where the slope holds the opening off the top, only downhill strokes
     smooth the plastic in (below). Up to 0.1.9 the lines took turns, and only the downhill ones got
     plastic. But neighbouring lines often ran the same way, so plastic came out in bands a few lines
     wide, from half to one and a half times the setting. On the TPU Dome they were felt as ridges
     down the slope. Now each line is cut where it turns from rising to falling (wiggles under 0.02 mm
     ignored), and every piece is ironed from its high end down with its own plastic. The nozzle
     glides back up along the next piece, 0.1 mm clear of the top (the highest point under the flat),
     Douglas–Peucker simplified to 0.02 mm. Pieces are taken low end nearest first, so the glides
     are short. Where the slope never holds the opening off (gentle tops, crowns), a piece irons
     the same either way and is taken from its nearer end, back and forth, without a glide.

     *Plastic per area*. Each point gets the plastic for the top nearest it (within 0.3 mm, on a
     0.025 mm grid), over the length of line it stands for (0.5–2 × a line `spacing` wide). Every
     bit of top is some point's, so the plastic comes out even where lines fan out, end or run
     together. Up to 0.1.9 it was scaled by the gap to the lines either side. That misses the top
     ahead of the lines that end and part of it where they fan out. On a test dome it came out 5 %
     short on average, in thin bands down to 0.8 of the setting; now 0.92–1.07 (5th–95th percentile).
     The TPU Dome measures 0.95–1.05 (mean 19.98 µm for 20).

   Each point is at max(printed height under the opening, printed height under
   the flat − press), so on flat tops it irons at the top's own height and on slopes the uphill
   edge presses `press`. Printed heights count each bead as 0.42 mm wide. Flow per area is
   flow × layer height, like the slicer's. Where the slope holds the opening above the surface,
   plastic would come out unpressed on uphill strokes (the touching edge is ahead of the opening),
   so it is laid on the downhill strokes, where the touching edge trails and smooths it in: the
   share moves over gradually, from none where the opening touches to all of it where it is held
   0.02 mm off, so no edge shows where the slope crosses that line. On straight lines (the ramp) the
   strokes take turns, and each downhill one gets its uphill neighbour's share (1 ± held). On
   curved tops every stroke runs downhill (above). Straight lines are joined by an ironing turn;
   other jumps lift by 0.4 mm over the printed top (retracting when longer than 2 mm, by the
   filament's own retraction). The run ends where the slicer's ended, with its feed rate, so its wipe
   and retraction carry on unchanged.

   With passes (§3.1), the last run also irons all of the last pass's area: the slicer irons its
   top, not the rim where its layers step down to meet the top around it. Up to 0.1.9 the runs met
   at the pass edge, each ironing up to it. The TPU Dome showed a ring there. Now they cross-fade
   over 1.5 mm (`field.later_passes_blend`): a weight 1 on the later pass falls to 0 across a band
   around it. The last run irons the pass and the band with its plastic times the weight (times 1
   on its slicer's own area), and the run before it irons up to the pass with its plastic times
   1 − weight. Both lines cross the band, and the plastic adds up to the setting.
   Bambu Studio brackets each ironing path with
   `M1031 S1` / `M1031 S0` (`IRONING_EXTRUSIONS_START/END`); Smooth drops the slicer's and writes its
   own around its paths, never around a hop.

   *Time.* Downhill strokes with a glide back up between them take longer than strokes that take
   turns. On the TPU Dome (15 mm/s, lines 0.12 mm apart) the two runs iron 26.8 m of line in about 30
   min, and glide and hop for about 7 min more: about 37 min, against about 24 in 0.1.9. Wider line
   spacing cuts it in proportion.

   *Cooling first* (0.1.11). The slicer irons a top right after printing it, and TPU is still soft
   then. On the TPU Dome (0.1.10) each run swept round the dome from where it started, at the back:
   the middle's anticlockwise, the outer part's clockwise. What each went over in its first 6 to 7
   minutes came out rough (crumpled, streaked), and the rest smooth: the left half of the middle and
   the back right quarter of the outer part. The rough spots had been printed 2 to 7 minutes before
   they were ironed, the smooth ones longer before. So each run can first wait
   (`SmoothSettings.cool_s`; *Cool first* in the app: the TPUs start at 8 min, PLA at 0):
   - From the run's start the nozzle retracts, rises 1 mm above everything printed so far and
     moves 10 mm beside its footprint, on the side nearest the start, so an ooze drips onto the
     plate. The footprint is the part's layers, not the purge line before them.
   - The fans go to full (`M106 P1`, `P2`; TPU 95A HF runs its auxiliary fan at 70 %).
   - The nozzle cools by 60 °C (`M104`), so TPU at 230 °C doesn't ooze, and heats up again for the
     last minute (`M109` at the end). Bambu's wait is `M400 S60`, once a minute; Bambu's own G-code
     waits with `M400 S`, never with `G4`.
   - Then the fans go back as they were, and the nozzle goes back to the start, down, and
     unretracts.

   Only runs that iron at least 2 cm² wait (`SmoothSettings.cool_area`). The rim sample's top is 22
   runs of up to 76 mm² each, steps along its steep crown (17 of them on one layer): waiting before
   each would add three hours for a few square millimetres. The Dome's runs iron 890 and 1,700 mm²,
   the ramp's 1,455, slope_steps' 1,816 and the wave's 3,526.

   On the stand-in Dome every spot is then ironed at least 9 minutes after it was printed (2 at the
   least before). The cost is 8 minutes a run: 16 on the Dome, 8 on the ramp and the wave.
5. **Travel**: v0 relies on the slicer's z-hop (in slicer space, unwarped to real space) — adequate for the
   test parts; M3 replaces it with `Z_safe` from §2.2 along the travel path (+ clearance margin).

## 5. Layer field v1 (planned, M2): optimised, multi-patch, time-ordered

Goal: replace the closed-form ramp with an optimised field like QuickCurve/CurviSlicer, but constrained by
the **true directional clearance** instead of a slope proxy.

Unknowns: layer surfaces g_k(x, y) for the K band layers on each top patch P (connected region of S with a
single top skin), sampled on the grid.

Objective (convex QP):
  min Σ_k Σ_p w_s·|∇²g_k|² + w_t·(g_K − S)²_{p ∈ P} + w_u·(g_{k+1} − g_k − h)²

Constraints:
- thickness: h_min ≤ g_{k+1} − g_k ≤ h_max
- top: g_K ≤ T (envelope from §2.3, already collision-safe for the *final* shape)
- time-ordered clearance: when printing layer k at p, the material present is
  H_k(q) = max(g_k(q) for already-printed q, g_{k−1}(q) otherwise) — so for the k-th layer we only need
  g_k(p) + C(q − p) ≥ g_{k−1}(q) ∀ q (a *linear* constraint per (p, q) pair inside C's support), which is
  weaker than the all-final assumption in §2.3 and buys back volume on domes.
- bottom: g_0 = z_b plane.

Solver: OSQP / scipy `HiGHS` on sparse matrices (K ≈ 20–40 layers × 10⁴–10⁵ cells → 10⁶ variables;
needs coarse-to-fine or per-patch decomposition). Clearance constraints are activated lazily (solve,
check with the dilation of §2.2, add violated pairs, re-solve) — usually a handful of rounds.

## 6. Flow, feeds and kinematics — `planning/feed.py`

- **Flow:** E_real = E_slicer·J (thickness scales, width constant). Assumes the slicer's bead model
  (rounded rectangle) holds for t ∈ [0.08, 0.28] — to be checked by the flow coupons ([07](07-validation-plan.md) §3).
- **Z speed:** each modified move with Δz is capped at F ≤ v_z,max·60·L/|Δz| (v_z,max = 20 mm/s on P1S).
- **Volumetric:** F ≤ 60·Q_max·L/(E·A_fil), L the move's 3D length (F is the speed along all of it),
  Q_max the chosen filament's melt limit from its Bambu Studio profile: 21 mm³/s for Bambu PLA Basic,
  3.2 for Generic TPU, 12 for Bambu TPU 95A HF, 2.8 for Bambu TPU 90A (`data/filaments/`). Bambu Studio
  slows its own moves to it; bent layers up to J = 1.4 thick need this second cap, and with TPU it
  binds on most of the curved top.
- **From where the nozzle is:** a rewritten move is written with all three axes, so the printer goes
  from the end of the move before it, whatever the move's own start says, and L must be measured from
  there. `io/gcode.rechain` starts every rewritten move that follows another at that move's end, before
  the caps and the safety check (§8) run. Up to 0.1.7's fix, edge polish (§7) left polished runs
  starting up to 0.1 mm away from the nozzle; on the ring in Generic TPU the caps then measured moves
  up to 13 % longer than printed, and the finished file melted 3.63 mm³/s against the profile's 3.2.
- **Z acceleration** (500 mm/s²): a Z ripple of amplitude A and wavelength λ at speed v needs
  A·(2πv/λ)² ≤ 500. Planned: per-move curvature check, slow down where violated (M3).

## 7. ZAA on the residual (M2 wiring) — `toolpath/zaa.py`

After unwarp, the remaining error is R = S − T (where the envelope clamped) plus the sub-layer aliasing of
layers *above* T (shifted-identity region). Run ZAA with the true surface S on `Top surface` + `Outer wall`
moves of the top layers: dz = clamp(S − z, ±h/2), E ×= (t + dz)/t, walls never raised. Because |dz| < t the
pass is collision-safe by construction except for raised walls (which are disabled).

The path stays joined up (0.1.7): a run of polished moves leaves the slicer's path and comes back to it
(dz = 0 at its first and last points, where it meets an unpolished move); two polished moves that follow
on from each other meet at one height, the one nearer the slicer's path (so a top handing over to a wall
doesn't raise the wall); a move with no XY travel (a deretraction on the spot) isn't polished, which would
only bob the nozzle up and back down.

## 8. Verification — `sim/`

- **Deposition model:** bead top = nozzle z over a disk of radius w/2 around the path; surface error
  = deposited top − S. Compare planar vs non-planar RMS. (Toy, but monotone in the quantities we optimise.)
- **Collision check (M3):** replay the program; maintain H on the grid; at each extrusion/travel point check
  z_nozzle ≥ Z_safe(p) from the *current* H, then update H with the bead. Any violation blocks emission.
  Ironing is checked but not deposited: it adds a tenth of a layer, and on a slope its nozzle rides on
  the uphill edge of its flat, above the printed top under it. Deposited (0.1.6), its heights made the
  ring sample's outer wall, printed earlier in the same layer, fail the check (`safety.py`).
  The tip is checked where it goes: a bent move that starts exactly where the checked bent move before it
  ended skips its first point. The nozzle was there already, and the layer it finished counts as fresh
  material there. Without this rule, the unturned ramp in two passes (TPU) was refused at one point,
  0.003 mm past the tolerance: a layer change lifting off from where the layer's last bent move ended. A
  move that comes down to that point from elsewhere is still checked (`tests/test_safety.py`).
