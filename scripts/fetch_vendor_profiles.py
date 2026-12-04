#!/usr/bin/env python3
"""Download the Bambu Studio system profiles anyplanar needs, then flatten their inheritance.

Usage:
    python scripts/fetch_vendor_profiles.py            # fetch from BambuStudio master
    python scripts/fetch_vendor_profiles.py --ref v02.06.00.51

Writes:
    data/vendor/bambustudio/<upstream sub_path>          verbatim upstream JSON (AGPL-3.0, see README there)
    data/vendor/bambustudio/flattened/{machine,process,filament}.json
                                                         inheritance resolved + "include" templates merged;
                                                         this is the shape the slicer CLIs want for --load-settings

Only the standard library is used so the script runs anywhere.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "vendor" / "bambustudio"
BASE = "https://raw.githubusercontent.com/bambulab/BambuStudio/{ref}/resources/profiles/BBL/"

MACHINE = [
    "machine/fdm_machine_common.json",
    "machine/fdm_bbl_3dp_001_common.json",
    "machine/Bambu Lab P1S.json",
    "machine/Bambu Lab P1S 0.4 nozzle.json",
    "machine/Bambu Lab P1S 0.4 nozzle template machine_start_gcode.json",
    "machine/Bambu Lab P1S 0.4 nozzle template machine_end_gcode.json",
    "machine/Bambu Lab P1S 0.4 nozzle template layer_change_gcode.json",
    "machine/Bambu Lab P1S 0.4 nozzle template time_lapse_gcode.json",
    "machine/Bambu Lab P1S 0.4 nozzle template change_filament_gcode.json",
]
PROCESS = [
    "process/fdm_process_common.json",
    "process/fdm_process_single_common.json",
    "process/fdm_process_single_0.20.json",
    "process/0.20mm Standard @BBL X1C.json",
]
FILAMENT = [
    "filament/fdm_filament_common.json",
    "filament/fdm_filament_template_direct_dual.json",
    "filament/fdm_filament_pla.json",
    "filament/Bambu PLA Basic @base.json",
    "filament/Bambu PLA Basic @BBL P1S 0.4 nozzle.json",
    "filament/Generic PLA @base.json",
    "filament/Generic PLA.json",
]
LEAVES = {
    "machine": "Bambu Lab P1S 0.4 nozzle",
    "process": "0.20mm Standard @BBL X1C",
    "filament": "Bambu PLA Basic @BBL P1S 0.4 nozzle",
}


def fetch(ref: str, sub_path: str) -> dict:
    url = BASE.format(ref=ref) + urllib.parse.quote(sub_path)
    with urllib.request.urlopen(url, timeout=60) as r:
        data = r.read()
    dest = OUT / sub_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return json.loads(data)


def flatten(name: str, by_name: dict[str, dict]) -> dict:
    """Resolve 'inherits' chains and merge 'include' templates (later keys win)."""
    chain = []
    cur = by_name[name]
    while cur is not None:
        chain.append(cur)
        parent = cur.get("inherits")
        cur = by_name.get(parent) if parent else None
        if parent and cur is None:
            raise KeyError(f"profile {name!r}: parent {parent!r} not fetched")
    out: dict = {}
    for prof in reversed(chain):
        for inc in prof.get("include", []):
            out.update({k: v for k, v in by_name[inc].items() if k not in ("name", "type", "from", "instantiation")})
        out.update(prof)
    for k in ("inherits", "include", "instantiation"):
        out.pop(k, None)
    out["name"] = name
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default="master", help="BambuStudio git ref (branch/tag/commit)")
    args = ap.parse_args(argv)
    by_name: dict[str, dict] = {}
    for sub in MACHINE + PROCESS + FILAMENT:
        try:
            prof = fetch(args.ref, sub)
        except Exception as exc:  # noqa: BLE001 - report and keep going
            print(f"FAILED {sub}: {exc}", file=sys.stderr)
            continue
        by_name[prof.get("name", Path(sub).stem)] = prof
        print(f"ok  {sub}")
    flat_dir = OUT / "flattened"
    flat_dir.mkdir(parents=True, exist_ok=True)
    for kind, leaf in LEAVES.items():
        flat = flatten(leaf, by_name)
        (flat_dir / f"{kind}.json").write_text(json.dumps(flat, indent=2, ensure_ascii=False) + "\n")
        print(f"flattened {kind}: {leaf} ({len(flat)} keys)")
    (OUT / "SOURCE.txt").write_text(f"https://github.com/bambulab/BambuStudio  ref={args.ref}\n"
                                    "path: resources/profiles/BBL/\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
