"""Bambu ``.gcode.3mf`` packaging.

Strategy (docs/02-bambu-p1s.md §E): never build a Bambu package from scratch. Slice a real
P1S job (OrcaSlicer / Bambu Studio CLI or GUI "Export plate sliced file"), then swap in our
post-processed ``Metadata/plate_N.gcode`` and its **uppercase** MD5, keeping every other member
(slice_info.config, project_settings.config, thumbnails, plate_N.json) byte-identical. That
is the format the printer and Bambu Studio already accept.

What goes stale (harmless for printing, noted for the UI): the time/filament prediction in
slice_info.config and the header block; we patch ``; max_z_height`` because the end G-code
template and some firmware paths read it.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from pathlib import Path

GCODE_RE = re.compile(r"^Metadata/plate_(\d+)\.gcode$")


def list_plates(path: str | Path) -> list[int]:
    with zipfile.ZipFile(path) as zf:
        return sorted(int(m.group(1)) for n in zf.namelist() if (m := GCODE_RE.match(n)))


def read_plate_gcode(path: str | Path, plate: int = 1) -> str:
    with zipfile.ZipFile(path) as zf:
        return zf.read(f"Metadata/plate_{plate}.gcode").decode("utf-8", errors="replace")


def md5_upper(data: bytes) -> str:
    return hashlib.md5(data).hexdigest().upper()


_MOVE_RE = re.compile(r"^G[0-3]\b([^;\n]*)", re.MULTILINE)
_WORD_RE = re.compile(r"([XYZE])(-?\d*\.?\d+)")


def printed_height(gcode: str) -> float:
    """Highest Z at which a line of plastic is laid on the plate: the height of the print, as the
    header's max_z_height means it. Not the end G-code's lift (Bambu's "G1 Z{max_layer_z + 100}")
    and not the start G-code's purges in the chute (E50 at Z10, without moving)."""
    x = y = z = top = 0.0
    for m in _MOVE_RE.finditer(gcode):
        w = {k: float(v) for k, v in _WORD_RE.findall(m.group(1))}
        nx, ny, z = w.get("X", x), w.get("Y", y), w.get("Z", z)
        if w.get("E", 0.0) > 0 and (nx, ny) != (x, y) and min(x, y, nx, ny) >= 0:
            top = max(top, z)
        x, y = nx, ny
    return top


def layers_by_tag(gcode: str) -> str:
    """Make Bambu Studio's G-code viewer find layers by the slicer's "; CHANGE_LAYER" tags.

    Its viewer otherwise starts a new layer whenever an extrusion's Z differs from the last one,
    which in curved layers is nearly every move: about 150,000 "layers" for the wave sample, and
    Bambu Studio stopped responding while loading them. With ``has_scarf_joint_seam`` set in the
    G-code's own settings block (also set by Bambu Studio for its sloped scarf seams), its
    GCodeProcessor counts layers by tag instead. Only Bambu Studio's viewer reads it; the printer
    ignores comments."""
    head, sep, rest = gcode.partition("; CONFIG_BLOCK_END")
    if not sep or "; CONFIG_BLOCK_START" not in head:
        return gcode
    head, n = re.subn(r"^; has_scarf_joint_seam = .*$", "; has_scarf_joint_seam = 1", head, flags=re.MULTILINE)
    if not n:
        head = head + ("" if head.endswith("\n") else "\n") + "; has_scarf_joint_seam = 1\n"
    return head + sep + rest


def patch_header(gcode: str) -> str:
    """Update what describes the toolpaths: the header's ``max_z_height`` and, in the settings
    block, how Bambu Studio's viewer should find the layers (:func:`layers_by_tag`)."""
    max_z = printed_height(gcode)
    gcode = layers_by_tag(gcode)
    head, sep, rest = gcode.partition("; HEADER_BLOCK_END")
    if not sep:
        return gcode
    head = re.sub(r"(; max_z_height: )([\d.]+)", lambda m: f"{m.group(1)}{max_z:.2f}", head)
    return head + sep + rest


def write_gcode_3mf(template: str | Path, gcode: str, out: str | Path, plate: int = 1,
                    patch: bool = True) -> Path:
    """Copy ``template`` to ``out`` replacing plate ``plate``'s G-code and MD5."""
    if patch:
        gcode = patch_header(gcode)
    data = gcode.encode("utf-8")
    gname, mname = f"Metadata/plate_{plate}.gcode", f"Metadata/plate_{plate}.gcode.md5"
    out = Path(out)
    with zipfile.ZipFile(template) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        names = zin.namelist()
        if gname not in names:
            raise KeyError(f"{template} has no {gname}")
        for info in zin.infolist():
            if info.filename == gname:
                zout.writestr(info, data)
            elif info.filename == mname:
                zout.writestr(info, md5_upper(data))
            else:
                zout.writestr(info, zin.read(info.filename))
        if mname not in names:
            zout.writestr(mname, md5_upper(data))
    return out
