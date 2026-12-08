# 09 — The anyplanar app

A double-click desktop app for people who don't want a command line. You drop a model, press **Make it
smooth**, and open the result in Bambu Studio to print as usual.

![The app after analysing a model](img/app_review.jpg)

## Getting it

The app is built for Windows, macOS (Apple silicon and Intel) and Linux by the **Build app** GitHub
Actions workflow (`.github/workflows/build-app.yml`) on every push that touches the code:

1. Open the [latest release](https://github.com/assumingtaxes/anyplanar/releases/latest) and download your
   file from **Assets** (not "Source code", which is for developers). Builds of every push are also under
   **Actions → Build app** (sign-in needed). Publishing a release, or pushing a tag like `v0.2.0`, builds
   the files and attaches them to it.
2. Install it:
   - **Windows:** run `anyplanar-setup-windows.exe`. It installs for your user only (no admin rights) and
     adds anyplanar to the Start menu. The `-portable.zip` runs without installing.
   - **macOS:** unzip and drag `anyplanar.app` to Applications. The app isn't signed by Apple yet, so the
     first time, right-click it and choose **Open**. On macOS 15 and later, open it once, then go to
     **System Settings → Privacy & Security → Open Anyway**.
   - **Linux:** extract `anyplanar-linux.tar.gz` and run `anyplanar/anyplanar`. It opens in your web
     browser.

You also need **Bambu Studio** installed, the normal one from Bambu Lab. anyplanar finds it in the usual
places. If it doesn't, the button at the top right lets you point to it.

From source: `pip install -e ".[app]"`, then run `anyplanar-app` (or `python -m anyplanar.app`). Without
`pywebview` it opens in the browser instead of its own window.

## Using it

1. **Drop a model** (3MF, STL or OBJ) onto the window, or try one of the samples. anyplanar checks the top
   surface against the P1S print head and colours the model:
   - **green**: prints smooth with curved layers;
   - **orange**: curved layers can't reach it without the head (mostly the low fan ducts) touching the
     part, so they end more than 0.05 mm under it, and it gets edge polishing (Z anti-aliasing)
     instead: that lifts the top's lines by up to 0.1 mm. The smooth % in the ring counts the same
     areas (up to 0.1.13 the view coloured only what was more than 0.08 mm out, so a top 0.05 to
     0.08 mm out showed green while the ring left it out);
   - **grey**: printed normally (walls and the underside).

   Sometimes the head can't reach the middle of a top only while the rest is printed. On a dome, the
   fan ducts would pass over the sides, which are printed up to the top by then. Since 0.1.9 such a
   middle gets its own set of curved layers, printed last, after everything else is finished, and the
   panel says so. The **Dome** sample is all green this way (70 % before). Where its second set meets
   the first, about 20 mm from the middle, the second set's layers thin out and end in 0.08 mm steps.
   Since 0.1.10 the top 1 mm (*Top skin*) is printed in even 0.2 mm layers that follow the surface,
   carried on through the first set where the second is thin, and the second set has an even number
   of layers, so the top lines run the same way on both sides of where they meet.

   The panel says how much of the curved top will be smooth. It also notes whether the part was turned on
   the plate to give the head more room, and anything odd (for example a model that looks like it was
   exported in metres or inches).
2. **Make it smooth.** anyplanar squashes the curved top flat, has Bambu Studio slice it in the background
   with the stock *P1S 0.4 nozzle* settings and the filament you chose (*Bambu PLA Basic* unless you pick a
   TPU), bends the layers back into curves, polishes the orange areas, caps Z speed and the flow at what the
   filament can melt, and runs a full collision check with the P1S print head. The
   result is saved as `<name>_smooth.gcode.3mf` in `Documents/anyplanar`.
3. **Open in Bambu Studio**: it opens on the **Preview** tab with the curved layers. Press **Print
   plate**. **Don't press Slice again:** that would replace the curved layers with normal flat ones.

The **Print paths** view shows the bent layers of the finished file; the slider steps through them.

### Comparing with a normal print

To see what anyplanar changes, print the same model the normal way next to the smooth one. Under the
finished file, **Make a flat copy** has Bambu Studio slice the model as it always would, in flat layers,
and saves `<name>_flat.gcode.3mf` next to the smooth file. It is a plain Bambu Studio print: the stock
*P1S 0.4 nozzle* settings with what you chose in anyplanar (filament, plate, infill, supports, a top skin
as thick as *Top skin*, and Bambu Studio's own top ironing if you picked any ironing). It sits at the
same spot on the plate, turned the same way. **Open** it in Bambu Studio and press **Print plate**.

The **Ramp** sample shows the difference best: in flat layers its slope climbs 12.5 mm in about 60
stair-steps of 0.2 mm, and the curved layers follow it without any. **Slope steps** (six ramps, 2° to
30°) is for finding how steep a slope curved layers still print well: all six are in reach on paper
(the 30° one only because anyplanar turns the part so the head has room), so print it and look at the
steepest ones. Its flat copy shows how the steps grow wider as the slope gets shallower.

**Corrugated** (since 0.1.12) is a fine texture: ten waves 5 mm apart on a 50 × 30 mm strip, 0.6 mm
from trough to crest. That is as deep as waves 5 mm apart can be with their steepest part (20.7°)
still within what curved layers follow along X and Y, so it prints all curved without being turned.
*Smooth* irons it as it irons the Ramp: straight lines across the waves, back and forth, with the
plastic laid on the way down each slope.

If you change a setting afterwards, the flat copy no longer matches and the button comes back.

### Finding the limits with Size

*Size* (since 0.1.13) changes a model without CAD, which makes it quick to find how far curved
layers go. Changing Z alone, or X and Y alone, changes the slopes; changing all three together
keeps them but makes the curved top taller or shorter.

On the **Corrugated** sample, Z changes how deep the waves are and X how far apart, and the
steepest slope is atan(π × depth / distance between crests). What the analysis says (the slopes as
the app shows them, measured on its 0.25 mm grid, a little under the exact 23.7°, 26.7° and 29.5°):

| Size (X = Y = 100 %) | waves | steepest slope | in reach |
|---|---|---|---|
| Z 100 % | 0.6 mm deep | 20° | all, not turned |
| Z 116.7 % | 0.7 mm | 23° | all, turned 30° |
| Z 133.3 % | 0.8 mm | 26° | all, turned 45° |
| Z 150 % | 0.9 mm | 29° | all, turned 45° |
| Z 166.7 % | 1 mm | 32° | all, turned 45° |
| Z 200 % | 1.2 mm | 37° | 55 % |

X at 80 % (waves 4 mm apart, still 0.6 mm deep) makes them 25° steep. On paper everything up to
about 32° prints in curved layers when the part is turned so the slopes run diagonally, where the
print head has the most room. How steep the nozzle's flat tip can really follow without pushing
into the line beside it hasn't been printed yet (about 25° by the line width): print the deeper
ones in turn, one change per print, and look for where the waves stop coming out smooth.

Grooves with straight sides reach the limit sooner than waves: a wave is at its steepest only
for a moment, but a straight side is as steep all the way along. Changing Z by one factor and X
by another multiplies the tangent of each slope by Z ÷ X. A corrugated board with 43° sides
(grooves 1.5 mm apart, 0.5 mm deep) at X 500 %, Y 20 %, Z 330 % has grooves 7.5 mm apart and
1.65 mm deep, and its sides are 32° (tan 43° × 3.3 ÷ 5 = 0.62) along half of each groove. Turned
45°, curved layers follow about 29.5°, so they end up to 0.1 mm under the upper half of every
side: 70 % smooth, and edge polishing lifts the top's lines there by the rest (to within about
0.02 mm in a test run). Z 300 % (1.5 mm deep, sides 30°) is all in reach, and so are X 550 % or
X 600 % with Z 330 %. (Sliced with Bambu Studio, 0.1.13 refused Z 300 % at the safety check, "up
to 0.17 mm deep": a false alarm about Bambu Studio's wipe at each layer change, fixed in 0.1.14.)

Scaling all three keeps the slopes but not the room under the print head: the Dome at 200 %
(120 mm across, 22 mm tall) is only 36 % in reach, against all of it at 100 %, because the head's
fan ducts would touch its taller top (at 400 %, 240 mm across, 18 %). Bigger models take longer
to check, most of it planning the curved layers: the Dome takes under half a second at 100 %, 2
seconds at 200 % and about 18 at 400 %, and the Corrugated sample at 200 % (100 × 60 mm) 2 seconds.
Up to 0.1.14 the Dome took 3 seconds, 30 and about 9 minutes, and the Corrugated sample 3.

Expect the smooth print to take longer: in PLA the flat ramp takes about 13 minutes in Bambu Studio's
estimate and the smooth one about 16 with *Grip* ironing, 20½ with *Smooth* (0.1.10's estimates; 20 and
25 in 0.1.9, whose solid top was thicker). Its curved layers get very thin at the low end, so it needs
more solid top layers there: 12 (29 up to 0.1.9).

anyplanar runs once at a time: opening it again while it's open brings the open window forward, and a
model opened with it (for example dropped on its icon) appears there.

### Settings in the panel

| setting | what it does |
|---|---|
| Size | since 0.1.13: the model's X, Y and Z, in % of its file or in mm. With the lock closed (the default) they change together; open it to change one alone. The model is checked again with every change, and the 3D view, the facts (curved layers, height of the curved top, steepest slope) and the print use the new size. The size belongs to the model: the next model starts at 100 %, and *Reset to defaults* keeps it. Files made at another size carry it in their name (`Corrugated_z133.3_smooth.gcode.3mf`). A part too big for the plate is turned down to a size that fits with *Make it fit*. See [Finding the limits with Size](#finding-the-limits-with-size). |
| Room around the print head | *Careful* (default) keeps 1 mm of extra clearance around the sock, ducts and fan. *Standard* keeps 0.5 mm and reaches a little more. The nozzle cone itself is modelled exactly. |
| Turn for the best result | tries 12 rotations about Z and keeps the one where the head can follow the most. It keeps your orientation unless another is clearly better. |
| Polish steep edges | Z anti-aliasing on the areas curved layers can't reach. |
| Iron the top | *Off* by default. *Grip*: Bambu Studio's own ironing (10 % flow, lines 0.15 mm apart, 30 mm/s), bent onto the curved top and lifted on slopes just enough that the edge of the nozzle's flat tip doesn't dig in. Its lines run one way across the whole part, so on a slope they leave a fine, grippy texture (the first ramp print: "lines definitely reduced, feels like sandpaper"). *Smooth*: anyplanar's own ironing over the same area, up and down the slopes: straight lines on a top that slopes one way (the ramp: "excellent"), lines that bend with the slope on tops that curve every way (waves, domes; since 0.1.7). Since 0.1.10, on those every line is ironed downhill with its own plastic and the nozzle glides back up, the lines turn to run parallel over a flat crown, and where a second set of curved layers meets the first the two ironings blend over 1.5 mm. Tuned under *More settings*. Both add print time; the print time shown includes the difference. |
| Filament | *Bambu PLA Basic* (default), *Generic TPU*, *Bambu TPU 95A HF* or *Bambu TPU 90A*: Bambu Studio's own P1S profile for it (temperatures, retraction, cooling, and how fast it melts). Each filament keeps its own ironing and infill settings, so switching back and forth keeps both sets of tweaks. The TPUs feed from the external spool, not the AMS: see [TPU and soft pads](#tpu-and-soft-pads). |
| Plate | the build plate type (for bed temperature). |
| More settings → Infill, Supports | passed to Bambu Studio. |
| More settings → Top skin | how deep the curved top is solid (1 mm by default). Since 0.1.10 it is printed in even 0.2 mm layers that follow the surface (1 mm is 5 layers), and the curved layers' squash goes below it. Where the part is too thin for that (the ramp's low end), the solid top is at least 0.4 mm there. Thinner is softer: up to 0.1.9 the solid top was this thick at its thinnest, 13 layers and up to 3.5 mm on the Dome. |
| More settings → Top lines down the slope | experimental, off by default. Turns the top layer's lines to run straight down the slope where the top has one direction (ramps, waves; not domes). |
| More settings → Smooth ironing | only with *Smooth*: line spacing (0.12 mm), flow (10 %), speed (20 mm/s; TPU 15), press (0.05 mm; TPU 0.02: how deep the uphill edge of the nozzle's flat may press into the top on slopes) and *Cool first* (0 min; TPU 8, since 0.1.11): how long the nozzle waits beside the part before each ironing run, fans on full, so the top printed just before it firms up. Runs that iron less than 2 cm² (narrow steps along a steep edge) don't wait. |

New models start with the settings you used last (except the turn on the plate), so a series of
test prints keeps its tweaks. *Reset to defaults* under *More settings* goes back.

### Tuning the curved top

The practice models print in minutes, so change one thing per print and compare. On the ramp:

1. **Top skin first.** If infill shows through anywhere (it did at the ramp's low end before 0.1.6),
   raise *Top skin*. The low end of the ramp is where the layers are thinnest.
2. **Grip vs Smooth.** Print the ramp once with each at the defaults. Smooth irons up and down the
   slope; on slopes, plastic goes down on the downhill strokes, where the trailing edge of the tip
   smooths it in. It is slower: about 10 minutes of ironing on the ramp against Grip's 5½. The
   time grows with the area of the top, so the wave (60 × 60 mm, all of it curved) takes about
   29 minutes and the Dome about 30 (estimates; the print time shown includes it). On tops that
   curve every way the nozzle glides back up after each line since 0.1.10, and the Dome's two
   ironing runs overlap where they blend (the Dome took 19 minutes in 0.1.9). Wider *Line
   spacing* and a higher *Speed* cut it: 0.2 mm at 30 mm/s takes about 12 minutes on the wave.
3. **Smooth, one setting at a time:**
   - still rough or grainy: lower *Flow* (8 %, then 5 %), or slow down (15 mm/s);
   - fine lines still visible: closer *Line spacing* (0.08–0.1 mm) or a little more *Press* (0.07 mm);
   - shiny ridges or blobs at the ends of the slope: less *Flow*;
   - dull, unchanged surface: more *Press* (0.08 mm) or slower;
   - too slow on a big curved top: wider *Line spacing* (0.15–0.2 mm), then faster (30 mm/s);
   - rough, crumpled or streaked where an ironing run starts, smooth further on (TPU): more *Cool
     first*. Smooth all over: try less, to save time.
4. **Top lines down the slope** (experimental): try it on the ramp with Smooth on and off. The
   finished file's report (`top_lines_vs_fall_line_deg` in the job's `job.json`) says how well the
   lines followed the slope.

Say what you changed and what you felt or saw (rough, grainy, ridged, shiny, dull, holes, where on
the part), and the defaults can be moved to what works.

### TPU and soft pads

anyplanar bends TPU's layers just as it bends PLA's: the print head, the slopes it can follow and
the safety check are the same. What changes is handled for you when you pick a TPU under
*Filament*:

- **It melts slowly.** Bambu Studio's profiles let Generic TPU melt 3.2 mm³ a second and TPU 90A
  2.8, against PLA's 21; TPU 95A HF manages 12. The slicer plans for that, and where curved layers
  come out thicker than it planned, anyplanar slows those moves down to the same limit. Expect
  Generic TPU and TPU 90A to take two and a half to three times as long as PLA (Bambu Studio's
  estimates for 0.1.10: the ramp 44 minutes against 15½, the wave 1 h 6 min against 26), and TPU
  95A HF about a third longer (the Dome: 31 minutes against 24). With *Smooth*, the extra time
  its ironing adds is about half as much again in TPU (15 mm/s) as in PLA: 8 minutes on the
  ramp against 5, 24 on the wave against 16, 27 on the Dome against 20.
- **It retracts less.** Each TPU's own retraction (0.4 mm for Generic TPU, 0.8 mm for Bambu's)
  is used everywhere, Smooth ironing's own travels included: long retractions jam soft filament.
- **Its infill is gyroid**, which flexes evenly in every direction.

Before you print:

1. Put the TPU on the **external spool holder**: the AMS can't feed it. When you send the file
   from Bambu Studio, untick *Use AMS*.
2. **Dry it first.** TPU takes up moisture from the air, and wet TPU strings and bubbles. Bambu's
   [TPU printing guide](https://wiki.bambulab.com/en/knowledge-sharing/tpu-printing-guide) gives
   the drying times and temperatures.
3. The P1S's stock 0.4 mm hotend is fine: Bambu Studio offers all three profiles for it.

**Soft pads (VR face pads and the like).** How soft a pad feels comes mostly from inside it:

- *Infill* (under *More settings*) at 5–15 %: the lower, the squishier. Start at 10 %.
- *Top skin* is how deep the curved top is solid (1 mm by default), in even 0.2 mm layers
  that follow the surface (since 0.1.10; before, the Dome's top was 1–3.5 mm solid). Thinner
  (0.6–0.8 mm) feels softer; too thin and the infill shows through and can be felt.
- TPU 90A is softer than 95A, and as slow as Generic TPU.
- Shape: the curved layers follow slopes up to about 22° (29° diagonally; see
  [how steep](05-algorithms.md#23-printable-envelope-erosion-iterated)). Keep the face side within
  that and it comes out in smooth curved layers; steeper sides (rounded rims, like the ring
  sample's crown) get polished steps instead. For a texture of waves that means no deeper than
  about an eighth of the distance between crests: 0.6 mm for waves 5 mm apart, as on the
  *Corrugated* sample.

**Ironing TPU.** *Smooth*'s defaults for TPU press less (0.02 mm, not 0.05) and iron slower
(15 mm/s, not 20), because TPU gives under the nozzle's flat and springs back. If it smears or
drags, lower *Flow* first. The ramp in TPU with *Smooth* "works great". The Dome in TPU 95A HF
with *Smooth* (0.1.9) came out much better than without it, with four flaws, which 0.1.10 works on:

- a ring where the second set of curved layers meets the first: the two ironings now blend over
  1.5 mm instead of meeting at the edge;
- spokes at the crown, where the lines down the slope ran into the top from every side: over the
  flat crown they now run parallel, turning smoothly into the slope;
- top lines crossing at the ring: the second set now has an even number of layers, and its top is
  even 0.2 mm layers like the rest;
- ridges down the slope that could be felt: only the downhill strokes got plastic, and neighbouring
  lines often ran the same way, so the plastic came in bands (half to one and a half times the
  setting). Now every line is ironed downhill with its own plastic, within ±5 % of the setting.

Ironing the Dome this way takes longer: about 37 minutes in TPU at 15 mm/s (about 24 in 0.1.9).
A wider *Line spacing* cuts the ironing in proportion.

The Dome in TPU 95A HF with *Smooth* (0.1.10) was "definitely better", and smooth on about half of
its top. The rest was rough: inside the ring its left half, outside it the back right quarter.
Those are exactly what each ironing run went over in its first 6 to 7 minutes. The slicer irons a
top right after printing it, each run sweeps round the dome from where it starts, and the TPU
printed just before was still soft. So since 0.1.11 each run first waits 8 minutes for TPU (*Cool
first*), parked beside the part with the fans on full and the nozzle a little cooler so it
doesn't ooze. That adds 16 minutes on the Dome (two runs) and 8 on the ramp. In Bambu Studio's
estimate the whole Dome in TPU 95A HF with *Smooth* takes about 1 h 14 min: 31 of printing, 27
more for the ironing than its own would take, and 16 for the cooling. If it comes out smooth all
over, try 5 minutes, then 3. The Dome on 0.1.11 "made an improvement", with one quarter still a
bit rough.

A test plan, one change per print as with PLA:

1. the ramp in TPU, *Iron the top* Off: as smooth as in PLA? strings or blobs?
2. the ramp in TPU with *Smooth*;
3. the dome in TPU at 10 % infill: squeeze it (too hard, too soft?);
4. *Corrugated* in TPU with *Smooth*: a fine texture, all of it in curved layers; then deeper,
   with *Size* (see [Finding the limits with Size](#finding-the-limits-with-size));
5. your pad.

### Other ways to slice

- **Slice it myself:** anyplanar gives you the squashed model (`<name>_for_slicing.3mf`). Slice it in
  Bambu Studio with the P1S 0.4 nozzle and the filament you chose in anyplanar, without moving, turning or
  scaling it. Export the
  plate (*File → Export → Export plate sliced file*) and drop the `.gcode.3mf` back into anyplanar. You
  can drop it on the start screen too: anyplanar recognises which model it belongs to.
- **Change settings in Bambu Studio first (beta):** anyplanar opens an editable Bambu Studio project
  with the squashed model, the P1S settings and a post-processing script. You change whatever you like
  (infill, walls, supports, colours) and press Slice; Bambu Studio then runs anyplanar, which bends the
  layers before the preview appears. Don't move, turn or scale the part.

## When something goes wrong

| message | what to do |
|---|---|
| *Bambu Studio not found* | Click it (top right) and choose the Bambu Studio program, or use *Slice it myself*. |
| *Bambu Studio stops responding while loading the file ("Processing G-Code from Previous file")* | Its G-code viewer started a new layer at every change of height, and in curved layers that is nearly every move: about 150,000 layers for the wave sample. Files from anyplanar 0.1.4 on set `has_scarf_joint_seam` in the G-code's settings block, which makes Bambu Studio count layers by the slicer's `; CHANGE_LAYER` tags, as it does for its own sloped scarf seams. Make the file again with the latest anyplanar. |
| *Bambu Studio opens the file on Prepare as a flat slab, and slices it when you click Preview* | Files made by anyplanar 0.1.2 and earlier held the squashed model too, and Bambu Studio opens a 3MF with a model as a project to slice. Don't slice it: update anyplanar and press *Make it smooth* again. Since 0.1.3 Bambu Studio leaves the model out (`--min-save`, as its own *Export plate sliced file* does), and opens the file on Preview, ready for *Print plate*. |
| *Bambu Studio couldn't slice the model* | The message gives Bambu Studio's reason and its error code. *It didn't accept the options* means your Bambu Studio is newer or older than anyplanar expects: update anyplanar, or use *Slice it myself*. The exact command and Bambu Studio's log are in the job folder (`slice_command.txt`, `slice_log.txt`). 0.1.1 failed here with *code 4294967294* and Bambu Studio's help text, because it spelled the bed-type option wrong; fixed in 0.1.2. |
| Infill shows through the curved top, or the top has holes | Where the curved top is low, its layers are squeezed thin. Since 0.1.6 anyplanar adds top layers until the top is at least *Top skin* thick everywhere (1 mm). If it still shows, raise *Top skin* under *More settings*. |
| *Safety check failed, so no print file was made* | The finished file would have let the print head touch the part. Nothing was saved. Try *Careful* mode, or tilt the part in your CAD so the curved surface faces up more. Up to 0.1.6 the ring sample (and other tops with steep sides) failed here with ironing on: the check took the height of the ironing, which rides on the uphill edge of the nozzle's flat, for printed material, and checked the layer's outer wall against it. Fixed in 0.1.7. |
| *The sliced part doesn't match the prepared model* | The part was moved, turned or scaled in Bambu Studio, or other parts were on the plate. Slice the squashed model exactly as it came out. |
| *This part doesn't fit on the P1S plate* | The model is larger than 256 × 256 mm, often because it was exported in the wrong units. |
| The window freezes or shows *Not responding* (seen with 0.1.0 on Windows, fixed in 0.1.1) | Close the stuck window (Windows offers *Close the program*), or end **anyplanar** in Task Manager → Processes, then open it again. Install the latest release over the old one; the installer offers to close a copy that's still running. If it happens again, please send `app.log` (below): a window that hasn't finished loading after 45 s writes what each part of the app was doing into it. |

Where anyplanar keeps its files:

| what | Windows | macOS | Linux |
|---|---|---|---|
| finished files | `Documents\anyplanar` (change it in Settings) | `~/Documents/anyplanar` | `~/Documents/anyplanar` |
| jobs, logs, settings | `%LOCALAPPDATA%\anyplanar` | `~/Library/Application Support/anyplanar` | `~/.local/share/anyplanar` |

Each job folder holds the original model, the analysis, the squashed model, the slicer command and log,
and the result. `postprocess.log` records every run of the Bambu Studio hook; `app.log` holds errors from
the windowed app (one line per start, with the version). `instance.json` tells a second launch where the
open window is; it's removed when anyplanar closes.

## How it's built

```
anyplanar.exe / anyplanar.app  (PyInstaller, packaging/anyplanar.spec)
 └─ app/launcher.py   native window (pywebview: WebView2 / WKWebView) or the default browser;
                      "--postprocess" makes the same executable the Bambu Studio hook
                      one instance: a second launch asks the open one to come forward
                      (POST /api/focus, found through instance.json) and exits
     └─ app/server.py   local HTTP server on 127.0.0.1, random port, per-session token
         ├─ app/web/    index.html · app.js · viewer.js (three.js) · style.css
         ├─ engine.py   jobs: create → analyze → prepare → finish (shared with CLI and hook)
         ├─ integrations/bambu_studio.py   find Bambu Studio, write profiles, CLI slice, open files,
         │                                  editable project with the post-processing hook
         └─ safety.py   replays the finished G-code against the physical P1S head
```

- **Why a local web page in a window:** one UI for all three platforms, a real 3D viewer (three.js), and
  the same Python engine the command line and the hook use. The server only listens on the loopback
  interface. It checks the `Host` header (against DNS rebinding) and needs a random per-session token
  on every API call, so other web pages open in your browser can't use it.
- **Why not a Bambu Studio plugin:** Bambu Studio has no plugin API. It offers three hooks: its command line
  (`--slice … --export-3mf`), opening `.gcode.3mf` files for printing, and post-processing scripts (the
  `post_process` process setting, run after every slice with the G-code path appended). anyplanar uses
  all three.
- **API:** `GET /api/status`, `POST /api/jobs` (raw file body, `X-Filename`), `POST /api/samples/<id>`,
  `POST /api/jobs/<id>/analyze|options|make|flat|prepare|import|open|reveal` (`open` and `reveal` take
  `{"what": "result"|"flat"}`), `GET /api/jobs/<id>`,
  `/preview`, `/toolpaths`, `/download/warped|result|flat`, `GET /api/tasks/<id>` (progress of long steps),
  `GET|POST /api/settings`, `POST /api/import` (sliced file → matching job), `POST /api/heartbeat`,
  `POST /api/focus` (a second launch hands over to the open window).
- **The native window:** pywebview exposes every public attribute of the `js_api` object to the page and
  walks into attribute objects from a background thread. `DesktopApi` keeps its window reference private
  (`_window`): in 0.1.0 a public `window` attribute made pywebview crawl the native Windows form, which
  could freeze the window and keep a closed app's process alive. The launcher also ends the process
  outright once the window closes, so nothing lingers.
- **Bambu Studio's own moves:** the P1S G-code wipes the nozzle on the steel strip behind the plate
  (circles at Y≈260, Z −1.01) and, for the timelapse, parks at X −13 on every layer. anyplanar
  writes the slicer's arcs back exactly as they were unless it bends them, never changes the
  height of a point off the plate, and the safety check judges only the moves anyplanar changed
  (`tests/test_integration.py::test_bambu_machine_moves_are_left_alone`). The first real Bambu
  Studio run failed the check on these moves before this was in place.
- **The end of the print:** after the last line Bambu Studio wipes along it, retracts and lifts in a
  small spiral (`G3 Z… P1`) before its end G-code. These moves still sit at the flat top layer's
  height in the sliced file, so anyplanar bends them with the print (up to the end G-code's opening
  comment, or a lift of more than 1 mm). Left flat, the spiral started half a millimetre inside the
  dome's curved top (`test_bambu_end_of_print_lift_follows_the_curved_top`).
- **Ironing a curved top:** with *Iron the top* on, Bambu Studio irons the squashed model's flat top
  like any flat top. *Grip* bends that pass with its layer, so it runs along the curved top, keeping
  Bambu Studio's flow instead of scaling it with the layer thickness. On a slope, the flat of the
  nozzle tip (0.3 mm radius) is tilted against the surface, so each ironing point is raised until no
  part of the flat presses more than 0.05 mm into what is already printed. *Smooth* replaces each
  stretch of Bambu Studio's ironing with anyplanar's own lines over the same area, laid along the
  fall line, and starts and ends where Bambu Studio's did, so the rest of the program carries on
  unchanged (`src/anyplanar/toolpath/ironing.py`, [05-algorithms.md](05-algorithms.md) step 4b).
  The safety check covers both like every other bent move.
- **Thin curved layers, thick enough top:** bending keeps the number of layers but not their
  thickness. The ramp's low end is 2 mm high, so its 51 curved layers are 0.035 mm thick there,
  and Bambu Studio's 5 top layers made a 0.18 mm skin: the first ramp print showed the infill
  through it. anyplanar now asks for enough top layers that the thinnest place gets *Top skin*
  (29 for the ramp).
- **Speed:** finishing a sliced file takes 2–5 s for the sample parts. The safety check evaluates the
  nozzle cone only at the cells the nozzle visits, and filters body boxes on a crop, skipping any box
  that sits above everything printed so far. Unwarp and edge polishing sample the layer field once for
  the whole program instead of once per move.

## What has and hasn't been verified

| | status |
|---|---|
| analyse → prepare → slice → finish → safety check, through the app and its API | **tested** (`tests/test_app.py`, Playwright walk-through), with **PrusaSlicer** standing in for Bambu Studio (`ANYPLANAR_ALLOW_PRUSA=1`), since Bambu Studio can't be installed in the build environment |
| PyInstaller build starts, serves the page, analyses a sample, hook passes unrelated G-code through | **tested** on Linux; Windows/macOS run the same smoke test in CI (`packaging/smoke_test.py`) |
| Bambu Studio command-line slice (flags, `--curr-bed-type`, `result.json` errors, placement with `--arrange 0`) | first run on Windows (0.1.1) failed: the bed type went in as `--curr_bed_type`, and Bambu Studio only accepts option names with dashes. Fixed in 0.1.2, with every flag checked against Bambu Studio's source in `tests/test_integration.py`. The **bambu-studio** CI job makes the samples smooth through the latest Bambu Studio Linux release on every push (`packaging/bambu_slice_check.py`): with Bambu Studio 2.9.2 both the wave and the dome slice, bend and pass the safety check. 0.1.2's files still held the squashed model, so Bambu Studio on Windows opened them as a project and re-sliced them flat; since 0.1.3 the job also checks that the finished file holds no model (Bambu Studio's condition for opening it on Preview), and that its G-code tells Bambu Studio's viewer to count layers by tag. On Windows, a file without the model opened on Preview with *Print plate* ready, but the viewer stopped responding on about 150,000 layers; the layer-tag fix for that (0.1.4) is not yet confirmed in the Bambu Studio window, and nothing has been printed on a P1S yet |
| *Iron the top*: Grip (0.1.5) | **printed** on a P1S (ramp): the lines of the top are much reduced, but the surface feels like fine sandpaper; the low end showed infill through the top (fixed by *Top skin* in 0.1.6). The **bambu-studio** CI job makes the ramp with Grip through Bambu Studio 2.9.2: 19,835 ironing moves from Z 2.05 to 14.40 mm (top 14.41 mm), safety check passes |
| *Iron the top*: Smooth, *Top skin*, *Top lines down the slope* (0.1.6) | **tested** with PrusaSlicer standing in for Bambu Studio (`tests/test_ironing.py`): the ramp's ironing runs within 15° of the fall line, its top gets 29 layers (≥ 1 mm where thinnest), and with *Top lines down the slope* its top lines run along the slope (a wrongly guessed fill direction is measured and sliced again). Through Bambu Studio 2.9.2 (the **bambu-studio** CI job): the ramp gets 29 top layers; with *Top lines down the slope* Bambu Studio sliced the top lines at the predicted angle first time (0 deg from the fall line, printed alternately up and down the slope); Smooth irons the ramp with 99 % of its line length within 15 deg of the fall line (19 min 43 s + 5 min ironing) and the dome with 94 % (29 min 35 s + 22 min); all pass the safety check (the dome only once the slicer's wipe after ironing was raised too). **Printed** (0.1.6, P1S, PLA): the ramp with Smooth "excellent"; the wave with Smooth worse than without ironing, with a petal-shaped pattern, and about 4 × the print time. The petals were the 8 direction patches of straight lines; 0.1.7 irons curved tops with lines that bend with the slope (tested with PrusaSlicer standing in: on the wave all of the ironing within 5° of the fall line against 48 %, plastic per area 0.0197 mm for 0.0200, every point under the tip's flat, ironing time 28 min against 47; the ramp's ironing unchanged). Not yet printed |
| TPU (0.1.7): Generic TPU, Bambu TPU 95A HF, Bambu TPU 90A | **tested** with PrusaSlicer standing in for Bambu Studio: the ramp and the ring in Generic TPU with Smooth, the dome in 95A HF and the wave in 90A with Smooth all pass the safety check, and no move of the finished files melts faster than the filament allows (within 1 %, the rounding of the written coordinates; before a fix in 0.1.7, edge polish let the ring in Generic TPU reach 3.63 mm³/s against 3.2). Through Bambu Studio 2.9.2 (the **bambu-studio** CI job): the ramp in Generic TPU with Smooth (1 h 5 min + 8 min ironing), the dome in 95A HF (27½ min) and the wave in 90A with Smooth (1 h 34 min + 24 min) pass the safety check, their files carry the TPU's own profile, type and temperature, and their fastest moves melt 3.21, 12.14 and 2.89 mm³/s against 3.2, 12 and 2.8 (90A's flow ratio is 1.029). **Printed** on a P1S: the ramp in TPU with Smooth, "works great" |
| the ring and slope_steps samples (0.1.7) | **tested** with PrusaSlicer standing in: both with ironing Off, Grip and Smooth pass the safety check (the ring failed it with ironing on up to 0.1.6; see *When something goes wrong*). The ring is mostly out of reach of curved layers (2 %: its crown is steeper than the nozzle's flat can follow), so it tests edge polish and the safety check; slope_steps (all of it curved) tests how steep a slope curved layers follow. Through Bambu Studio 2.9.2: the ring with Smooth (11 min 57 s + 1 min ironing, 2 % in reach) and slope_steps with Grip (20 min 24 s, all in reach) pass the safety check. **Not yet printed** |
| curved layers in passes (0.1.9): the Dome's middle printed last | **tested** with PrusaSlicer standing in (`tests/test_passes.py`): the Dome is all in reach (70 % with one set of curved layers), and its middle's layers come after all the others; with *Careful*, *Standard*, Smooth ironing and TPU 95A HF it passes the safety check without the head touching anywhere. The other samples' files are unchanged. Through Bambu Studio 2.9.2 (the **bambu-studio** CI job): the Dome is all in reach in PLA with Smooth (27 min 59 s + 9 min ironing; 0.1.8: 70 % in reach, 29 min 35 s + 9 min) and in TPU 95A HF (26 min 7 s; 0.1.8: 27 min 30 s), all 39,765 printing moves of its middle come after those of the rest, and both pass the safety check. The other samples' print times are unchanged, within the few seconds by which Bambu Studio's own estimate varies from run to run. **Printed** on a P1S (the Dome in TPU 95A HF with Smooth): "MUCH better", but with a ring where the passes meet, spokes at the crown, top lines crossing at the ring, and lines down the slope that can be felt (reflections, not specks; nothing to pull off). The ironed top was much stiffer than the sides. All of these are worked on in 0.1.10 |
| even top skin, softer top, Smooth ironing downhill (0.1.10) | **tested** with PrusaSlicer standing in (`tests/test_passes.py`, `tests/test_ironing.py`): the Dome's top 1 mm is in even 0.2 mm layers on more than 95 % of it outside the second pass's rim (on the rim, pass 1's top layers carry the skin on), its second pass has 8 layers (7), and every sample passes the safety check without the head touching. Solid top layers: Dome and wave 5 (13), slope_steps 7 (16), rim 6 (15), ramp 12 (29), and the prints take 20–30 % less time (the Dome 26 min 6 s against 34 min 50 s). Smooth on the TPU Dome: every stroke on the slopes downhill, plastic per area 0.95–1.05 of the setting (5th–95th percentile; 0.5–1.5 in bands in 0.1.9), the two passes' ironing blended over 1.5 mm; ironing takes about 37 min (about 24). Through Bambu Studio 2.9.2 (the **bambu-studio** CI job) all 11 cases pass the safety check: the Dome in TPU 95A HF with Smooth 30 min 52 s + 27 min ironing, in PLA 23 min 46 s + 20 min (0.1.9: 27 min 59 s + 9 min); the wave with Smooth 26 min 9 s + 16 min (31 min 4 s + 15 min), in TPU 90A 1 h 6 min 23 s + 24 min (1 h 34 min 6 s + 24 min); the ramp with Grip 15 min 47 s (20 min 6 s), with Smooth 15 min 34 s + 5 min (19 min 43 s + 5 min), in Generic TPU with Smooth 44 min 25 s + 8 min (1 h 4 min 58 s + 8 min); the rim with Smooth 10 min 30 s + 1 min (11 min 57 s + 1 min); slope_steps with Grip 17 min 35 s (20 min 28 s). 0.1.10's first build ironed the wave for 173 min (224 in TPU 90A): its lines closed into loops. Fixed before release (`docs/05-algorithms.md`, *The crown*; `tests/test_ironing.py`). **Printed** on a P1S (the Dome in TPU 95A HF with Smooth): "definitely better", smooth on about half of the top; rough where each ironing run had gone in its first 6 to 7 minutes (the left half of the middle, the back right quarter of the outer part), which 0.1.11 works on. The ring still shows as a line |
| cooling before Smooth ironing (0.1.11) | **tested** with PrusaSlicer standing in (`tests/test_ironing.py`, `tests/test_filament.py`, `tests/test_app.py`): before each run that irons at least 2 cm² the nozzle retracts, rises 1 mm above everything printed, parks 10 mm beside the part (not beside the purge line), turns the fans to full and cools 60 °C until the last minute, waits with `M400 S60`, then puts the fans back as they were and returns. The ironing itself is unchanged. Settings saved before 0.1.11 take the filament's starting value (8 min for the TPUs). On the TPU Dome every spot is ironed at least 9 minutes after it was printed (2 before). The rim's 22 small runs don't wait. Every sample passes the safety check. Through Bambu Studio 2.9.2 (the **bambu-studio** CI job) all 11 cases pass the safety check: the Dome in TPU 95A HF with Smooth 30 min 52 s + 27 min ironing + 16 min cooling, the ramp in Generic TPU 44 min 25 s + 8 min ironing + 8 min cooling, the wave in TPU 90A 1 h 6 min 23 s + 24 min ironing + 8 min cooling; the PLA cases as in 0.1.10 (none of them waits). **Printed** on a P1S (the Dome in TPU 95A HF with Smooth): "made an improvement, just one quarter is a bit rough, but overall becoming better" |
| the Corrugated sample (0.1.12) | **tested** with PrusaSlicer standing in (`tests/test_app.py`, `tests/test_threemf.py`): all of it in reach (100 %), not turned, 9 layers bent, its top in 5 even layers that follow the waves. In TPU 95A HF with Smooth the ironing runs in straight lines across the waves (its fall lines all lie along the strip, half one way and half the other), back and forth, 9 minutes pressing and 5 going up the slopes without plastic, after one 8-minute cooling wait; melt rate at most 12.0 mm³/s; it passes the safety check without the head touching. Through Bambu Studio 2.9.2 (the **bambu-studio** CI job, now 12 cases, all passing the safety check): in TPU 95A HF with Smooth 12 min 30 s + 8 min ironing + 8 min cooling, all in reach, not turned, every ironing line within 15° of the fall line; the other 11 cases' times are as in 0.1.11. **Printed** on a P1S: "excellent, not perfect, but smooth to the touch"; it looks a little off in two stripes, which the user called "not a big deal - no need to fix" |
| Size (0.1.13) | **tested** with PrusaSlicer standing in (`tests/test_app.py`, `tests/test_threemf.py`) and in the app's page (Chromium): X, Y and Z change the model for the analysis, the 3D view, the slice, the flat copy and the file names; with the lock closed they keep their proportions (X typed as 100 mm took the Corrugated sample from 100 / 100 / 166.7 % to 200 / 200 / 333.4 %); a size bigger than the P1S is refused before anything runs, and a model too big when opened offers *Make it fit*; the next model starts at 100 % with the other settings carried over; *Make it smooth* checks again a size saved without checking. The Corrugated sample at Z 133.3 % (0.8 mm deep, turned 45°) in TPU 95A HF with Smooth passes the safety check without the head touching. Through Bambu Studio 2.9.2 (the **bambu-studio** CI job, now 13 cases, all passing the safety check): Z 133.3 % makes `corrugated_z133.3_smooth.gcode.3mf`, 50 × 30 × 4.8 mm, steepest slope 26°, 0.8 mm of curved top, all in reach after turning 45°, 13 min 23 s + 8 min ironing + 8 min cooling, melt rate at most 12.0 mm³/s, every ironing line within 15° of the fall line; the other 12 cases' times are as in 0.1.12 (within the few seconds Bambu Studio varies from run to run). **Not yet printed** |
| Windows text, the 3D view's orange, the Filament menu (0.1.14) | **tested** (`tests/test_encoding.py`, `tests/test_app.py`, and in the app's page in Chromium): every text file anyplanar reads or writes is UTF-8, whatever the computer's own code page (Windows read the Generic TPU note's "mm³/s" as "mmÂ³/s", and a folder name with characters outside Windows' code page, such as Chinese, could make the slice fail); the whole test suite runs with Python's default-encoding warnings on, without any. The 3D view colours orange what the smooth % leaves out (the Corrugated sample at Z 200 %: 55 % smooth, 49 % of the top orange, against 37 % before). The Filament menu keeps its width (it showed "Generi" beside the long note, which now sits under it) |
| Bambu Studio's wipe at a layer change (0.1.14) | **tested** (`tests/test_gcode.py`, `tests/test_safety.py`) and through Bambu Studio 2.9.2 (the **bambu-studio** CI job, now 15 cases, all passing the safety check): Bambu Studio writes its layer marker first, then wipes back along the layer it has just finished, at that layer's height, and only then lifts. Up to 0.1.13 the wipe counted as part of the next layer, so the safety check compared it with the layer it was wiping: on a 29° flank turned 45°, the check's 0.25 mm height grid put it 0.170 mm under that layer, with 0.167 allowed, and the print was refused (a corrugated board at X 500 / Y 20 / Z 300 %, in Generic TPU and in 95A HF alike). PrusaSlicer wipes before its marker, which is why the runs with it standing in passed. A layer now starts at its first move that extrudes or changes Z. The CI job slices a board like it, made by the job itself (30 × 50 × 1 mm, 20 sine grooves 1.5 mm apart and 0.5 mm deep; at that size 150 × 10 × 3 mm, steepest slope 32°, all in reach turned 45°): in Generic TPU 21 min 10 s + 8 min ironing + 8 min cooling, melt rate at most 3.2 mm³/s; in 95A HF 11 min 41 s + 8 min ironing + 8 min cooling, at most 12.0 mm³/s; every ironing line within 15° of the fall line. The other 13 cases' times are as before. The job takes the newest Bambu Studio release that has a Linux build (2.9.2.65 came without one; it ran 2.9.2.62). **Not yet printed** |
| faster analysis of big models (0.1.15) | **tested** (`tests/test_clearance.py`, `tests/test_passes.py`, the whole suite with PrusaSlicer standing in): the Dome takes under half a second to check at 100 % (3 s in 0.1.14), 2 s at 200 % (30 s) and about 18 s at 400 % (about 9 minutes); the Corrugated sample at 200 % 2 s (3 s). Every sample (Dome, wave, rim, ramp, slope_steps, Corrugated; 100, 200 and 400 %; Careful and Standard) gets the same analysis as before, bit for bit: smooth %, turn and the scores of every turn tried, layers, passes, the plan's head check and every array, except slope_steps' printable envelope, lower by at most 5e-15 mm on 117 cells because the envelope now runs until nothing moves (0.1.14 stopped at 1e-6 mm); its warped model for the slicer is byte-identical. Through Bambu Studio 2.9.2 (the **bambu-studio** CI job) all 15 cases pass the safety check, their times as in 0.1.14 (within the few seconds Bambu Studio varies from run to run). Nothing new to print: the files are the same as 0.1.14's |
| flat copy to compare (0.1.8) | **tested** with PrusaSlicer standing in (`tests/test_app.py::test_flat_copy_to_compare`): the ramp's flat copy is printed in flat layers to its full height, saved next to the smooth file, and marked out of date once a setting it was sliced with changes. The settings it hands Bambu Studio are the vendor profile plus the user's choices, none of the squashed slice's (`tests/test_integration.py`). The **bambu-studio** CI job slices flat copies through Bambu Studio and checks them. With Bambu Studio 2.9.2: the ramp in PLA, 72 flat layers to 14.4 mm in 13 min 2 s (the smooth ramp: 20 min 8 s), and slope_steps in Generic TPU with ironing, 62 layers in 37 min 16 s with gyroid infill and Bambu Studio's top ironing. Both carry the right filament and hold no model, so Bambu Studio opens them on Preview. **Not yet printed** |
| editable project 3MF + `post_process` hook inside Bambu Studio | written from Bambu Studio's source, **not yet run** (marked beta in the app) |
| native window (pywebview) and file dialogs on Windows/macOS | opened on Windows by a user with 0.1.0, which froze on the next launch; the fix in 0.1.1 is **not yet confirmed on Windows**. The single-instance handover is tested in the browser mode (`tests/test_app.py`) |
| an actual print | **printed** on a P1S: the ramp (PLA with Grip and with Smooth, TPU with Smooth), the wave (PLA, without ironing and with Smooth), the Dome (TPU 95A HF with Smooth, 0.1.9 to 0.1.11) and the Corrugated sample (0.1.12); see the rows above. Follow [07-validation-plan.md](07-validation-plan.md) for the rest |
