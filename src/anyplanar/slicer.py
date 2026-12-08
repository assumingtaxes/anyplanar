"""Headless OrcaSlicer / Bambu Studio CLI wrapper (the "slice" step of warp -> slice -> unwarp).

Not exercised in CI (no slicer binary in the container); flags follow the upstream CLI
definitions (OrcaSlicer/BambuStudio ``PrintConfig.cpp`` CLIActionsConfigDef) as summarised in
docs/02-bambu-p1s.md §F. Gotchas encoded here:

* ``--load-settings`` / ``--load-filaments`` need *flattened* JSON (no ``inherits``):
  ``scripts/fetch_vendor_profiles.py`` writes those to data/vendor/bambustudio/flattened/.
* ``--export-3mf`` takes a name relative to ``--outputdir`` (absolute paths get doubled).
* Use ``--key=value`` overrides for the warped-slice settings (arc fitting off, plain lifts...).
* Headless "Unable to compile fragment shader" messages are harmless (thumbnail rendering).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

CANDIDATES = ("orca-slicer", "OrcaSlicer", "orcaslicer", "bambu-studio", "BambuStudio")


def find_slicer(explicit: str | None = None) -> str | None:
    if explicit:
        return explicit
    for c in CANDIDATES:
        p = shutil.which(c)
        if p:
            return p
    return None


def slice_command(binary: str, model: str | Path, machine: str | Path, process: str | Path,
                  filament: str | Path, outdir: str | Path, export_name: str = "plate.gcode.3mf",
                  overrides: dict | None = None) -> list[str]:
    cmd = [
        binary,
        "--load-settings", f"{machine};{process}",
        "--load-filaments", str(filament),
        "--slice", "0",
        "--outputdir", str(outdir),
        "--export-3mf", export_name,
    ]
    for k, v in (overrides or {}).items():
        if k.startswith("_"):
            continue
        cmd.append(f"--{k}={v}")
    cmd.append(str(model))
    return cmd


def run(cmd: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False, encoding="utf-8", errors="replace")
