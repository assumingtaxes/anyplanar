#!/usr/bin/env python3
"""Write the parametric test parts to data/models/*.3mf (plain core-spec 3MF, like a CAD export)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from anyplanar import testmodels  # noqa: E402
from anyplanar.io.threemf import save_3mf  # noqa: E402

SIZES = {"dome": dict(n=64), "wave": dict(n=80), "rim": dict(n=120), "slope_steps": {}, "ramp": dict(angle_deg=14.0),
         "corrugated": {}}

out = ROOT / "data" / "models"
out.mkdir(parents=True, exist_ok=True)
for name, kw in SIZES.items():
    m = testmodels.ALL[name](**kw)
    p = out / f"{name}.3mf"
    save_3mf(p, m)
    print(f"{p.relative_to(ROOT)}  {len(m.faces)} triangles  {p.stat().st_size // 1024} KiB")
