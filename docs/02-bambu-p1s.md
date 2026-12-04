# 02 — Bambu Lab P1S (0.4 mm, PLA): the hard constraints

*Sources: Bambu Studio / OrcaSlicer source and system profiles fetched from raw.githubusercontent.com
(master/main, Dec 2026 — line numbers drift), OpenBambuAPI docs, and the bambulabs_api, bambu-printer-mcp,
bambox, bambuuzle, FullControl, ZAA, GCodeZAA projects. Snippet-only claims are marked. The machine-readable
version of everything here is in `data/` (see [data/README.md](../data/README.md)).*

**URL prefixes:** BS = `https://raw.githubusercontent.com/bambulab/BambuStudio/master`,
ORCA = `https://raw.githubusercontent.com/OrcaSlicer/OrcaSlicer/main`.

## A. Toolhead geometry (the collision envelope)

1. **Bambu's own model** (the only official data):
   - `nozzle_height` = **4.2 mm** for P1S/P1P/X1C/P2S (4.76 for A1/A1 mini) — "height of nozzle tip"
     (BS `src/libslic3r/PrintConfig.cpp` ~L3093).
   - `MAX_OUTER_NOZZLE_RADIUS 4` (BS `src/libslic3r/Print.hpp` L45): within r = 4 mm *only the nozzle cone*
     exists; "the head body sits above the nozzle cone".
   - Print-by-object clearances (P1S effective): `extruder_clearance_radius` 57, `_max_radius` 68,
     `_height_to_rod` 34, `_dist_to_rod` 33, `_height_to_lid` 90. Deliberately conservative keep-out shapes.
2. **Directional estimate** (PancakeSlicer `bambu-p1s.json`, photo/CAD-derived, `calibrated=false`), nozzle-tip
   frame, +X right, +Y rear:
   | feature | XY extent (mm) | bottom Z above tip (mm) |
   |---|---|---|
   | nozzle tip flat | r ≤ 0.3 | 0 |
   | nozzle cone | r 0.3 → 3.5 | 0 → 3.5 (≈40° from vertical) |
   | silicone sock | x ±4.5, y −5.2…4.5 | 4.0 |
   | ceramic heater clip | x ±4, y −5…4 | 5.0 |
   | duct outlets (L/R) | \|x\| 10…24, y −13…5 | 5.0 |
   | duct outer walls | \|x\| 24…30, y −15…8 | 8.0 |
   | duct risers | \|x\| 10…35, y −20…12 | 14.0 |
   | hotend fan | x −14.25…10.75, y ±8 | 15.0 |
   | front housing | x ±35, y −25…0 | 18.0 |
   | carriage | x ±35, y 8…33 | 24.0 |
   | X gantry | all x, y ±33 | 34.0 |
   → encoded in `data/toolheads/bambu_p1s_stock.json` (margin 0.5 mm); Bambu's cylinder model in
   `data/toolheads/bambu_keepout_cylinder.json`. See the map: ![P1S clearance map](img/p1s_clearance_map.png)
3. **Not found / unverified:** official STEP of the toolhead; exact nozzle cone angle; tip-flat diameter
   (0.6 mm per PancakeSlicer, 1.1 mm per fich-l — they disagree); sock/duct heights measured on a real P1S.
   → **Measure before trusting** ([07-validation-plan.md §1](07-validation-plan.md)).
4. **Community limits:** fich-l/OrcaSlicer-Nonplanar: **12° / 5 mm verified on P1S** (and X1C, A1, A1 mini…).
   P2S non-planar Benchy pack up to 19° (P2S only). A1 mini ≈ 6.5 mm bed-to-cooler (anecdote). FullControl/CodePen
   author: the silicone sock hits the last two ridges (A1 mini).
5. **Design consequence:** within the duct span (|x| 10–24 mm) material must stay < ≈4.5 mm above the current
   tip ⇒ rises along **X** limited to ≈ atan(4.7/24) ≈ 11° over the duct span; rises along **Y** are limited
   mainly by the sock and cone (much more permissive). *Rotate the part so long rises run front-to-back.*

## B. Motion limits & machine profile (`data/printers/bambu_p1s_0.4.json`)

| | X / Y | Z | E |
|---|---|---|---|
| max speed (mm/s) | 500 | **20** | 30 |
| max accel (mm/s²) | 20000 | **500** | 5000 |
| max jerk (mm/s) | 9 | 3 | 2.5 |

- Build volume 256 × 256 × 250 mm; `bed_exclude_area` 0,0–18,28; `extruder_offset` **0×2** (G-code Y = plate Y − 2).
- Retraction 0.8 mm @ 30 mm/s; z-hop 0.4 (Auto Lift); wipe 2 mm.
- **Relative E is mandatory** ("Must use relative e distance for Bambu printer"); start G-code sets M83.
- Default process "0.20mm Standard @BBL X1C": outer wall 200, inner 300, sparse 270, solid 250, top 200, travel
  500 mm/s; accel 10000 (outer wall 5000, top 2000); **arc fitting ON**; line width 0.42; 2 walls; 5 top / 3 bottom
  shells; `travel_speed_z` 0 ("limited by printer's ability").
- **Implications:** path speed on a slope θ ≤ 20 / tan θ (113 mm/s @10°, 55 @20°); a Z ripple of amplitude A and
  wavelength λ at speed v needs A·(2πv/λ)² ≤ 500 mm/s². Arc fitting must be **off** for the warped slice.
- Profile files (download/flatten with `scripts/fetch_vendor_profiles.py`): `machine/Bambu Lab P1S 0.4 nozzle.json`
  → `fdm_bbl_3dp_001_common` → `fdm_machine_common`; G-code lives in `… template machine_start_gcode.json` etc.
  Verbatim templates: `data/gcode/p1s_0.4_*.gcode.tpl`.

## C. PLA defaults (`data/filaments/bambu_pla_basic.json`)

Bambu PLA Basic @BBL P1S 0.4: nozzle **220 °C** (190–240), bed **55 °C** textured/hot (35 cool), flow ratio
**0.98**, max volumetric **21 mm³/s** (Generic PLA: 12), fan 100 %, slow-down layer time 4 s, density 1.26.
**No M900 in Bambu-sliced P1S G-code** — pressure advance comes from the printer's stored flow-dynamics value
("Useless for Bambu Printer").

## D. Firmware behaviour

- **G2/G3** XY arcs: supported (arc fitting default). Helical arcs with Z are used by Bambu itself (G17 + `G2 Z.. I.. J.. P1`).
  anyplanar linearises arcs before warping (`io/gcode.py`).
- **Combined XYZ moves** are clamped per-axis by firmware (Z 20 mm/s); Bambu's own spiral/slope lifts do this.
  anyplanar plans F explicitly (`planning/feed.py`) so timing and pressure behaviour are predictable.
- **Soft endstops are turned OFF** by the start G-code (`M221 X0 Y0 Z0`) — the generator must bound-check itself.
- Bed mesh: `G29 A X.. Y.. I.. J..` probes only the first-layer bbox; `G29.2 S0/S1` toggles ABL; behaviour
  outside the probed area / with Z unverified.
- Small-segment throughput: no Bambu figures found; Bambu relies on arc fitting to cut segment counts; A1 users
  report stutter on dense short G1 travels ⇒ resample adaptively (curvature-based), not blindly at 0.1 mm.
- Known custom-G-code issues: FullControl prints "start above the bed" without Bambu's start G-code; first print
  after power-up may stop extruding (FullControl note) — re-print.

## E. File format & getting the job onto the printer

**`.gcode.3mf` = ZIP** (BS `src/libslic3r/Format/bbs_3mf.cpp`): `Metadata/plate_N.gcode`,
`Metadata/plate_N.gcode.md5` (**uppercase hex MD5**), `slice_info.config`, `model_settings.config`,
`project_settings.config` (~550 keys), thumbnails (`plate_N.png`, `plate_no_light_N.png`, `top_N.png`,
`pick_N.png`), `plate_N.json`, `filament_sequence.json`, `3D/3dmodel.model`, `[Content_Types].xml`, `_rels/.rels`.

What the printer validates is **contested** (bambulabs_api zips only `plate_1.gcode`; OpenBambuAPI says the
HEADER/CONFIG/EXECUTABLE comment blocks are required or it hangs at "Unzip"; bambox says it validates
project_settings, array lengths, model id, MD5). **Safest:** slice a real P1S job, keep the package, swap
`plate_1.gcode`, recompute the uppercase MD5 → `anyplanar/io/bambu.py::write_gcode_3mf`.

**G-code comment structure Bambu Studio / the printer parse:** `; HEADER_BLOCK_START` … (`; total layer number`,
`; max_z_height`, filament totals) … `; HEADER_BLOCK_END`; `; CONFIG_BLOCK_START/END`; `; EXECUTABLE_BLOCK_START`;
`M73 P.. R..` progress; `; MACHINE_START_GCODE_END`; per layer `; CHANGE_LAYER`, `; Z_HEIGHT:`, `; LAYER_HEIGHT:`,
`M73 L{n}`, `M991 S0 P{n-1}` (layer notify); `; FEATURE: <role>`, `; LINE_WIDTH:`; `M624/M625` = skip-object
labels (not timelapse); timelapse `M971 S11 C10 O0` + `M1004 S5 P1`; `; MACHINE_END_GCODE_START`;
`; EXECUTABLE_BLOCK_END`. Motion does not depend on these; progress/layer display/timelapse do.

**Ways to send:**
1. **Bambu Studio:** open the `.gcode.3mf` → Print/Send. (Opening a bare `.gcode` = preview-only; Print shows
   "does not support sending .gcode files to print directly… send it to the printer and start from the printer".
   That's the Reddit "press Send, start from Device › Storage" step.)
2. **SD card** (FAT32, root) — plain `.gcode` reported to work with mixed results; `.gcode.3mf` preferred.
3. **LAN:** FTPS implicit TLS **:990** (user `bblp`, password = access code) + MQTT TLS **:8883**
   (`device/{SERIAL}/request`), `project_file` / `gcode_file` commands. Since P-series firmware **01.08.02.00**
   third-party LAN control needs **LAN-only + Developer Mode**. Tools: bambulabs_api, bambu-printer-mcp
   (tested P1S routing: upload to `/cache/…`, `.gcode.3mf` via `gcode_file`), bambox, bambuuzle.

## F. Headless slicing (the "slice" step of warp → slice → unwarp)

- **Bambu Studio CLI:** `--slice 0 --export-3mf f.3mf --load-settings "machine.json;process.json"
  --load-filaments "f.json" --outputdir … --arrange 0|1 --orient --min-save --curr-bed-type … --key=value`.
  Precedence CLI > loaded JSON > 3MF settings. JSONs must be **fully flattened** (no `inherits`) →
  `scripts/fetch_vendor_profiles.py` writes `data/vendor/bambustudio/flattened/*.json`.
- **OrcaSlicer CLI:** same core flags + `--strict`, `--export-settings -`, `--inspect-mesh`, `--repair`.
  `--export-3mf` wants a name *relative to* `--outputdir`; headless shader errors are harmless.
- Linux: AppImage / Flatpak (`com.orcaslicer.OrcaSlicer`, `com.bambulab.BambuStudio`); Docker
  `ghcr.io/maziggy/orca-slicer-api`, `ghcr.io/maziggy/bambu-studio-api` (amd64). Wrapper: `anyplanar/slicer.py`.

## Appendix — verbatim P1S templates

`data/gcode/p1s_0.4_start.gcode.tpl`, `p1s_0.4_end.gcode.tpl`, `p1s_0.4_layer_change.gcode.tpl`,
`p1s_0.4_time_lapse.gcode.tpl` (Bambu Studio, AGPL-3.0). Placeholders to fill when *not* going through the
slicer: `bed_temperature_initial_layer_single`, `filament_type[initial_extruder]`, `nozzle_temperature_initial_layer`,
`initial_extruder`, `flush_volumetric_speeds[]`, `flush_temperatures[]`, `first_layer_print_min/size` (G29 area),
`outer_wall_volumetric_speed`, `curr_bed_type`, `max_layer_z`.
