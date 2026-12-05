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
     part, so it gets edge polishing (Z anti-aliasing) instead;
   - **grey**: printed normally (walls and the underside).

   The panel says how much of the curved top will be smooth. It also notes whether the part was turned on
   the plate to give the head more room, and anything odd (for example a model that looks like it was
   exported in metres or inches).
2. **Make it smooth.** anyplanar squashes the curved top flat, has Bambu Studio slice it in the background
   with the stock *P1S 0.4 nozzle* and *Bambu PLA Basic* settings, bends the layers back into curves, polishes
   the orange areas, caps Z speed and flow, and runs a full collision check with the P1S print head. The
   result is saved as `<name>_smooth.gcode.3mf` in `Documents/anyplanar`.
3. **Open in Bambu Studio**: it opens on the **Preview** tab with the curved layers. Press **Print
   plate**. **Don't press Slice again:** that would replace the curved layers with normal flat ones.

The **Print paths** view shows the bent layers of the finished file; the slider steps through them.

anyplanar runs once at a time: opening it again while it's open brings the open window forward, and a
model opened with it (for example dropped on its icon) appears there.

### Settings in the panel

| setting | what it does |
|---|---|
| Room around the print head | *Careful* (default) keeps 1 mm of extra clearance around the sock, ducts and fan. *Standard* keeps 0.5 mm and reaches a little more. The nozzle cone itself is modelled exactly. |
| Turn for the best result | tries 12 rotations about Z and keeps the one where the head can follow the most. It keeps your orientation unless another is clearly better. |
| Polish steep edges | Z anti-aliasing on the areas curved layers can't reach. |
| Iron the top | off by default. Bambu Studio irons the squashed model's flat top (its own ironing: a slow pass at 10 % flow, lines 0.15 mm apart), and anyplanar bends that pass onto the curved top, so slopes like the ramp come out smoother still. On a slope the pass is lifted just enough that the edge of the nozzle's flat tip doesn't dig in. Adds print time; it helps most on gentle slopes. |
| Plate | the build plate type (for bed temperature). |
| More settings → Infill, Supports | passed to Bambu Studio. |

### Other ways to slice

- **Slice it myself:** anyplanar gives you the squashed model (`<name>_for_slicing.3mf`). Slice it in
  Bambu Studio with the P1S 0.4 nozzle and PLA Basic, without moving, turning or scaling it. Export the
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
| *Safety check failed, so no print file was made* | The finished file would have let the print head touch the part. Nothing was saved. Try *Careful* mode, or tilt the part in your CAD so the curved surface faces up more. |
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
  `POST /api/jobs/<id>/analyze|options|make|prepare|import|open|reveal`, `GET /api/jobs/<id>`,
  `/preview`, `/toolpaths`, `/download/warped|result`, `GET /api/tasks/<id>` (progress of long steps),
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
  like any flat top, and that pass is bent with its layer, so it runs along the curved top. It keeps
  Bambu Studio's flow instead of being scaled with the layer thickness. On a slope, the flat of the
  nozzle tip (0.3 mm radius) is tilted against the surface, so each ironing point is raised until no
  part of the flat presses more than 0.05 mm into what is already printed
  (`src/anyplanar/toolpath/ironing.py`, [05-algorithms.md](05-algorithms.md) step 4b). The safety
  check covers the ironing pass like every other bent move.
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
| *Iron the top* (curved ironing) | **tested** with PrusaSlicer standing in for Bambu Studio: ramp, dome and wave pass the safety check with ironing on, and on the ramp the ironing follows the whole slope with the slicer's flow (`tests/test_ironing.py`). The **bambu-studio** CI job also makes the ramp with ironing on through the real Bambu Studio and checks that the pass follows the slope: with Bambu Studio 2.9.2, 19,835 ironing moves run from Z 2.05 to 14.40 mm (the ramp's top is 14.41 mm), 13,851 of them lifted slightly on the slope, and the safety check passes. **Not yet printed** |
| editable project 3MF + `post_process` hook inside Bambu Studio | written from Bambu Studio's source, **not yet run** (marked beta in the app) |
| native window (pywebview) and file dialogs on Windows/macOS | opened on Windows by a user with 0.1.0, which froze on the next launch; the fix in 0.1.1 is **not yet confirmed on Windows**. The single-instance handover is tested in the browser mode (`tests/test_app.py`) |
| an actual print | **not yet**: follow [07-validation-plan.md](07-validation-plan.md) for the first prints |
