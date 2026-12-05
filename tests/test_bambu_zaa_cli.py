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
    assert abs(mv[-2].z1 - (1.0 + 0.004 * mv[-2].x1)) < 0.005  # follows the surface …
    assert mv[0].z0 == mv[-1].z1 == 1.0  # … from and back to the slicer's path at the run's ends
    assert all(abs(m.z1 - 1.0) <= 0.1 + 1e-9 for m in mv)
    assert sum(m.e for m in mv) > 1.0  # rising surface -> thicker bead -> more plastic


def test_zaa_keeps_the_path_joined_up():
    # The printer starts every move where the last one ended. Polishing leaves the slicer's path
    # and comes back to it (after a feed change, before a travel), two polished moves meet even
    # where a wall (only ever lowered) hands over to a top (raised too), and a deretraction on
    # the spot isn't lifted (the nozzle would bob up and back down where the line starts).
    g = Grid(0, 0, 0.1, 200, 20)
    X, _ = g.centers()
    surf = HeightField(g, 1.0 + 0.008 * X)
    src = ("; FEATURE: Top surface\nG1 X1 Y1 Z1.0 F600\nG1 E0.8 F2400\nG1 F600\nG1 X6 Y1 E0.5\n"
           "G1 X10 Y1 E0.4\n; FEATURE: Outer wall\nG1 X14 Y1 E0.4\n; FEATURE: Top surface\n"
           "G1 X19 Y1 E0.5\nG1 X19 Y1.5 F600\n")
    mv = list(G.moves(apply_zaa(G.parse(src), surf, layer_h=0.2, min_dz=0.0)))
    for a, b in zip(mv, mv[1:]):
        assert (a.x1, a.y1, a.z1) == (b.x0, b.y0, b.z0)
    deretract = [m for m in mv if m.e == 0.8]
    assert len(deretract) == 1 and deretract[0].z0 == deretract[0].z1 == 1.0
    printed = [m for m in mv if m.e > 0 and m.xy_length > 0]
    assert printed[0].z0 == printed[-1].z1 == 1.0
    assert max(m.z1 for m in printed if m.feature == "Top surface") > 1.07
    assert all(m.z0 == m.z1 == 1.0 for m in printed if m.feature == "Outer wall")  # never raised


def test_cli_inspect_and_plan(tmp_path, capsys):
    p = tmp_path / "wave.3mf"
    save_3mf(p, testmodels.wave(n=40))
    assert cli.main(["inspect", str(p), "--res", "0.5"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["top_relief_mm"] > 3.5 and 0 <= rep["conformal_fraction_of_top"] <= 1
    assert cli.main(["plan", str(p), "-o", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "warped.3mf").exists() and (tmp_path / "out" / "field.npz").exists()


def test_header_height_is_the_printed_height_not_the_end_lift():
    # Bambu's end G-code lowers the bed with "G1 Z{max_layer_z + 100}": that isn't the print's height
    # ... nor the start G-code's filament purge in the chute ("G1 E50" at Z10, without moving)
    g = ("; HEADER_BLOCK_START\n; max_z_height: 5.40\n; HEADER_BLOCK_END\nG1 X-38 Y100 Z10\nG1 E50 F200\n"
         "G1 X-30 Y100 E2\nG1 Z0.2\nG1 X5 Y5\nG1 X6 Y5 E.5\n"
         "G1 X6 Y6 Z6.97 E.02\nG1 X7 Y6 E.02\nG1 E-.8\nG1 Z7.4\nG1 Z106.96 F600\n")
    assert bambu.printed_height(g) == 6.97
    assert "; max_z_height: 6.97" in bambu.patch_header(g)


def test_bambu_viewer_counts_layers_by_tag():
    # Bambu Studio's viewer makes a layer of every Z change unless has_scarf_joint_seam is set in
    # the G-code's settings block (GCodeProcessor::apply_config): curved layers froze it
    block = "; CONFIG_BLOCK_START\n; layer_height = 0.2\n; has_scarf_joint_seam = 0\n; CONFIG_BLOCK_END\n"
    out = bambu.layers_by_tag("; HEADER_BLOCK_START\n; HEADER_BLOCK_END\n" + block + "G1 X1 Y1 Z0.2\n")
    assert "; has_scarf_joint_seam = 1\n" in out and "; has_scarf_joint_seam = 0" not in out
    added = bambu.layers_by_tag("; CONFIG_BLOCK_START\n; layer_height = 0.2\n; CONFIG_BLOCK_END\nG1 Z1\n")
    assert added == "; CONFIG_BLOCK_START\n; layer_height = 0.2\n; has_scarf_joint_seam = 1\n; CONFIG_BLOCK_END\nG1 Z1\n"
    assert bambu.layers_by_tag("G1 X1 Y1\n") == "G1 X1 Y1\n"  # no settings block (not Bambu Studio's)
