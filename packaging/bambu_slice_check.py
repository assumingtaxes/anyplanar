"""Make samples smooth with a real Bambu Studio, exactly as the app's "Make it smooth" does:
analyse -> prepare -> Bambu Studio command-line slice -> finish -> safety check.

    python packaging/bambu_slice_check.py <bambu-studio executable> [model[+iron] ...]

A model ending in "+iron" is made with "Iron the top" on.

Run by the bambu-studio job in .github/workflows/build-app.yml against the latest Bambu Studio
release. Exits non-zero, printing Bambu Studio's log, if any model fails.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path


def explain_contact(engine, job, sliced, at) -> None:
    """Print the finished G-code around the deepest head contact: which slicer commands it came from."""
    from anyplanar.io import bambu

    captured = {}
    real_check = engine.check_program

    def spy(lines, *a, **k):
        captured["lines"] = lines
        return real_check(lines, *a, **k)

    engine.check_program = spy
    try:
        engine.finish_text(job, bambu.read_plate_gcode(sliced, bambu.list_plates(sliced)[0]))
    except engine.EngineError:
        pass
    finally:
        engine.check_program = real_check
    lines = captured.get("lines") or []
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


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    exe, models = argv[0], argv[1:] or ["data/models/wave.3mf", "data/models/dome.3mf", "data/models/ramp.3mf+iron"]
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
        path, iron = m.removesuffix("+iron"), m.endswith("+iron")
        print(f"\n=== {path} ({plate}{', ironing on' if iron else ''})", flush=True)
        job = engine.Job.create(Path(path))
        engine.analyze(job, engine.Options(plate_type=plate, iron_top=iron))
        warped = engine.prepare(job)
        t0 = time.time()
        try:
            sliced = bs.slice_model(app, warped, job.dir, job.options)
        except bs.SliceError as e:
            failed += 1
            print(f"FAILED to slice: {e}")
            print("command:", (job.dir / "slice_command.txt").read_text())
            print("--- Bambu Studio log ---")
            print((job.dir / "slice_log.txt").read_text(errors="replace")[-6000:])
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
            continue
        res = job.meta["result"]
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            # Bambu Studio opens a 3MF on Preview, ready for "Print plate", only if it holds no
            # model (Plater::priv::load_files: model.objects.empty()); otherwise it re-slices.
            objects = sum(z.read(n).count(b"<object ") for n in names if n.endswith(".model"))
            gcode = z.read("Metadata/plate_1.gcode").decode("utf-8", "replace")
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
              f"print time {res.get('print_time')}, {len(names)} files in the 3MF")
        if iron:
            # Bambu Studio irons the squashed model's flat top; bent, it must follow the slope
            ironed = [ln.move for ln in G.parse(gcode) if ln.move is not None and ln.move.feature == "Ironing"
                      and ln.move.e > 0 and ln.move.xy_length > 0]
            z = [mv.z1 for mv in ironed] or [0.0]
            print(f"ironing: {len(ironed)} printing moves, Z {min(z):.2f} to {max(z):.2f} mm, "
                  f"{res.get('ironing_lifted_moves')} lifted on slopes")
            if len(ironed) < 100 or max(z) - min(z) < 0.5 * top or max(z) > top + 0.2:
                failed += 1
                print("FAILED: the ironing pass doesn't follow the curved top")
        if not res["check"]["ok"] or "Metadata/plate_1.gcode" not in names:
            failed += 1
            print("FAILED: the finished file is incomplete or didn't pass the safety check")
    print(f"\n{len(models) - failed} of {len(models)} models made smooth with Bambu Studio")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
