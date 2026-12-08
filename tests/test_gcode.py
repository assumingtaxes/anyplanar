import math

from anyplanar.io import gcode as G

SAMPLE = """; HEADER_BLOCK_START
; HEADER_BLOCK_END
G90
M83
G1 X10 Y10 Z0.2 F12000
; CHANGE_LAYER
; Z_HEIGHT: 0.2
; LAYER_HEIGHT: 0.2
; FEATURE: Outer wall
G1 X20 Y10 E0.5 F3000
G1 X20 Y20 E0.5
; FEATURE: Top surface
G2 X30 Y20 I5 J0 E0.8
M73 P50 R1
"""


def test_parse_features_layers_and_relative_e():
    lines = G.parse(SAMPLE)
    mv = list(G.moves(lines))
    assert mv[0].e == 0 and mv[0].layer == -1
    assert mv[1].feature == "Outer wall" and mv[1].layer == 0 and mv[1].layer_z == 0.2
    assert mv[1].e == 0.5 and mv[1].f == 3000
    arc = [m for m in mv if m.feature == "Top surface"]
    assert len(arc) > 5  # linearised
    assert math.isclose(sum(m.e for m in arc), 0.8, rel_tol=1e-9)
    assert math.isclose(sum(m.xy_length for m in arc), math.pi * 5, rel_tol=1e-3)
    assert abs(arc[-1].x1 - 30) < 1e-9 and abs(arc[-1].y1 - 20) < 1e-9


def test_a_layer_starts_at_its_first_move_that_extrudes_or_changes_z():
    # Bambu Studio writes its layer marker, then wipes back along the layer it has just finished,
    # at that layer's height, then lifts: the wipe and the retraction belong to the finished layer
    bambu = """G90
M83
; CHANGE_LAYER
; Z_HEIGHT: 0.2
; LAYER_HEIGHT: 0.2
G1 X10 Y10 Z0.2 F12000
G1 X20 Y10 E0.5 F3000
; CHANGE_LAYER
; Z_HEIGHT: 0.4
; LAYER_HEIGHT: 0.2
; WIPE_START
G1 F24000
G1 X18 Y10 E-.3
; WIPE_END
G1 E-.04 F1800
M73 L2
G1 Z0.8 F30000
G1 X10 Y20 Z0.8
G1 Z0.4
G1 E.34 F1800
G1 X20 Y20 E0.5 F3000
"""
    mv = list(G.moves(G.parse(bambu)))
    wipe = [m for m in mv if m.e < 0]
    assert len(wipe) == 2 and all(m.layer == 0 and m.layer_z == 0.2 for m in wipe)
    lift = next(m for m in mv if m.z1 > m.z0 and m.z0 > 0)
    assert lift.layer == 1 and lift.layer_z == 0.4 and lift.layer_height == 0.2
    assert [m.layer for m in mv if m.e > 0] == [0, 1, 1]
    # PrusaSlicer: the marker, then straight up to the new layer; two markers with nothing in
    # between still count as two layers
    prusa = "G90\nM83\n;LAYER_CHANGE\n;Z:0.2\nG1 Z0.2\n;LAYER_CHANGE\n;LAYER_CHANGE\n;Z:0.6\n;HEIGHT:0.4\nG1 Z0.6\n"
    mv = list(G.moves(G.parse(prusa)))
    assert [(m.layer, m.layer_z) for m in mv] == [(0, 0.2), (2, 0.6)] and mv[1].layer_height == 0.4


def test_emit_unmodified_is_identity():
    # slicer arcs are cut into pieces for processing but written back as the slicer wrote them
    assert G.emit(G.parse(SAMPLE)) == SAMPLE
    wipe = "G1 X125 Y259.5 Z-1.01\nG2 I0.5 J0 F300\nG2 I0.5 J0 F3000\n"
    assert G.emit(G.parse(wipe)) == wipe


def test_a_changed_arc_piece_rewrites_the_whole_arc():
    lines = G.parse(SAMPLE)
    k = next(i for i, ln in enumerate(lines) if ln.arc and not ln.raw)  # a middle piece
    lines[k] = G.Line("", lines[k].move, modified=True)  # e.g. bent
    out = G.emit(lines)
    assert "G2" not in out and out.count("\nG1 X") > 5
    end = [ln for ln in out.splitlines() if ln.startswith("G1 X30 Y20")]
    assert end, "the arc still ends where the slicer's arc ended"


def test_absolute_e_renumbering():
    src = "G90\nM82\nG92 E0\nG1 X0 Y0 Z0.2 F600\nG1 X10 E1\nG1 X20 E2\nG1 X30 E3\n"
    lines = G.parse(src)
    out = []
    for ln in lines:
        if ln.move is not None and ln.move.e > 0 and ln.move.x1 == 10:
            for s in G.split_move(ln.move, 2.5):
                out.append(G.Line("", s, modified=True))
        else:
            out.append(ln)
    text = G.emit(out)
    # total extrusion preserved and absolute E still ends at 3
    assert text.strip().splitlines()[-1].endswith("E3")
    re = G.parse(text)
    assert math.isclose(sum(m.e for m in G.moves(re)), 3.0, rel_tol=1e-9)


def test_feed_formatting():
    assert G._fmt(3000, 0) == "3000"
    assert G._fmt(0.05, 5) == "0.05"


def test_rechain_starts_each_rewritten_move_where_the_nozzle_is():
    from dataclasses import replace

    lines = G.parse("G90\nM83\nG1 X0 Y0 Z1 F600\nG1 X10 Y0 E0.5\nG1 X20 Y0 E0.5\nG1 X30 Y0 E0.5\n")
    i = [k for k, ln in enumerate(lines) if ln.move is not None and ln.move.e > 0]
    # a pass lifted the end of the first printed move but left the next one's start below it
    lines[i[0]] = G.Line("", replace(lines[i[0]].move, z1=1.1), modified=True)
    lines[i[1]] = G.Line("", replace(lines[i[1]].move, z1=1.1), modified=True)
    out = G.rechain(lines)
    assert out[i[1]].move.z0 == 1.1 and out[i[1]].move.length == 10.0  # from where the nozzle is
    assert out[i[0]] is lines[i[0]] and out[i[2]] is lines[i[2]]
    assert G.emit(out) == G.emit(lines)  # the program itself doesn't change
    # after the slicer's own line (or a G92), where the nozzle is is the slicer's to say
    lines[i[1]] = G.parse("G1 X0 Y0 Z1\nG1 X20 Y0 E0.5\n")[1]
    lines[i[2]] = G.Line("", replace(lines[i[2]].move, z0=1.0, z1=1.2), modified=True)
    assert G.rechain(lines)[i[2]].move.z0 == 1.0
    with_g92 = lines[:i[1]] + [G.Line("G92 X0 Y0")] + [lines[i[2]]]
    assert G.rechain(with_g92)[-1].move.z0 == 1.0
