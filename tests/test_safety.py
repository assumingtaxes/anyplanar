"""The final safety check must catch a nozzle or head that would hit printed material, and the
batched unwarp must give the same moves as the per-move reference."""

from dataclasses import replace

import numpy as np

from anyplanar import engine, testmodels
from anyplanar.geometry.clearance import printable_envelope
from anyplanar.geometry.heightfield import HeightField, rasterize_upper_envelope
from anyplanar.io import gcode as G
from anyplanar.layers.field import build_column_ramp
from anyplanar.safety import check_program
from anyplanar.toolpath.toy_slicer import raster_gcode
from anyplanar.toolpath.warp import unwarp_gcode, unwarp_moves


def _wall(top: float, layer_h: float = 0.2) -> list[G.Line]:
    """A planar wall 10 mm long at x = 100, printed up to ``top``."""
    lines, layer = [], 0
    z = layer_h
    while z <= top + 1e-9:
        lines.append(G.Line("", G.Move(100, 100, z, 100, 110, z, e=0.5, layer=layer)))
        layer += 1
        z += layer_h
    return lines


def _bent(x: float, z: float, layer: int) -> G.Line:
    return G.Line("", G.Move(x, 95, z, x, 115, z, e=0.5, layer=layer), modified=True)


def test_check_passes_clear_moves_and_catches_cone_hits():
    head = engine.head_model("careful")
    wall = _wall(6.0)
    n = len(wall)
    far = check_program(wall + [_bent(140.0, 2.0, n)], head, expected_max_z=6.0)
    assert far.ok and far.collision_points == 0 and far.checked_points > 0
    # 2 mm beside a 6 mm wall at z = 2: the nozzle cone (about 2.1 mm high there) hits the wall
    near = check_program(wall + [_bent(102.0, 2.0, n)], head, expected_max_z=6.0)
    assert not near.ok and near.collision_points > 0 and near.worst_collision_mm > 1.0


def test_check_catches_tip_below_earlier_layers():
    head = engine.head_model("careful")
    wall = _wall(3.0)
    r = check_program(wall + [_bent(100.0, 2.0, len(wall))], head, expected_max_z=3.0)
    assert not r.ok and r.worst_collision_mm > 0.9


def test_tip_is_checked_where_it_goes_not_where_it_already_is():
    # A layer ends with its last line raised a little (edge polishing) and then back down to the
    # layer's height; the next layer lifts off from that very point. The lift starts below the
    # raised line next to it, but the nozzle is only where it already was (the unrotated TPU
    # ramp in two passes: 1 point, 0.003 mm past the tolerance). Going down to it from elsewhere
    # is still caught.
    head = engine.head_model("careful")
    raised = [G.Line("", G.Move(100, 100, 2.0, 100, 100.1, 2.12, e=0.01, layer=0), modified=True),
              G.Line("", G.Move(100, 100.1, 2.12, 100, 100.2, 2.0, e=0.01, layer=0), modified=True)]
    lift = G.Line("", G.Move(100, 100.2, 2.0, 100, 100.2, 2.4, e=0.0, layer=1), modified=True)
    r = check_program(raised + [lift], head, expected_max_z=3.0, max_slope_deg=0.0)  # tip tolerance 0.05
    assert r.ok, r.problems
    back = G.Line("", G.Move(100, 105, 2.4, 100, 100.15, 2.0, e=0.0, layer=1), modified=True)
    r = check_program(raised + [back], head, expected_max_z=3.0, max_slope_deg=0.0)
    assert not r.ok and r.collision_points > 0 and r.worst_collision_mm > 0.06


def test_a_wipe_after_the_layer_marker_belongs_to_the_layer_it_wipes():
    # Bambu Studio writes "; CHANGE_LAYER", then wipes back down the line it has just printed, at
    # that layer's height, and only then lifts. Counted in the new layer, the wipe went "under"
    # the layer it was wiping on a 29 deg flank by the height grid's rounding (the user's board
    # at Z 300 %: 0.170 mm with 0.167 allowed, 0.1.13).
    k = np.tan(np.radians(29.4)) / np.sqrt(2)  # bent: the layers rise along (1, 1)
    src = ["G90", "M83"]
    for n in range(10):
        z = round(0.2 * (n + 1), 3)
        src += ["; CHANGE_LAYER", f"; Z_HEIGHT: {z:g}", "; LAYER_HEIGHT: 0.2"]
        if n:
            src += ["; WIPE_START", "G1 X100.5 Y100.5 E-.3 F24000", "G1 X100 Y100 E-.1", "; WIPE_END",
                    "G1 E-.04 F1800", f"G1 Z{z + 0.4:g} F30000", f"G1 Z{z:g}", "G1 E.44 F1800"]
        else:
            src += [f"G1 X100 Y100 Z{z:g} F12000"]
        src += ["; FEATURE: Internal solid infill", "G1 X101 Y101 E.05 F3000"]  # straight up the flank

    def bent(lines, wipe_layer=0):
        out = []
        for ln in lines:
            m = ln.move
            if m is not None and m.x0 > 50:
                m = replace(m, z0=m.z0 + k * (m.x0 + m.y0 - 200), z1=m.z1 + k * (m.x1 + m.y1 - 200),
                            layer=m.layer + (wipe_layer if m.e < 0 and m.xy_length > 0 else 0))
                ln = G.Line(ln.raw, m, modified=True)
            out.append(ln)
        return out

    lines = G.parse("\n".join(src) + "\n")
    head = engine.head_model("careful")
    r = check_program(bent(lines), head, expected_max_z=4.0, max_slope_deg=32.0)
    assert r.ok, r.problems
    r = check_program(bent(lines, wipe_layer=1), head, expected_max_z=4.0, max_slope_deg=32.0)
    assert not r.ok and 0.167 < r.worst_collision_mm < 0.2  # how 0.1.13 counted it


def test_check_catches_body_box_hits():
    head = engine.head_model("careful")
    wall = _wall(12.0)
    # 7 mm in front of the nozzle the silicone sock is clear, but the fan duct outlets
    # (5 mm above the tip, 10-24 mm to the side) pass over a 12 mm wall at z = 2
    r = check_program(wall + [_bent(85.0, 2.0, len(wall))], head, expected_max_z=12.0)
    assert not r.ok


def test_ironing_is_not_counted_as_printed_material():
    # Ironing rides on the uphill edge of a slope, so its nozzle is above the printed top under
    # it, and it adds a tenth of a layer at most. Counted as material, its heights made the
    # ring's outer wall, printed earlier in the same layer, fail the check (rim.3mf, 0.1.7).
    head = engine.head_model("careful")
    wall = _wall(4.0)
    n = len(wall)
    outer = G.Line("", G.Move(103, 95, 4.4, 103, 115, 4.4, e=0.5, layer=n), modified=True)

    def top(feature):
        return G.Line("", G.Move(104, 95, 5.8, 104, 115, 5.8, e=0.002, layer=n, feature=feature), modified=True)

    assert check_program(wall + [outer, top("Ironing")], head, expected_max_z=6.0).ok
    # real material that high, 1 mm from the nozzle, is a hit for the nozzle cone
    assert not check_program(wall + [outer, top("Top solid infill")], head, expected_max_z=6.0).ok


def test_check_flags_out_of_plate_and_too_high():
    head = engine.head_model("careful")
    r = check_program([_bent(300.0, 2.0, 0)], head, expected_max_z=2.0)
    assert not r.ok and any("plate" in p for p in r.problems)
    r = check_program([_bent(100.0, 9.0, 0)], head, expected_max_z=2.0)
    assert not r.ok and any("higher" in p for p in r.problems)


def test_batched_unwarp_matches_per_move(toy_profile):
    m = testmodels.wave(n=40)
    hf = rasterize_upper_envelope(m, res=0.5)
    T = printable_envelope(hf.z, 0.5, toy_profile, layer_allowance=0.2)
    f = build_column_ramp(HeightField(hf.grid, T), 0.2, 0.08, 0.28)
    X, Y = hf.grid.centers()
    Sw = np.where(np.isnan(hf.z), np.nan, f.to_slicer(X, Y, np.nan_to_num(hf.z, nan=-1)))
    lines = G.parse(raster_gcode(HeightField(hf.grid, Sw), 0.2, line_w=0.5))
    got = [ln.move for ln in unwarp_gcode(lines, f, max_seg=0.5) if ln.move is not None]
    ref = []
    for ln in lines:
        mv = ln.move
        if mv is None:
            continue
        ref += [mv] if max(mv.z0, mv.z1) <= f.z_base else unwarp_moves(mv, f, 0.5)
    assert len(got) == len(ref)
    a = np.array([(s.x0, s.y0, s.z0, s.x1, s.y1, s.z1, s.e) for s in got])
    b = np.array([(s.x0, s.y0, s.z0, s.x1, s.y1, s.z1, s.e) for s in ref])
    assert np.allclose(a, b, atol=1e-9)
