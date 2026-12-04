import numpy as np

from anyplanar import testmodels
from anyplanar.geometry.clearance import printable_envelope
from anyplanar.geometry.heightfield import HeightField, rasterize_upper_envelope
from anyplanar.io import gcode as G
from anyplanar.layers.field import build_column_ramp
from anyplanar.planning.feed import limit_move
from anyplanar.sim.deposition import simulate_top_surface
from anyplanar.toolpath.toy_slicer import raster_gcode
from anyplanar.toolpath.warp import refine_mesh, unwarp_gcode, unwarp_moves, warp_mesh


def _setup(profile, res=0.5):
    m = testmodels.wave(n=60)
    hf = rasterize_upper_envelope(m, res=res)
    T = printable_envelope(hf.z, res, profile, layer_allowance=0.2)
    f = build_column_ramp(HeightField(hf.grid, T), 0.2, 0.08, 0.28)
    return m, hf, T, f


def test_field_roundtrip_and_bounds(toy_profile):
    m, hf, T, f = _setup(toy_profile)
    assert f.report["feasible"]
    X, Y = hf.grid.centers()
    Z = np.nan_to_num(hf.z, nan=1.0) * 0.9
    assert np.allclose(f.to_real(X, Y, f.to_slicer(X, Y, Z)), Z, atol=1e-9)
    top = f.to_real(X, Y, np.full_like(X, f.z_top_slicer))
    ok = ~np.isnan(T)
    assert np.allclose(top[ok], T[ok], atol=1e-9)
    assert 0.08 - 1e-6 <= f.report["t_min"] and f.report["t_max"] <= 0.28 + 1e-6


def test_refine_and_warp(toy_profile):
    m, hf, T, f = _setup(toy_profile)
    r = refine_mesh(m, 2.0)
    e = np.sort(np.r_[r.faces[:, [0, 1]], r.faces[:, [1, 2]], r.faces[:, [2, 0]]], axis=1)
    u, counts = np.unique(e, axis=0, return_counts=True)
    assert (counts == 2).all()  # still watertight / conforming
    assert np.linalg.norm(r.vertices[u[:, 0]] - r.vertices[u[:, 1]], axis=1).max() <= 2.0 + 1e-9
    w = warp_mesh(r, f)
    assert len(w.vertices) == len(r.vertices)


def test_unwarp_scales_extrusion_by_jacobian(toy_profile):
    m, hf, T, f = _setup(toy_profile)
    z = f.z_top_slicer - 0.1
    mv = G.Move(-10, 0, z, 10, 0, z, e=1.0, f=3000)
    subs = unwarp_moves(mv, f, 0.25)
    J = f.jacobian(np.linspace(-10, 10, 81)[:-1] + 0.125, 0, z)
    assert abs(sum(s.e for s in subs) - J.mean()) < 1e-6


def test_nonplanar_beats_planar_in_simulation(toy_profile):
    m, hf, T, f = _setup(toy_profile)
    X, Y = hf.grid.centers()
    Sw = np.where(np.isnan(hf.z), np.nan, f.to_slicer(X, Y, np.nan_to_num(hf.z, nan=-1)))
    bead = 0.55
    planar = simulate_top_surface(G.parse(raster_gcode(hf, 0.2, line_w=0.5)), hf.grid, bead_width=bead)
    warped = unwarp_gcode(G.parse(raster_gcode(HeightField(hf.grid, Sw), 0.2, line_w=0.5)), f, max_seg=0.5)
    nonplanar = simulate_top_surface(warped, hf.grid, bead_width=bead)
    inner = np.zeros_like(hf.z, bool)
    inner[6:-6, 6:-6] = True
    def rms(s):
        e = (hf.z - s.z)[inner]
        e = e[~np.isnan(e)]
        return np.sqrt(np.mean(e * e))
    assert rms(nonplanar) < 0.7 * rms(planar)


def test_z_speed_limit():
    mv = G.Move(0, 0, 0, 10, 0, 5, e=0.0, f=12000)
    lim = limit_move(mv, vz_max=10.0)
    vz = (lim.f / 60) * 5 / mv.length
    assert abs(vz - 10.0) < 1e-9
