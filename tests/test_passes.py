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
    return _field("dome")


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
    knots, _, _ = f._knots(x, y)
    edges = [np.full(len(x), f.z_base), np.full(len(x), f.z_top_slicer)] + [Z0 + s for _, Z0, _, s in knots]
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


def test_the_top_skin_is_thick_enough_through_the_second_pass(dome):
    S, _, f = dome
    skin = 1.0
    n = engine.top_shell_layers(f, skin, H)
    ok = np.isfinite(S.z) & (S.z - f.top.z <= 0.05)  # where the layers reach the top
    X, Y = S.grid.centers()
    x, y = X[ok], Y[ok]
    _, T_end, Z_end = f._knots(x, y)
    under = f.to_real(x, y, Z_end - n * H)  # the bottom of the top n slicer layers
    assert np.all(T_end - under >= skin - 1e-6)
    assert n < engine.MAX_TOP_SHELL_LAYERS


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
    text, rep = engine.finish_text(job, sliced.read_text())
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
