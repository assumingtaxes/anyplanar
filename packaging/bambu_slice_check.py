"""Make samples smooth with a real Bambu Studio, exactly as the app's "Make it smooth" does:
analyse -> prepare -> Bambu Studio command-line slice -> finish -> safety check.

    python packaging/bambu_slice_check.py <bambu-studio executable> [model ...]

Run by the bambu-studio job in .github/workflows/build-app.yml against the latest Bambu Studio
release. Exits non-zero, printing Bambu Studio's log, if any model fails.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    exe, models = argv[0], argv[1:] or ["data/models/wave.3mf", "data/models/dome.3mf"]
    work = Path(os.environ.get("ANYPLANAR_CHECK_DIR") or tempfile.mkdtemp(prefix="anyplanar-bbs-"))
    os.environ["ANYPLANAR_HOME"] = str(work / "home")
    os.environ["ANYPLANAR_OUTPUT"] = str(work / "out")

    from anyplanar import engine
    from anyplanar.integrations import bambu_studio as bs

    app = bs.SlicerApp("bambu", [exe], exe)
    failed = 0
    for i, m in enumerate(models):
        plate = engine.PLATE_TYPES[i % len(engine.PLATE_TYPES)]
        print(f"\n=== {m} ({plate})", flush=True)
        job = engine.Job.create(Path(m))
        engine.analyze(job, engine.Options(plate_type=plate))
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
            continue
        res = job.meta["result"]
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
        print(f"finished -> {out.name}: safety check ok={res['check']['ok']}, "
              f"print time {res.get('print_time')}, {len(names)} files in the 3MF")
        if not res["check"]["ok"] or "Metadata/plate_1.gcode" not in names:
            failed += 1
            print("FAILED: the finished file is incomplete or didn't pass the safety check")
    print(f"\n{len(models) - failed} of {len(models)} models made smooth with Bambu Studio")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
