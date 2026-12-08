"""Curved layers in passes: where the print head can't reach the middle of a top while the rest is
printed (the Dome: the P1S's fan ducts), the middle gets its own curved layers, printed last."""

import math
import shutil
from pathlib import Path

import numpy as np
import pytest

from anyplanar import engine
from anyplanar.geometry.heightfield import rasterize_upper_envelope
from anyplanar.io import gcode as G
from anyplanar.io.meshio import load_mesh
from anyplanar.io.threemf import Mesh
from anyplanar.layers import field as fieldmod
from anyplanar.layers.field import ColumnRampField, build_field
from anyplanar.toolpath import ironing
from anyplanar.toolpath.warp import refine_mesh

H, H_MIN, H_MAX, ALLOW = 0.2, 0.08, 0.28, 0.2


def _surface(name: str, rotation: float = 0.0):
    path = Path(f"data/models/{name}.3mf")
    mesh = engine.place_on_plate(engine.rotate_z(load_mesh(path.read_bytes(), path.name), rotation))
    return rasterize_upper_envelope(mesh, engine.ANALYSIS_RES, upward_only=True)


def _field(name: str, safety: str = "careful", **kw):
    S = _surface(name)
    head = engine.head_model(safety)
    return S, head, build_field(S, head, ALLOW, H, H_MIN, H_MAX, first_layer_h=0.2, **kw)


@pytest.fixture(scope="module")
def dome():
    return _field("dome", skin_mm=1.0)


def test_the_dome_middle_gets_a_second_pass_that_reaches_it(dome):
    S, head, f = dome
    assert f.passes == 2
    ok = np.isfinite(S.z)
    assert np.mean((S.z - f.top.z)[ok] <= 0.05) > 0.999  # one pass: 70% of the top
    assert f.report["feasible"]
    (st,) = f.report["stages"]
    assert H_MIN / H - 1e-6 <= st["J_min"] and st["J_max"] <= H_MAX / H + 1e-6  # no layer out of range
    assert f.report["plan_check"]["worst_mm"] <= 0.05


def test_two_pass_field_maps_both_ways(dome, tmp_path):
    S, _, f = dome
    g = S.grid
    rng = np.random.default_rng(3)
    x = rng.uniform(g.x0, g.x0 + g.nx * g.res, 1500)
    y = rng.uniform(g.y0, g.y0 + g.ny * g.res, 1500)
    zs = np.linspace(0.0, f.z_top_slicer_final + 2.0, 300)
    X, Z = np.meshgrid(x, zs, indexing="ij")
    Y = np.repeat(y[:, None], len(zs), 1)
    zr = f.to_real(X, Y, Z)
    assert np.all(np.diff(zr, axis=1) > 0)  # strictly rising: no layer of zero thickness
    assert np.allclose(f.to_slicer(X, Y, zr), Z, atol=1e-9)
    # dz/dz' between knots is what unwarp scales extrusion by
    fd = np.diff(zr, axis=1) / np.diff(zs)[None, :]
    J = f.jacobian(X[:, :-1], Y[:, :-1], 0.5 * (Z[:, 1:] + Z[:, :-1]))
    _, edges = f._chain(x, y)  # the knots in slicer space (the even skin adds some)
    away = np.ones(fd.shape, bool)
    for e in edges:
        away &= ~((Z[:, :-1] < e[:, None]) & (Z[:, 1:] > e[:, None]))
    assert np.allclose(fd[away], J[away], atol=1e-9)
    f.save(tmp_path / "f.npz")
    g2 = ColumnRampField.load(tmp_path / "f.npz")
    assert g2.passes == 2 and np.allclose(g2.to_real(X, Y, Z), zr)


def test_the_second_pass_starts_where_the_first_ends_everywhere_more_is_printed_above():
    # The unrotated ramp: the second pass reaches only part of the high end. In slicer space
    # whatever is left above it must start at the same height everywhere, or the slicer prints
    # it while the second pass is still under way (head touching at 2237 points, 0.36 mm deep).
    S = _surface("ramp")
    head = engine.head_model("careful")
    f = build_field(S, head, ALLOW, H, H_MIN, H_MAX, max_passes=2)
    assert f.passes == 2
    (th, b), = f.stages
    full = f.report["stages"][0]["layers"] * H
    more = np.isfinite(S.z) & (S.z - f.top.z > 0.05)
    assert more.any() and np.allclose(b[more], full)
    assert f.report["plan_check"]["worst_mm"] <= 0.05


def test_a_pass_the_head_would_not_clear_is_dropped(monkeypatch):
    monkeypatch.setattr(fieldmod, "plan_clearance", lambda *a, **k: {"worst_mm": 1.0, "layer_z": 9.0, "at": [0, 0]})
    S, _, f = _field("dome")
    assert f.passes == 1
    assert f.report["dropped_passes"]["passes"] == 2


def test_the_top_skin_is_even_and_thick_enough_through_the_second_pass(dome):
    S, _, f = dome
    skin = 1.0
    assert f.skin == pytest.approx(skin)  # the Dome is thick enough for the whole skin
    n = engine.top_shell_layers(f, skin, H)
    assert n == 5  # 1 mm in 0.2 mm layers: 13 before the even skin (1 to 3.5 mm of solid top)
    ok = np.isfinite(S.z) & (S.z - f.top.z <= 0.05)  # where the layers reach the top
    X, Y = S.grid.centers()
    x, y = X[ok], Y[ok]
    _, T_end, Z_end = f._knots(x, y)
    depth = T_end - f.to_real(x, y, Z_end - n * H)  # how deep the top n slicer layers reach
    assert np.all(depth >= engine.THIN_SKIN_MIN_MM - 1e-6)
    th, b = f.stages[0]
    held = fieldmod.split_skin(f.skin, th.shape, [(th, b)], f.jmin, f.jmax)[1]
    rim = (b > 1e-9) & (held < skin - 1e-6)  # the second pass's rim: too thin to hold the skin
    on_rim = rim[ok]
    assert np.mean(np.abs(depth[~on_rim] - skin) < 1e-6) > 0.95  # exactly the skin almost everywhere
    # and in layers of exactly 0.2 mm: each of the top five is the top lowered by whole layers
    even = ~on_rim & (np.abs(depth - skin) < 1e-6)
    for k in range(1, n + 1):
        zk = f.to_real(x[even], y[even], Z_end[even] - k * H)
        assert np.allclose(T_end[even] - zk, k * H, atol=1e-6)


def test_the_even_skin_moves_the_squash_below_it():
    # The wave in one pass: the top 1 mm in 0.2 mm layers everywhere, the layers under it
    # between the thinnest and thickest the P1S prints
    S, _, f = _field("wave", skin_mm=1.0)
    assert f.passes == 1 and f.skin == pytest.approx(1.0) and f.report["feasible"]
    ok = np.isfinite(S.z)
    X, Y = S.grid.centers()
    x, y = X[ok], Y[ok]
    R, Z = f._chain(x, y)
    assert np.allclose(R[2] - R[1], 1.0) and np.allclose(Z[2] - Z[1], 1.0)  # the skin, at J = 1
    J = (R[1] - R[0]) / (Z[1] - Z[0])  # the band under it
    assert J.min() >= H_MIN / H - 1e-6 and J.max() <= H_MAX / H + 1e-6
    assert engine.top_shell_layers(f, 1.0, H) == 5


def test_a_part_too_thin_for_the_skin_gets_a_thinner_one():
    # The ramp's low end is 2 mm thick under a 9 mm rise: its layers are squashed already, with
    # no room under an even skin. It keeps its layers, and the solid top still reaches 0.4 mm.
    S, _, f = _field("ramp", skin_mm=1.0)
    assert f.skin == 0.0 and f.report["skin_target_mm"] == 1.0
    n = engine.top_shell_layers(f, 1.0, H)
    assert 5 <= n < 21  # 21 before: 1 mm at the low end, up to 6 mm of solid at the high end
    ok = np.isfinite(S.z) & (S.z - f.top.z <= 0.05)
    X, Y = S.grid.centers()
    _, T_end, Z_end = f._knots(X[ok], Y[ok])
    assert np.all(T_end - f.to_real(X[ok], Y[ok], Z_end - n * H) >= engine.THIN_SKIN_MIN_MM - 1e-6)


def test_the_second_pass_has_an_even_number_of_layers(dome):
    # solid fill turns 90 degrees every layer: an even count lays the middle's top lines the same
    # way as those around it (the TPU Dome in 0.1.9 had seven, and its top lines crossed at the edge)
    _, _, f = dome
    assert f.report["stages"][0]["layers"] % 2 == 0


def test_mesh_gets_short_edges_where_the_second_pass_ends():
    tri = Mesh(np.array([[0, 0, 0], [20, 0, 0], [0, 20, 0], [20, 20, 0]], float), np.array([[0, 1, 2], [1, 3, 2]]))
    hot = lambda x, y: (np.asarray(x) > 8) & (np.asarray(x) < 10)  # noqa: E731
    r = refine_mesh(tri, 2.0, fine=(hot, 0.25))
    e = np.sort(np.r_[r.faces[:, [0, 1]], r.faces[:, [1, 2]], r.faces[:, [2, 0]]], axis=1)
    u, counts = np.unique(e, axis=0, return_counts=True)
    a, b = r.vertices[u[:, 0]], r.vertices[u[:, 1]]
    L = np.linalg.norm(a - b, axis=1)
    mid = 0.5 * (a + b)
    assert L.max() <= 2.0 + 1e-9
    assert L[hot(mid[:, 0], mid[:, 1]) | hot(a[:, 0], a[:, 1]) | hot(b[:, 0], b[:, 1])].max() <= 0.25 + 1e-9
    away = (np.minimum(a[:, 0], b[:, 0]) > 12) | (np.maximum(a[:, 0], b[:, 0]) < 6)
    assert np.median(L[away]) > 1.0  # short edges only near the zone
    # conforming: an edge only one triangle uses is on the square's border (no hanging nodes)
    once = u[counts == 1]
    pa, pb = r.vertices[once[:, 0]], r.vertices[once[:, 1]]
    on_border = lambda p: np.isclose(p[:, 0], 0) | np.isclose(p[:, 0], 20) | np.isclose(p[:, 1], 0) | np.isclose(p[:, 1], 20)  # noqa: E731
    assert np.all((np.isclose(pa[:, 0], pb[:, 0]) | np.isclose(pa[:, 1], pb[:, 1])) & on_border(pa) & on_border(pb))


def test_last_ironing_area_takes_in_more_of_the_top():
    res = 0.05
    mask = np.zeros((20, 20), bool)
    mask[5:15, 5:15] = True
    area = (lambda x, y: np.hypot(np.asarray(x) - 3.0, np.asarray(y) - 0.5) < 1.0, (2.0, -0.5, 4.0, 1.5))
    out, ox, oy = ironing._add_area(mask, 0.0, 0.0, res, area)
    cx, cy = int(round((0.0 - ox) / res)), int(round((0.0 - oy) / res))
    assert out[cy:cy + 20, cx:cx + 20][mask].all()  # the slicer's area stays, on the same cells
    X = ox + (np.arange(out.shape[1]) + 0.5) * res
    Y = oy + (np.arange(out.shape[0]) + 0.5) * res
    iy, ix = int(np.argmin(np.abs(Y - 0.5))), int(np.argmin(np.abs(X - 3.0)))
    assert out[iy, ix]  # and the extra area is in


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_dome_prints_the_middle_last_and_clears_the_head(tmp_path, monkeypatch):
    from anyplanar.integrations import bambu_studio as bs

    monkeypatch.setenv("ANYPLANAR_HOME", str(tmp_path / "home"))
    job = engine.Job.create(Path("data/models/dome.3mf"))
    summary = engine.analyze(job, engine.Options(ironing="smooth"))
    assert summary["smooth_percent"] == 100 and summary["curved_passes"] == 2
    assert any("printed last" in n for n in summary["notes"])
    engine.prepare(job)
    app = bs.SlicerApp("prusa", [shutil.which("prusa-slicer")], "prusa-slicer")
    sliced = bs.slice_model(app, job.dir / "warped.3mf", job.dir, job.options, prepared=job.meta["prepared"])
    text, rep = engine.finish_text(job, sliced.read_text(encoding="utf-8"))
    assert rep["check"]["ok"], rep["check"]["problems"]
    f = job.field()
    moves = [ln.move for ln in G.parse(text) if ln.move is not None]
    printed = [(i, m) for i, m in enumerate(moves) if m.e > 0 and m.xy_length > 0 and m.layer >= 1
               and m.feature != "Ironing"]
    first = [i for i, m in printed if m.layer_z <= f.z_top_slicer + 1e-6]
    second = [i for i, m in printed if m.layer_z > f.z_top_slicer + 1e-6]
    assert second and min(second) > max(first)  # the middle's layers come after all the others
    # every bent layer of the second pass is between the thinnest and thickest the P1S prints
    xs = np.array([0.5 * (moves[i].x0 + moves[i].x1) for i in second])
    ys = np.array([0.5 * (moves[i].y0 + moves[i].y1) for i in second])
    zs = np.array([moves[i].layer_z - 0.5 * H for i in second])
    t = f.jacobian(xs, ys, zs) * H
    assert H_MIN - 1e-6 <= t.min() and t.max() <= H_MAX + 1e-6
    # the last ironing covers all of the second pass, its stepped rim too
    r_iron = [math.hypot(0.5 * (m.x0 + m.x1) - 128.0, 0.5 * (m.y0 + m.y1) - 128.0)
              for m in moves if m.feature == "Ironing" and m.e > 0 and m.xy_length > 0
              and m.layer_z > f.z_top_slicer + 1e-6]
    rim = f.later_passes_mask(margin_cells=0)
    X, Y = f.target.grid.centers()
    assert max(r_iron) >= np.hypot(X[rim] - 128.0, Y[rim] - 128.0).max() - 0.3
