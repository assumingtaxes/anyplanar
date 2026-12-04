# ADR 0003 — Licence

- Status: **proposed — needs the owner's decision**
- Date: 2026-12-04

## Context
- `data/vendor/bambustudio/` and `data/gcode/*.tpl` are copied from Bambu Studio (AGPL-3.0).
- Likely upstream partners: OrcaSlicer (AGPL-3.0), PancakeSlicer, fich-l's Orca fork (AGPL-3.0),
  FullControl (GPL-3.0).
- No licence file is in the repository yet, so by default nobody else may use the code.

## Options
1. **AGPL-3.0** for everything — matches the vendored profiles/templates and the slicers we'd contribute to.
2. MIT/Apache for `src/`, AGPL notice for `data/vendor/` and `data/gcode/` — more permissive for the code, but
   the repository then mixes licences and any code derived from Orca/Bambu sources must stay AGPL.
3. Keep private / unlicensed for now.

## Recommendation
Option 1 (AGPL-3.0), unless you want others to embed anyplanar in closed tools — then option 2, and keep the
vendored files clearly separated. Until decided, `pyproject.toml` declares no licence.
