#!/usr/bin/env python3
"""Copy the P1S start/end/layer-change/timelapse G-code templates out of the flattened vendor
machine profile into data/gcode/*.gcode.tpl (run after fetch_vendor_profiles.py)."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYS = {
    "machine_start_gcode": "p1s_0.4_start.gcode.tpl",
    "machine_end_gcode": "p1s_0.4_end.gcode.tpl",
    "layer_change_gcode": "p1s_0.4_layer_change.gcode.tpl",
    "time_lapse_gcode": "p1s_0.4_time_lapse.gcode.tpl",
}

machine = json.loads((ROOT / "data/vendor/bambustudio/flattened/machine.json").read_text(encoding="utf-8"))
out = ROOT / "data" / "gcode"
out.mkdir(parents=True, exist_ok=True)
for key, fn in KEYS.items():
    txt = machine[key]
    hdr = (f"; anyplanar: verbatim copy of Bambu Studio profile key '{key}' for 'Bambu Lab P1S 0.4 nozzle'.\n"
           "; Source: github.com/bambulab/BambuStudio resources/profiles/BBL (AGPL-3.0). Regenerate with\n"
           ";   python scripts/fetch_vendor_profiles.py && python scripts/extract_gcode_templates.py\n"
           "; Placeholders ([x], {x}, {if}) are Bambu/Orca template syntax, filled by the slicer. anyplanar normally\n"
           "; keeps the already-filled copy from a sliced .gcode.3mf; this file is reference data.\n")
    (out / fn).write_text(hdr + txt + ("" if txt.endswith("\n") else "\n"), encoding="utf-8")
    print(fn, len(txt))
