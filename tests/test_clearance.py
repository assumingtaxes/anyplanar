import numpy as np

from anyplanar.geometry.clearance import ClearanceProfile, max_slope_from_flat, printable_envelope, safe_nozzle_z


def test_safe_nozzle_z_single_spike(toy_profile):
    res = 0.1
    H = np.zeros((301, 301))
    H[150, 150] = 10.0
    Z = safe_nozzle_z(H, res, toy_profile)
    assert Z[150, 150] >= 10.0  # right above it: must clear the spike
    # 5 mm away the heater block (2.5 mm above tip) must clear it: z >= 10 - 2.5
    assert Z[150, 200] >= 7.5 - 1e-9
    # 30 mm away nothing matters except the bed
    Zfar = safe_nozzle_z(np.pad(H, 200), res, toy_profile)
    assert Zfar[350, 350 + 300] == 0.0


def test_envelope_satisfies_constraint(toy_profile):
    res = 0.25
    yy, xx = np.mgrid[0:120, 0:120] * res
    S = 2 + 6 * np.exp(-((xx - 15) ** 2 + (yy - 15) ** 2) / 40)  # steep bump
    T = printable_envelope(S, res, toy_profile, layer_allowance=0.2)
    assert np.all(T <= S + 1e-9)
    rng = np.random.default_rng(0)
    p = rng.integers(0, 120, (4000, 2))
    q = rng.integers(0, 120, (4000, 2))
    r = np.linalg.norm((p - q) * res, axis=1)
    lhs = T[q[:, 0], q[:, 1]] - T[p[:, 0], p[:, 1]]
    rhs = toy_profile(r) + 0.2
    assert np.all(lhs <= rhs + 1e-6)


def test_flat_slope_limit(toy_profile):
    # nozzle flat radius 0.5 mm, 0.2 mm layers -> atan(0.4) = 21.8 deg
    assert abs(max_slope_from_flat(toy_profile, 0.2) - 21.80) < 0.01


from pathlib import Path

from anyplanar.geometry.clearance import Box, ToolheadModel, _window_1d, best_rotation, clamped_volume

DATA = Path(__file__).resolve().parents[1] / "data" / "toolheads"


def test_window_1d_matches_bruteforce():
    rng = np.random.default_rng(1)
    a = rng.random((5, 40))
    for lo, hi in [(-3, 2), (4, 9), (-9, -4), (0, 0), (-2, 3)]:
        out = _window_1d(a, lo, hi, axis=1, op="max", cval=-1.0)
        hi2 = hi + 1 if (hi - lo) % 2 else hi  # implementation widens even windows by one
        for i in range(40):
            idx = [j for j in range(i + lo, i + hi2 + 1) if 0 <= j < 40]
            ref = a[:, idx].max(axis=1) if idx else np.full(5, -1.0)
            if any(j < 0 or j >= 40 for j in range(i + lo, i + hi2 + 1)):
                ref = np.maximum(ref, -1.0)
            assert np.allclose(out[:, i], ref)


def test_box_collision_is_directional():
    head = ToolheadModel("t", 0.3, ((0.3, 0.0), (3.0, 3.0)),
                         (Box("duct_right", 10, 24, -5, 5, 5.0),), margin=0.0)
    res = 0.5
    H = np.zeros((161, 161))
    H[80, 80 + 30] = 10.0  # a 10 mm spike 15 mm to the +X side of the centre cell
    Z = safe_nozzle_z(H, res, head)
    assert Z[80, 80] >= 5.0 - 1e-9  # duct (5 mm up) sits over the spike: tip must be >= 10 - 5
    H2 = np.zeros((161, 161))
    H2[80 + 30, 80] = 10.0  # same spike 15 mm to +Y: no duct there
    Z2 = safe_nozzle_z(H2, res, head)
    assert Z2[80, 80] == 0.0


def test_p1s_model_loads_and_prefers_rises_along_y():
    head = ToolheadModel.load(DATA / "bambu_p1s_stock.json")
    assert head.tip_flat_radius == 0.3 and len(head.boxes) >= 8
    res = 0.5
    yy, xx = np.mgrid[0:100, 0:100] * res  # 50 x 50 mm
    ramp_x = 2 + 0.25 * xx  # 14 deg rise along X
    ramp_y = 2 + 0.25 * yy  # same rise along Y
    vx = clamped_volume(ramp_x, res, head, 0.2)
    vy = clamped_volume(ramp_y, res, head, 0.2)
    assert vx > 2 * vy + 1.0
    ranked = best_rotation(lambda a: ramp_x if a == 0 else ramp_y, head, res, [0, 90])
    assert ranked[0][0] == 90.0


def test_p1s_envelope_keeps_the_nozzle_off_the_part():
    head = ToolheadModel.load(DATA / "bambu_p1s_stock.json")
    res = 0.25
    yy, xx = np.mgrid[0:120, 0:120] * res
    S = 2 + 3 * np.exp(-((xx - 15) ** 2 + (yy - 15) ** 2) / 8)  # a steep bump
    T = printable_envelope(S, res, head, layer_allowance=0.2)
    assert np.all(T <= S + 1e-9)
    rng = np.random.default_rng(1)
    p = rng.integers(0, 120, (20000, 2))
    q = np.clip(p + rng.integers(-14, 15, (20000, 2)), 0, 119)
    r = np.linalg.norm((p - q) * res, axis=1)
    cone = np.interp(r, [0.3, 0.34, 2.33, 2.81, 3.5], [0.0, 0.05, 2.5, 3.0, 3.5])
    rise = T[q[:, 0], q[:, 1]] - T[p[:, 0], p[:, 1]]
    assert np.all(rise <= cone + 0.2 + 1e-6)  # the cone at the true distance, plus one layer
    flat = r <= 0.3 + 1e-9
    assert np.all(rise[flat] <= 0.2 + 1e-6)  # under the flat: one layer
