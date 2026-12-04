import hashlib
import json
import zipfile

import numpy as np

from anyplanar import cli, testmodels
from anyplanar.geometry.heightfield import Grid, HeightField
from anyplanar.io import bambu
from anyplanar.io import gcode as G
from anyplanar.io.threemf import save_3mf
from anyplanar.toolpath.zaa import apply_zaa

HEADER = "; HEADER_BLOCK_START\n; max_z_height: 1.00\n; HEADER_BLOCK_END\nG1 X1 Y1 Z0.2\nG1 X2 Y2 Z3.5 E1\n"


def test_repack_replaces_gcode_and_uppercase_md5(tmp_path):
    tpl = tmp_path / "tpl.gcode.3mf"
    with zipfile.ZipFile(tpl, "w") as zf:
        zf.writestr("Metadata/plate_1.gcode", "old")
        zf.writestr("Metadata/plate_1.gcode.md5", "X")
        zf.writestr("Metadata/slice_info.config", "<config/>")
    out = bambu.write_gcode_3mf(tpl, HEADER, tmp_path / "out.gcode.3mf")
    with zipfile.ZipFile(out) as zf:
        g = zf.read("Metadata/plate_1.gcode")
        assert b"; max_z_height: 3.50" in g
        assert zf.read("Metadata/plate_1.gcode.md5").decode() == hashlib.md5(g).hexdigest().upper()
        assert zf.read("Metadata/slice_info.config") == b"<config/>"
    assert bambu.list_plates(out) == [1]


def test_zaa_follows_surface_within_half_layer():
    g = Grid(0, 0, 0.1, 200, 20)
    X, _ = g.centers()
    surf = HeightField(g, 1.0 + 0.004 * X)  # 0.23 deg slope: 0..0.08 mm over 20 mm
    src = "; FEATURE: Top surface\nG1 X1 Y1 Z1.0 F600\nG1 X19 Y1 Z1.0 E1.0\n"
    lines = apply_zaa(G.parse(src), surf, layer_h=0.2, min_dz=0.0)
    mv = [m for m in G.moves(lines) if m.e > 0]
    assert len(mv) > 50
    z_end = mv[-1].z1
    assert abs(z_end - (1.0 + 0.004 * 19)) < 0.005  # follows the surface; border cells are left alone
    assert all(abs(m.z1 - 1.0) <= 0.1 + 1e-9 for m in mv)
    assert sum(m.e for m in mv) > 1.0  # rising surface -> thicker bead -> more plastic


def test_cli_inspect_and_plan(tmp_path, capsys):
    p = tmp_path / "wave.3mf"
    save_3mf(p, testmodels.wave(n=40))
    assert cli.main(["inspect", str(p), "--res", "0.5"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["top_relief_mm"] > 3.5 and 0 <= rep["conformal_fraction_of_top"] <= 1
    assert cli.main(["plan", str(p), "-o", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "warped.3mf").exists() and (tmp_path / "out" / "field.npz").exists()
