"""Make samples smooth with a real Bambu Studio, exactly as the app's "Make it smooth" does:
analyse -> prepare -> Bambu Studio command-line slice -> finish -> safety check.

    python packaging/bambu_slice_check.py <bambu-studio executable> [model[+iron] ...]

"+grip" or "+smooth" after a model makes it with that ironing, "+align" with the top lines down
the slope (e.g. data/models/ramp.3mf+smooth+align), "+tpu", "+tpuhf" or "+tpu90" in Generic TPU,
Bambu TPU 95A HF or Bambu TPU 90A instead of PLA Basic (with that filament's starting values).
"+z133.3", "+x80" or "+xyz50" sizes the model as the app's Size does (% along those axes).
"+flat" makes the app's flat copy to compare instead: the same model sliced the normal way.
"+rot45" turns it 45 deg on the plate instead of letting the analysis choose. "gen:board"
instead of a file is a model made here (see generated_model).

Run by the bambu-studio job in .github/workflows/build-app.yml against the latest Bambu Studio
release. Exits non-zero, printing Bambu Studio's log, if any model fails.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path


def contact_details(lines, head, at, max_slope_deg: float, radius: float = 0.6, res: float = 0.25,
                    allowance: float = 0.2, near_mm: float = 0.5, tol: float = 0.05) -> None:
    """What the safety check finds near the deepest contact: for each failing point within ``radius``
    of it, the printed line its nozzle tip or cone meets, and the printed heights around it. The
    same rule as safety.check_program, kept apart here because it also tracks which line printed
    each cell's height."""
    from dataclasses import replace

    import numpy as np

    from anyplanar import safety as SF
    from anyplanar.toolpath.ironing import IRONING_FEATURES

    cone_c, _ = replace(head, margin=0.0, cone_margin=0.0).components_split(res)
    oy, ox, hh = SF._offset_table([c for c in cone_c if c[-1] >= near_mm])
    tip_tol = tol + 0.75 * res * np.tan(np.radians(min(max_slope_deg, 60.0)))
    order, ext, ext_i, mod, mod_i = [], {}, {}, {}, {}
    for i, ln in enumerate(lines):
        m = ln.move
        if m is None:
            continue
        if m.layer not in ext:
            order.append(m.layer)
            ext[m.layer], ext_i[m.layer], mod[m.layer], mod_i[m.layer] = [], [], [], []
        row = (m.x0, m.y0, m.z0, m.x1, m.y1, m.z1)
        if m.e > 0 and m.xy_length > 0 and m.feature not in IRONING_FEATURES:
            ext[m.layer].append(row)
            ext_i[m.layer].append(i)
        if ln.modified and not ln.arc and (m.xy_length > 0 or m.z0 != m.z1):
            mod[m.layer].append(row)
            mod_i[m.layer].append(i)
    pts = np.array([r for L in order for r in ext[L] + mod[L]], float)
    xs, ys = pts[:, [0, 3]].ravel(), pts[:, [1, 4]].ravel()
    x0, y0 = xs.min() - 2.0, ys.min() - 2.0  # the same grid as the check
    nx = int(np.ceil((xs.max() - xs.min() + 4.0) / res)) + 1
    ny = int(np.ceil((ys.max() - ys.min() + 4.0) / res)) + 1
    H, src = np.zeros((ny, nx)), np.full((ny, nx), -1)

    def cells(px, py):
        return (np.clip(np.floor((px - x0) / res).astype(int), 0, nx - 1),
                np.clip(np.floor((py - y0) / res).astype(int), 0, ny - 1))

    def describe(i):
        m = lines[i].move
        return (f"line {i} {m.feature} L{m.layer} {m.x0:.2f},{m.y0:.2f},{m.z0:.3f} -> "
                f"{m.x1:.2f},{m.y1:.2f},{m.z1:.3f}{'' if m.e > 0 else ' travel'}")

    shown = 0
    for L in order:
        tip = None
        if mod[L]:
            px, py, pz, own = SF._sample_segments(np.array(mod[L], float), res * 0.5)
            near = np.hypot(px - at[0], py - at[1]) < radius
            if near.any():
                px, py, pz, own = px[near], py[near], pz[near], own[near]
                ix, iy = cells(px, py)
                tip = (H[iy, ix] - pz, src[iy, ix].copy())
        if ext[L]:
            qx, qy, qz, qo = SF._sample_segments(np.array(ext[L], float), res * 0.5)
            jx, jy = cells(qx, qy)
            key = jy * nx + jx
            o = np.lexsort((qz, key))  # by cell, then height: the last of each cell is its highest
            last = np.r_[key[o][1:] != key[o][:-1], True]
            k, z, si = key[o][last], qz[o][last], np.array(ext_i[L])[qo][o][last]
            up = z > H.flat[k]
            H.flat[k[up]] = z[up]
            src.flat[k[up]] = si[up]
        if tip is None:
            continue
        iyy = np.clip(iy[:, None] + oy[None, :], 0, ny - 1)
        ixx = np.clip(ix[:, None] + ox[None, :], 0, nx - 1)
        over = H[iyy, ixx] - hh[None, :] - pz[:, None]
        kb = over.argmax(axis=1)
        deep = over[np.arange(kb.size), kb] - allowance
        for j in np.argsort(-np.maximum(deep, tip[0] - tip_tol + tol))[:3]:
            if deep[j] <= tol and tip[0][j] <= tip_tol:
                continue
            mover = describe(mod_i[L][own[j]])
            if tip[0][j] > tip_tol:
                print(f"TIP  L{L} at X{px[j]:.2f} Y{py[j]:.2f} Z{pz[j]:.3f}: {tip[0][j]:.3f} mm under material "
                      f"(allowed {tip_tol:.3f}) printed by {describe(tip[1][j]) if tip[1][j] >= 0 else '?'}; moving: {mover}")
            if deep[j] > tol:
                a, b = iyy[j, kb[j]], ixx[j, kb[j]]
                print(f"CONE L{L} at X{px[j]:.2f} Y{py[j]:.2f} Z{pz[j]:.3f}: the cone {hh[kb[j]]:.2f} mm above the tip, "
                      f"{ox[kb[j]] * res:+.2f},{oy[kb[j]] * res:+.2f} mm away, meets Z{H[a, b]:.3f} printed by "
                      f"{describe(src[a, b]) if src[a, b] >= 0 else '?'}: {deep[j]:.3f} mm past the allowance; moving: {mover}")
                if shown == 0:  # the printed heights around it, relative to the tip (rows: +Y up)
                    print("heights - tip Z, 0.25 mm cells, tip in the middle:")
                    for r in range(6, -7, -1):
                        print("  " + " ".join(f"{H[min(max(iy[j] + r, 0), ny - 1), min(max(ix[j] + c, 0), nx - 1)] - pz[j]:+.2f}"
                                              for c in range(-6, 7)))
                shown += 1


def generated_model(name: str, work: Path) -> Path:
    """A model made here rather than read from data/models. "board": a 30 x 50 x 1 mm board with
    20 sine grooves along X, 1.5 mm apart and 0.5 mm deep, a crest at each end. At X 500 % Y 20 %
    Z 300 % it is a 150 x 10 x 3 mm strip with flanks up to 32 deg: a board like it passed the
    safety check with the stand-in slicer but failed it with Bambu Studio's toolpaths (0.1.13)."""
    import numpy as np

    from anyplanar import testmodels
    from anyplanar.io.threemf import save_3mf

    if name != "board":
        raise SystemExit(f"no generated model called {name!r}")
    length, width = 30.0, 50.0
    mesh = testmodels.heightfield_solid(lambda u, v: (u * length, (v - 0.5) * width),
                                        lambda x, y: 0.75 + 0.25 * np.cos(2 * math.pi * x / 1.5),
                                        480, 8, name)
    out = work / "models" / f"{name}.3mf"
    out.parent.mkdir(parents=True, exist_ok=True)
    save_3mf(out, mesh)
    return out


def explain_contact(engine, job, sliced, at) -> None:
    """Print the finished G-code around the deepest head contact: which slicer commands it came from."""
    from anyplanar.io import bambu

    captured = {}
    real_check = engine.check_program

    def spy(lines, *a, **k):
        captured["lines"], captured["head"], captured["kw"] = lines, a[0], k
        return real_check(lines, *a, **k)

    engine.check_program = spy
    try:
        engine.finish_text(job, bambu.read_plate_gcode(sliced, bambu.list_plates(sliced)[0]))
    except engine.EngineError:
        pass
    finally:
        engine.check_program = real_check
    lines = captured.get("lines") or []
    if lines:
        contact_details(lines, captured["head"], at, captured["kw"].get("max_slope_deg", 35.0))
    x, y, z = at

    def dist(m):
        return min(abs(m.x0 - x) + abs(m.y0 - y) + abs(m.z0 - z), abs(m.x1 - x) + abs(m.y1 - y) + abs(m.z1 - z))

    near = sorted((dist(ln.move), i) for i, ln in enumerate(lines) if ln.move is not None and ln.modified
                  and not ln.arc)[:3]
    # one row per source line: its pieces (raw "") are folded into it
    starts = [j for j, ln in enumerate(lines) if ln.raw or ln.move is None]
    shown = set()
    for d, i in near:
        k = max(n for n, j in enumerate(starts) if j <= i)
        if any(abs(k - q) < 12 for q in shown):
            continue
        shown.add(k)
        print(f"--- around the contact (finished program line {i}, {d:.2f} mm from it) ---")
        for n in range(max(0, k - 16), min(len(starts), k + 6)):
            a, b = starts[n], (starts[n + 1] if n + 1 < len(starts) else len(lines))
            ln = lines[a]
            ms = [x.move for x in lines[a:b] if x.move is not None]
            tag = ">>" if n == k else "  "
            if ms and any(x.modified and not x.arc for x in lines[a:b]):
                m0, m1 = ms[0], ms[-1]
                print(f"{tag} {ln.raw[:60]:<60} [bent {m0.x0:.2f},{m0.y0:.2f},{m0.z0:.3f} -> "
                      f"{m1.x1:.2f},{m1.y1:.2f},{m1.z1:.3f} e={sum(x.e for x in ms):.4f} {m0.feature} L{m0.layer}]")
            else:
                print(f"{tag} {ln.raw[:110]}")

def viewer_layers(gcode: str) -> int:
    """Layers Bambu Studio's viewer makes when it splits at every Z change of an extrusion (> 1e-4 mm)."""
    n, last, z = 0, None, 0.0
    for ln in gcode.splitlines():
        c = ln.split(";", 1)[0].split()
        if not c or c[0] not in ("G0", "G1", "G2", "G3"):
            continue
        w = {t[0]: t[1:] for t in c[1:]}
        if "Z" in w:
            z = float(w["Z"])
        if "E" in w and float(w["E"] or 0) > 0 and ("X" in w or "Y" in w) and (last is None or abs(z - last) > 1e-4):
            n, last = n + 1, z
    return n


FILAMENT_FLAGS = {"tpu": "generic_tpu", "tpuhf": "bambu_tpu_95a_hf", "tpu90": "bambu_tpu_90a"}


def melt_rate(moves, fil: dict) -> tuple[float, float]:
    """Highest and 99th-percentile plastic flow (mm3/s) of the printing moves after the first
    layer. F is the speed along the whole move, Z included, so the flow is per 3D mm."""
    import numpy as np

    area = math.pi * (0.5 * fil["diameter_mm"]) ** 2
    r = np.array([mv.e * area / mv.length * mv.f / 60.0 for mv in moves
                  if mv.e > 0 and mv.xy_length > 0.05 and mv.layer >= 1 and mv.f > 0])
    return (float(r.max()), float(np.percentile(r, 99))) if r.size else (0.0, 0.0)


def fall_line_alignment(field, moves) -> str:
    """Length-weighted share of ironing within 15 deg of the fall line (straight up/down the slope),
    where the top slopes more than 5 deg. ``field``: the one the ironing followed, shifted to
    where the slicer put the part."""
    import numpy as np

    f = field
    m = [mv for mv in moves if mv.xy_length > 0.05]
    if not m:
        return "no lines"
    x = np.array([0.5 * (mv.x0 + mv.x1) for mv in m])
    y = np.array([0.5 * (mv.y0 + mv.y1) for mv in m])
    h = 0.25
    gx = (f.top_at(x + h, y) - f.top_at(x - h, y)) / (2 * h)
    gy = (f.top_at(x, y + h) - f.top_at(x, y - h)) / (2 * h)
    sloped = np.hypot(gx, gy) > np.tan(np.radians(5))
    if not sloped.any():
        return "the top is flat"
    d = np.array([[mv.x1 - mv.x0, mv.y1 - mv.y0] for mv in m])
    cos = np.abs(d[:, 0] * gx + d[:, 1] * gy) / (np.hypot(d[:, 0], d[:, 1]) * np.hypot(gx, gy) + 1e-12)
    w = np.array([mv.xy_length for mv in m])
    share = float((w * (cos > np.cos(np.radians(15))))[sloped].sum() / w[sloped].sum())
    return f"{100 * share:.0f}% within 15 deg"


def top_line_travel(job, gcode: str) -> str:
    """Which way the topmost layer's top-surface lines are printed: up or down the slope."""
    from anyplanar.integrations.bambu_studio import TOP_FEATURES
    from anyplanar.io import gcode as G

    moves = [ln.move for ln in G.parse(gcode) if ln.move is not None]
    top = [mv for mv in moves if mv.feature in TOP_FEATURES and mv.e > 0 and mv.xy_length > 0]
    if not top:
        return "none found"
    layer = max(mv.layer for mv in top)
    top = [mv for mv in top if mv.layer == layer]
    up = sum(mv.xy_length for mv in top if mv.z1 > mv.z0 + 1e-4)
    down = sum(mv.xy_length for mv in top if mv.z1 < mv.z0 - 1e-4)
    total = sum(mv.xy_length for mv in top)
    return f"{100 * up / total:.0f}% printed uphill, {100 * down / total:.0f}% downhill, {total:.0f} mm in all"


def check_flat(app, job, fil: dict, work: Path) -> int:
    """The flat copy to compare, as the app's button makes it: Bambu Studio's own slice of the
    unsquashed model in flat layers, with the user's choices. Returns the number of failures."""
    from anyplanar import engine
    from anyplanar.integrations import bambu_studio as bs
    from anyplanar.io import gcode as G

    model, prepared = engine.flat_model(job)
    t0 = time.time()
    try:
        sliced = bs.slice_model(app, model, job.dir / "flat", job.options, prepared=prepared, flat=True)
    except bs.SliceError as e:
        print(f"FAILED to slice the flat copy: {e}")
        print("command:", (job.dir / "flat" / "slice_command.txt").read_text(encoding="utf-8"))
        print("--- Bambu Studio log ---")
        print((job.dir / "flat" / "slice_log.txt").read_text(encoding="utf-8", errors="replace")[-6000:])
        return 1
    out = engine.finish_flat(job, sliced, work / "out")
    objects, gcode, ps = 0, "", {}
    if not zipfile.is_zipfile(out):  # a plain .gcode (a slicer standing in for Bambu Studio)
        gcode = out.read_text(encoding="utf-8", errors="replace")
    else:
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            objects = sum(z.read(n).count(b"<object ") for n in names if n.endswith(".model"))
            if "Metadata/plate_1.gcode" in names:
                gcode = z.read("Metadata/plate_1.gcode").decode("utf-8", "replace")
            if "Metadata/project_settings.config" in names:
                ps = json.loads(z.read("Metadata/project_settings.config"))
    printing = [ln.move for ln in G.parse(gcode) if ln.move is not None and ln.move.e > 0 and ln.move.xy_length > 0]
    zs = sorted({round(mv.z1, 3) for mv in printing}) or [0.0]
    length = sum(mv.xy_length for mv in printing) or 1.0
    sloped = sum(mv.xy_length for mv in printing if abs(mv.z1 - mv.z0) > 1e-4) / length
    jump = max((abs(mv.z1 - mv.z0) for mv in printing), default=0.0)
    top = float(job.placed_mesh().bounds[1, 2])
    got = (ps.get("filament_settings_id") or [None])[0]
    ftype = (ps.get("filament_type") or [None])[0]
    print(f"flat copy sliced in {time.time() - t0:.0f} s -> {out.name}: print time {job.meta['flat']['print_time']}, "
          f"{len(zs)} layers up to {zs[-1]:.2f} mm (the part is {top:.2f} mm tall)")
    print(f"flat copy: {100 * sloped:.1f}% of the printing moves change Z (largest {jump:.2f} mm), "
          f"model objects in the 3MF: {objects}, filament {got} ({ftype}), "
          f"ironing {ps.get('ironing_type')}, top shell layers {ps.get('top_shell_layers')}, "
          f"infill {ps.get('sparse_infill_density')} {ps.get('sparse_infill_pattern')}, "
          f"arc fitting {ps.get('enable_arc_fitting')}")
    fails = 0
    if not printing or abs(zs[-1] - top) > 0.3:
        fails += 1
        print(f"FAILED: the flat copy should be printed to the part's full height, {top:.2f} mm")
    if jump > 0.25 or sloped > 0.05:  # a scarf seam ramps up to a layer; a bent move would climb more
        fails += 1
        print("FAILED: the flat copy should be printed in flat layers")
    if objects:
        fails += 1
        print("FAILED: the flat copy still holds the model, so Bambu Studio would open it unsliced")
    if ftype != fil["kind"] or got != fil["vendor_profile"]:
        fails += 1
        print(f"FAILED: the flat copy should carry {fil['vendor_profile']} ({fil['kind']})")
    want_iron = "top" if job.options.ironing != "off" else "no ironing"
    if ps and ps.get("ironing_type") != want_iron:
        fails += 1
        print(f"FAILED: the flat copy's ironing should be {want_iron}")
    return fails


def pass_order(job, moves) -> tuple[int, int, bool]:
    """With more than one set of curved layers, the middle's own (above the first set's top in
    slicer space) must come after everything else: only then is the rest finished when the head
    gets there. Returns (printing moves of the first set, of the later sets, all later ones after)."""
    z1 = job.field().z_top_slicer + 1e-6
    printed = [(k, mv) for k, mv in enumerate(moves) if mv.e > 0 and mv.xy_length > 0 and mv.layer >= 1
               and mv.feature != "Ironing"]
    first = [k for k, mv in printed if mv.layer_z <= z1]
    later = [k for k, mv in printed if mv.layer_z > z1]
    return len(first), len(later), bool(first and later and min(later) > max(first))


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    exe, models = argv[0], argv[1:] or [
        "data/models/wave.3mf+smooth", "data/models/dome.3mf+smooth", "data/models/ramp.3mf+grip",
        "data/models/ramp.3mf+smooth+align", "data/models/rim.3mf+smooth", "data/models/slope_steps.3mf+grip",
        "data/models/ramp.3mf+smooth+tpu", "data/models/dome.3mf+smooth+tpuhf", "data/models/wave.3mf+smooth+tpu90",
        "data/models/ramp.3mf+flat", "data/models/slope_steps.3mf+flat+smooth+tpu",
        "data/models/corrugated.3mf+smooth+tpuhf", "data/models/corrugated.3mf+smooth+tpuhf+z133.3",
        "gen:board+smooth+tpu+x500+y20+z300+rot45", "gen:board+smooth+tpuhf+x500+y20+z300+rot45"]
    work = Path(os.environ.get("ANYPLANAR_CHECK_DIR") or tempfile.mkdtemp(prefix="anyplanar-bbs-"))
    os.environ["ANYPLANAR_HOME"] = str(work / "home")
    os.environ["ANYPLANAR_OUTPUT"] = str(work / "out")

    from anyplanar import engine
    from anyplanar.integrations import bambu_studio as bs
    from anyplanar.io import gcode as G

    app = bs.SlicerApp("bambu", [exe], exe)
    failed = 0
    for i, m in enumerate(models):
        plate = engine.PLATE_TYPES[i % len(engine.PLATE_TYPES)]
        path, *flags = m.split("+")
        iron = next((f for f in flags if f in ("grip", "smooth")), "off")
        align = "align" in flags
        fid = next((FILAMENT_FLAGS[f] for f in flags if f in FILAMENT_FLAGS), "bambu_pla_basic")
        fil = engine.filament(fid)
        flat = "flat" in flags
        size = {}
        for f in flags:
            sm = re.fullmatch(r"([xyz]{1,3})(\d+(?:\.\d+)?)", f)
            if sm:
                size.update({f"scale_{a}_percent": float(sm.group(2)) for a in sm.group(1)})
        print(f"\n=== {path} ({plate}, {fil['label']}, ironing {iron}"
              f"{', top lines down the slope' if align else ''}{', FLAT COPY to compare' if flat else ''}"
              f"{', size ' + ' '.join(f'{k[6]}{v:g}%' for k, v in size.items()) if size else ''})", flush=True)
        job = engine.Job.create(generated_model(path[4:], work) if path.startswith("gen:") else Path(path))
        opts = engine.filament_option_defaults(fid)
        opts.update(plate_type=plate, ironing=iron, align_top_lines=align, filament=fid, **size)
        rot = next((float(f[3:]) for f in flags if re.fullmatch(r"rot\d+(?:\.\d+)?", f)), None)
        if rot is not None:
            opts.update(rotation_deg=rot)
        engine.analyze(job, engine.Options.from_dict(opts))
        if size:
            print(f"size: {job.meta['analysis']['model_size_mm']} mm (the file: {job.meta['size_mm']} mm), "
                  f"steepest slope {job.meta['analysis']['max_slope_deg']:g} deg, "
                  f"top relief {job.meta['analysis']['top_relief_mm']} mm")
        print(f"reach: {job.meta['analysis']['smooth_percent']}% of the curved top smooth "
              f"({job.meta['analysis']['verdict']}), turned {job.meta['analysis']['rotation_deg']:.0f} deg, "
              f"{job.meta['analysis'].get('curved_passes', 1)} set(s) of curved layers, safety {job.options.safety}")
        if flat:
            failed += check_flat(app, job, fil, work)
            continue
        warped = engine.prepare(job)
        t0 = time.time()
        try:
            sliced = bs.slice_model(app, warped, job.dir, job.options, prepared=job.meta["prepared"])
        except bs.SliceError as e:
            failed += 1
            print(f"FAILED to slice: {e}")
            print("command:", (job.dir / "slice_command.txt").read_text(encoding="utf-8"))
            print("--- Bambu Studio log ---")
            print((job.dir / "slice_log.txt").read_text(encoding="utf-8", errors="replace")[-6000:])
            continue
        print(f"sliced in {time.time() - t0:.0f} s -> {sliced.name}")
        try:
            out = engine.finish(job, sliced, work / "out")
        except engine.EngineError as e:
            failed += 1
            print(f"FAILED to finish: {e}")
            m = re.search(r"nozzle at X(-?[\d.]+) Y(-?[\d.]+) Z(-?[\d.]+)", str(e))
            if m:
                explain_contact(engine, job, sliced, tuple(float(v) for v in m.groups()))
            # the whole job (field, Bambu Studio's sliced file ...) for the artifact, to replay
            shutil.copytree(job.dir, work / "failed" / job.dir.name, dirs_exist_ok=True)
            continue
        res = job.meta["result"]
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            # Bambu Studio opens a 3MF on Preview, ready for "Print plate", only if it holds no
            # model (Plater::priv::load_files: model.objects.empty()); otherwise it re-slices.
            objects = sum(z.read(n).count(b"<object ") for n in names if n.endswith(".model"))
            gcode = z.read("Metadata/plate_1.gcode").decode("utf-8", "replace")
            ps = json.loads(z.read("Metadata/project_settings.config")) if "Metadata/project_settings.config" in names else {}
            info = z.read("Metadata/slice_info.config").decode("utf-8", "replace") if "Metadata/slice_info.config" in names else ""
            height = re.search(r"; max_z_height: ([\d.]+)", gcode[:4000])
            block = gcode.partition("; CONFIG_BLOCK_END")[0].partition("; CONFIG_BLOCK_START")[2]
            by_tag = "; has_scarf_joint_seam = 1" in block
            tags = gcode.count("; CHANGE_LAYER")
            if i == 0:
                print("files:", ", ".join(f"{n} ({z.getinfo(n).file_size})" for n in names))
                for n in names:
                    if n.endswith(".model") or n == "Metadata/model_settings.config":
                        print(f"--- {n} ---\n{z.read(n)[:1500].decode('utf-8', 'replace')}")
        print(f"model objects in the 3MF: {objects}; header max_z_height: {height and height.group(1)}")
        # Bambu Studio's viewer makes a layer of every Z change unless told to use the layer tags
        print(f"Bambu Studio viewer: layers by tag {by_tag} ({tags} layer tags), "
              f"{viewer_layers(gcode)} layers if it split at every Z change")
        if not by_tag or tags < 2:
            failed += 1
            print("FAILED: Bambu Studio's viewer would make a layer of every curved move and stop responding")
        if objects:
            failed += 1
            print("FAILED: the finished file still holds the model, so Bambu Studio would re-slice it")
        top = job.meta["prepared"]["real_top_z"]
        if not height or abs(float(height.group(1)) - top) > 0.6:
            failed += 1
            print(f"FAILED: the header's max_z_height should be the part's height, {top:.2f} mm")
        print(f"finished -> {out.name}: safety check ok={res['check']['ok']}, "
              f"print time {res.get('print_time')}, {len(names)} files in the 3MF, part offset {res.get('offset_mm')} mm")
        # the printer and Bambu Studio's "Print plate" read the filament from these
        got = (ps.get("filament_settings_id") or [None])[0]
        ftype = (ps.get("filament_type") or [None])[0]
        # its own type="…", not another attribute ending in "type" (Bambu Studio 2.9 adds one:
        # the first run of this check read "Standard" from it)
        tag = re.search(r"<filament\b[^>]*>", info)
        slot = re.search(r'\stype="([^"]+)"', tag.group(0)) if tag else None
        print(f"slice info: {tag and tag.group(0)}")
        print(f"filament: {got} ({ftype}), slice info {slot and slot.group(1)}, "
              f"max volumetric speed {(ps.get('filament_max_volumetric_speed') or [None])[0]}, "
              f"nozzle {(ps.get('nozzle_temperature') or [None])[0]} C")
        if ftype != fil["kind"] or (slot and slot.group(1) != fil["kind"]) or got != fil["vendor_profile"]:
            failed += 1
            print(f"FAILED: the print file should carry {fil['vendor_profile']} ({fil['kind']})")
        moves = [ln.move for ln in G.parse(gcode) if ln.move is not None]
        top_rate, p99 = melt_rate(moves, fil)
        cap = fil["max_volumetric_speed_mm3_s"]
        print(f"melt rate: up to {top_rate:.2f} mm3/s (99% of moves under {p99:.2f}); {fil['label']} melts {cap} mm3/s")
        if top_rate > 1.1 * cap:  # Bambu Studio caps before its flow ratio; rounding of E
            failed += 1
            print("FAILED: some moves push plastic faster than the filament can melt")
        passes = job.meta["analysis"].get("curved_passes", 1)
        if passes > 1:
            n_first, n_later, last = pass_order(job, moves)
            print(f"curved passes: {passes}; {n_later} printing moves in the later passes, "
                  f"{'all after' if last else 'NOT all after'} the {n_first} of the first")
            if not last:
                failed += 1
                print("FAILED: the middle's own curved layers should be printed after everything else")
        prep = job.meta["prepared"]
        top_log = job.dir / "top_lines.txt"
        print(f"top shell layers: {prep.get('top_shell_layers')}; fall line {prep.get('fall_line')}; "
              f"fill direction {prep.get('infill_direction')}; "
              f"{top_log.read_text(encoding='utf-8').strip() if top_log.exists() else 'top lines not turned'}; "
              f"finished top lines vs fall line: {res.get('top_lines_vs_fall_line_deg')} deg")
        if align:
            print(f"top lines: {top_line_travel(job, gcode)}")
        off = res.get("top_lines_vs_fall_line_deg")
        if prep.get("top_line_deg") is not None and (off is None or off > 10):
            failed += 1
            print("FAILED: the top lines don't run down the slope")
        if iron != "off":
            # Bambu Studio irons the squashed model's flat top; bent, it must follow the slope
            ironed = [ln.move for ln in G.parse(gcode) if ln.move is not None and ln.move.feature == "Ironing"
                      and ln.move.e > 0 and ln.move.xy_length > 0]
            z = [mv.z1 for mv in ironed] or [0.0]
            print(f"ironing ({iron}): {len(ironed)} printing moves, Z {min(z):.2f} to {max(z):.2f} mm, "
                  f"{res.get('ironing_lifted_moves')} lifted on slopes; {res.get('smooth_ironing')}")
            field = engine.shift_field(job.field(), *(res.get("offset_mm") or (0.0, 0.0)))
            print(f"line directions vs the fall line: {fall_line_alignment(field, ironed)}")
            low = 0.5 * top if "ramp" in path else 0.5
            if len(ironed) < 100 or max(z) - min(z) < low or max(z) > top + 0.2:
                failed += 1
                print("FAILED: the ironing pass doesn't follow the curved top")
        if not res["check"]["ok"] or "Metadata/plate_1.gcode" not in names:
            failed += 1
            print("FAILED: the finished file is incomplete or didn't pass the safety check")
    print(f"\n{len(models)} models made with Bambu Studio, {failed} failures")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
