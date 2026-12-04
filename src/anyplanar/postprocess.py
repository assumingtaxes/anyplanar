"""Bambu Studio / OrcaSlicer post-processing hook.

Bambu Studio runs every line of the process setting "Post-processing Scripts" after slicing,
appending the path of the temporary G-code file, and expects the file to be changed in place.
A non-zero exit code makes Bambu Studio show our stderr message and stop (nothing is printed).

    <python> -m anyplanar.postprocess [--job <job folder>] <gcode>
    anyplanar.exe --postprocess [--job <job folder>] <gcode>          (packaged app)

Without --job the G-code is matched against recently prepared jobs by its footprint and height;
if nothing matches the file is left untouched, so the hook is harmless on normal prints.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from . import paths
from .engine import EngineError, Job, find_job_for_gcode, finish_text
from .io import gcode as G


def _tell(msg: str) -> None:
    """Write to stderr, which Bambu Studio shows to the user. A windowed (no console) app on
    Windows may start with sys.stderr = None even though Bambu Studio gave it a pipe."""
    if sys.stderr is not None:
        print(msg, file=sys.stderr, flush=True)
        return
    if sys.platform == "win32":
        try:
            import ctypes

            h = ctypes.windll.kernel32.GetStdHandle(-12)  # STD_ERROR_HANDLE
            data = (msg + "\n").encode("utf-8", "replace")
            ctypes.windll.kernel32.WriteFile(h, data, len(data), ctypes.byref(ctypes.c_ulong()), None)
        except Exception:  # noqa: BLE001 - nothing else we can do; the log has it
            pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="anyplanar-postprocess")
    ap.add_argument("--job", help="job folder made by the anyplanar app")
    ap.add_argument("gcode")
    a = ap.parse_args(argv)
    logging.basicConfig(filename=str(paths.app_home() / "postprocess.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    src = Path(a.gcode)
    try:
        text = src.read_text(encoding="utf-8", errors="replace")
        if a.job:
            job = Job(Path(a.job))
            if not job.meta:
                raise EngineError(f"The anyplanar job folder {a.job} is missing. Prepare the model again in anyplanar.")
        else:
            job = find_job_for_gcode(G.parse(text))
            if job is None:
                logging.info("no anyplanar job matches %s; left unchanged", src)
                return 0
        t0 = time.time()
        out, report = finish_text(job, text)
        tmp = src.with_name(src.name + ".anyplanar.tmp")
        tmp.write_text(out, encoding="utf-8")
        tmp.replace(src)
        job.meta["result"] = {**report, "output": "sliced in Bambu Studio", "time": time.time()}
        job.meta["status"] = "done"
        job.save()
        logging.info("smoothed %s for job %s in %.1f s", src, job.id, time.time() - t0)
        return 0
    except EngineError as e:
        logging.error("%s: %s", src, e)
        _tell(f"anyplanar: {e}")
        return 1
    except Exception as e:  # noqa: BLE001 - must never crash silently inside Bambu Studio
        logging.exception("post-processing failed")
        _tell(f"anyplanar: unexpected error, nothing was changed: {e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
