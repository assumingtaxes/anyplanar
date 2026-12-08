"""Ironing on curved tops: the slicer's flat ironing pass is bent onto the curved top with the
rest of its layer, keeps the slicer's (small) flow, and is lifted on slopes just enough that the
nozzle's flat tip doesn't dig its uphill edge into the printed top."""

import math
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from anyplanar import engine
from anyplanar.integrations import bambu_studio as bs
from anyplanar.io import gcode as G
from anyplanar.toolpath.ironing import SmoothSettings, ironing_runs, lift_ironing, smooth_ironing

R = 0.3  # flat of the P1S nozzle tip (data/toolheads/bambu_p1s_stock.json)
PRESS = 0.05


def _surface(x, slope, z0=5.0):
    return z0 + slope * (np.asarray(x) - 100.0)


def _top(slope):
    """A printed top surface, 10 x 10 mm, rising along X: lines 0.4 mm apart."""
    return [G.Line("", G.Move(100, y, _surface(100, slope), 110, y, _surface(110, slope), e=0.4,
                              feature="Top surface", layer=0))
            for y in np.arange(100.0, 110.01, 0.4)]


def _iron(slope, above=0.0):
    """Ironing over that top, 0.15 mm apart, in 0.5 mm pieces as unwarping leaves them."""
    out = []
    for y in np.arange(101.0, 109.0, 0.15):
        for x in np.arange(101.0, 108.6, 0.5):
            out.append(G.Line("", G.Move(x, y, _surface(x, slope) + above, x + 0.5, y,
                                         _surface(x + 0.5, slope) + above, e=0.001,
                                         feature="Ironing", layer=0), modified=True))
    return out


def _ironing(lines):
    return [ln.move for ln in lines if ln.move is not None and ln.move.feature == "Ironing"]


def test_flat_top_is_ironed_at_its_own_height():
    top, iron = _top(0.0), _iron(0.0)
    out, raised = lift_ironing(top + iron, R, PRESS)
    assert raised == 0
    assert [m.z1 for m in _ironing(out)] == [m.z1 for m in _ironing(iron)]


def test_sloped_top_lifts_ironing_so_the_tip_flat_barely_presses():
    slope = 0.3  # about 17 degrees: the flat's uphill edge is 0.09 mm above its centre
    out, raised = lift_ironing(_top(slope) + _iron(slope), R, PRESS)
    m = _ironing(out)
    assert raised == len(m)
    x = np.array([v.x1 for v in m])
    z = np.array([v.z1 for v in m])
    lift = z - _surface(x, slope)
    # at most PRESS deep anywhere under the flat, and lifted no more than the grid needs
    assert (z >= _surface(x + R, slope) - PRESS - 1e-3).all()
    assert lift.max() < R * slope - PRESS + 0.06


def test_ironing_is_never_lowered_and_only_sees_what_is_printed_before_it():
    top = _top(0.3)
    high = _iron(0.3, above=0.2)
    out, raised = lift_ironing(top + high, R, PRESS)
    assert raised == 0 and [m.z1 for m in _ironing(out)] == [m.z1 for m in _ironing(high)]
    # a top printed after the ironing (a later layer) doesn't lift it
    out, raised = lift_ironing(_iron(0.3) + top, R, PRESS)
    assert raised == 0


def test_ironing_option_turns_on_slicer_ironing(tmp_path):
    for mode, want in (("off", "no ironing"), ("grip", "top"), ("smooth", "top")):
        assert bs.process_overrides(engine.Options(ironing=mode))["ironing_type"] == want
    app = bs.SlicerApp("prusa", ["prusa-slicer"], "prusa-slicer")
    profiles = (tmp_path / "m.json", tmp_path / "p.json", tmp_path / "f.json")
    off, _ = bs.slice_command(app, tmp_path / "w.3mf", tmp_path, profiles, "Cool Plate")
    on, _ = bs.slice_command(app, tmp_path / "w.3mf", tmp_path, profiles, "Cool Plate", iron=True)
    assert "--ironing" not in off and on[on.index("--ironing-type") + 1] == "top"


def test_options_from_older_versions_and_out_of_range_values():
    assert engine.Options.from_dict({"iron_top": True}).ironing == "grip"  # saved by 0.1.5
    o = engine.Options.from_dict({"ironing": "mirror", "iron_spacing_mm": 5, "iron_press_mm": -1, "top_skin_mm": "x"})
    assert o.ironing == "off" and o.iron_spacing_mm == 0.3 and o.iron_press_mm == 0.0 and o.top_skin_mm == 1.0


def _slicer_ironing(slope, z0=5.0):
    """The slicer's flat ironing, bent: lines along Y (across a slope that rises along X)."""
    out, k = [], 0
    for x in np.arange(101.0, 109.01, 0.15):
        ys = (101.0, 109.0) if k % 2 == 0 else (109.0, 101.0)
        z = _surface(x, slope, z0)
        out.append(G.Line("", G.Move(x, ys[0], z, x, ys[1], z, e=0.01, f=1800, feature="Ironing", layer=0),
                          modified=True))
        k += 1
    return out


def test_smooth_ironing_runs_down_the_slope_over_the_same_area():
    slope = 0.3
    before = [G.Line("; FEATURE: Ironing")]
    prog = _top(slope) + before + _slicer_ironing(slope) + [G.Line("; CHANGE_LAYER")]
    assert ironing_runs(prog) == [(len(_top(slope)) + 1, len(prog) - 2)]
    cfg = SmoothSettings(spacing=0.12, flow=0.1, speed=20, press=PRESS)
    out, info = smooth_ironing(prog, R, surface=lambda x, y: _surface(x, slope), cfg=cfg)
    assert info["runs"] == 1 and info["moves"] > 0
    iron = [m for m in _ironing(out) if m.f == cfg.speed * 60 and m.xy_length > 0.05]  # not travel
    # along the fall line (X), covering the same area
    along = sum(m.xy_length for m in iron if abs(m.y1 - m.y0) < 0.02 * m.xy_length)
    assert along > 0.95 * sum(m.xy_length for m in iron)
    ys = sorted({round(m.y0, 3) for m in iron})
    assert ys[0] < 101.2 and ys[-1] > 108.8 and np.diff(ys).max() < 0.13
    xs = [v for m in iron for v in (m.x0, m.x1)]
    assert min(xs) < 101.1 and max(xs) > 108.9
    # on the top: the flat's uphill edge presses PRESS, its centre stays above the surface
    x = np.array([m.x1 for m in iron])
    z = np.array([m.z1 for m in iron])
    assert (z >= _surface(x + R, slope) - PRESS - 0.04).all()
    assert (z <= _surface(x, slope) + R * slope).all()
    # the slicer's amount of plastic per area (flow x layer height), all of it laid going downhill:
    # the nozzle is held off this slope, and only a downhill stroke smooths what it lays
    e = sum(m.e for m in iron) * math.pi * 0.875 ** 2
    assert e / (sum(m.xy_length for m in iron) * cfg.spacing) == pytest.approx(cfg.flow * cfg.layer_h, rel=0.03)
    assert all(m.e == 0 for m in iron if m.z1 > m.z0 + 0.01)
    # it starts where the slicer's ironing started and ends where it ended
    moves = [ln.move for ln in out if ln.move is not None]
    first = next(i for i, m in enumerate(moves) if m.feature == "Ironing")
    src = _slicer_ironing(slope)
    assert (moves[first].x0, moves[first].y0) == (src[0].move.x0, src[0].move.y0)
    assert (moves[-1].x1, moves[-1].y1) == (src[-1].move.x1, src[-1].move.y1)
    assert moves[-1].f == src[-1].move.f
    assert out[-1].raw == "; CHANGE_LAYER" and before[0] in out


def test_smooth_ironing_raises_the_slicers_wipe_after_it():
    # Bambu Studio wipes back along its last ironing line after the layer change; bent onto the
    # slope, the flat's uphill edge would dig in (the dome in the bambu-studio CI job, 0.19 mm)
    slope = 0.3
    src = _slicer_ironing(slope)
    end = src[-1].move
    zw = _surface(end.x1 - 0.5, slope)
    wipe = [G.Line("; CHANGE_LAYER"),
            G.Line("G1 X Y E-.76", G.Move(end.x1, end.y1, end.z1, end.x1 - 0.5, end.y1, zw, e=-0.76, f=1800,
                                          feature="Ironing", layer=1), modified=True),
            G.Line("G1 E-.04", G.Move(end.x1 - 0.5, end.y1, zw, end.x1 - 0.5, end.y1, zw, e=-0.04, f=1800,
                                      feature="Ironing", layer=1), modified=True)]
    prog = _top(slope) + src + wipe
    out, _ = smooth_ironing(prog, R, surface=lambda x, y: _surface(x, slope),
                            cfg=SmoothSettings(spacing=0.12, flow=0.1, speed=20, press=PRESS))
    w = [ln.move for ln in out[-2:]]
    for m in w:
        assert m.z0 >= _surface(m.x0 + R, slope) - PRESS - 0.02
        assert m.z1 >= _surface(m.x1 + R, slope) - PRESS - 0.02
    assert (w[0].x1, w[0].e) == (end.x1 - 0.5, -0.76) and out[-3].raw == "; CHANGE_LAYER"


def test_smooth_ironing_keeps_the_nozzle_up_where_it_stopped_and_no_further():
    # PrusaSlicer retracts and lifts on the spot where its ironing ended, under the next layer's
    # name, then travels to the next start (no retraction on the way) and comes down there.
    # What happens on the spot rises with the ironing's end (the flat's uphill edge would
    # otherwise come back down onto the slope it just ironed); the travel, the next start and
    # the slicer's own end of print (not bent) are left as they are.
    slope = 0.3
    src = _slicer_ironing(slope)
    end = src[-1].move
    x, y, z = end.x1, end.y1, end.z1
    nx, ny = 103.0, 105.0
    zn = _surface(nx, slope)  # the next layer's start, down on the top (a clamped area)

    def bent(raw, *m, **kw):
        return G.Line(raw, G.Move(*m, **kw), modified=True)

    tail = [G.Line(";LAYER_CHANGE"),
            bent("G1 E-.4 F2400", x, y, z, x, y, z, e=-0.4, f=2400, feature="Perimeter", layer=1),
            bent("G1 Z.5 F18000", x, y, z, x, y, z + 0.13, f=18000, feature="Perimeter", layer=1),
            bent("G1 X103 Y105", x, y, z + 0.13, nx, ny, zn + 0.13, f=18000, feature="Ironing", layer=1),
            bent("G1 Z.4", nx, ny, zn + 0.13, nx, ny, zn, f=18000, feature="Ironing", layer=1),
            bent("G1 E.4 F2400", nx, ny, zn, nx, ny, zn, e=0.4, f=2400, feature="Ironing", layer=1),
            G.Line(";TYPE:Perimeter"),
            bent("G1 F2358", nx, ny, zn, nx, ny, zn, f=2358, feature="Perimeter", layer=1)]
    end_of_print = G.Line("G1 Z20 F3000", G.Move(nx, ny, zn, nx, ny, 20.0, f=3000, feature="Custom", layer=1))
    prog = _top(slope) + src + tail
    cfg = SmoothSettings(spacing=0.12, flow=0.1, speed=20, press=PRESS)
    out, _ = smooth_ironing(prog, R, surface=lambda x, y: _surface(x, slope), cfg=cfg)
    k = next(i for i, ln in enumerate(out) if ln.raw == "G1 E-.4 F2400")
    retract, lift = out[k].move, out[k + 1].move
    last = next(ln.move for ln in reversed(out[:k]) if ln.move is not None)
    assert retract.z0 == retract.z1 == last.z1 > z + 0.02  # stays up where the ironing ended
    assert retract.z1 >= _surface(x + R, slope) - PRESS - 0.02
    assert lift.z0 == retract.z1 and lift.z1 == z + 0.13
    assert out[k + 2:] == tail[3:]  # the travel and all after it: as the slicer wrote them
    # the end of print right after the ironing: not the ironing's to change
    out, _ = smooth_ironing(_top(slope) + src + [G.Line(";LAYER_CHANGE"), end_of_print], R,
                            surface=lambda x, y: _surface(x, slope), cfg=cfg)
    assert out[-1] is end_of_print


def _bump(x, y):
    """A low dome: the fall lines point every way (17 deg at its foot)."""
    return 7.0 - 0.04 * ((np.asarray(x) - 105.0) ** 2 + (np.asarray(y) - 105.0) ** 2)


def _bump_program():
    top, iron = [], []
    for y in np.arange(100.0, 110.01, 0.4):  # the printed top, in 0.5 mm pieces
        for x in np.arange(100.0, 109.51, 0.5):
            top.append(G.Line("", G.Move(x, y, _bump(x, y), x + 0.5, y, _bump(x + 0.5, y), e=0.02,
                                         feature="Top surface", layer=0)))
    for k, x in enumerate(np.arange(101.0, 109.01, 0.15)):  # the slicer's ironing, bent
        ys = np.arange(101.0, 109.01, 0.5)
        ys = ys if k % 2 == 0 else ys[::-1]
        for ya, yb in zip(ys, ys[1:]):
            iron.append(G.Line("", G.Move(x, ya, _bump(x, ya), x, yb, _bump(x, yb), e=0.001, f=1800,
                                          feature="Ironing", layer=0), modified=True))
    return top + iron


def test_smooth_ironing_bends_with_a_top_that_slopes_every_way():
    # The wave printed with 0.1.6 showed petals: the top was split by slope direction into
    # patches of straight lines, each catching the light its own way. Lines that bend with the
    # slope change direction smoothly instead.
    cfg = SmoothSettings(spacing=0.12, flow=0.1, speed=20, press=PRESS)
    out, info = smooth_ironing(_bump_program(), R, surface=_bump, cfg=cfg)
    assert info.get("curved")
    iron = [m for m in _ironing(out) if m.f == cfg.speed * 60 and m.xy_length > 0]
    seg = np.array([[(m.x0, m.y0), (m.x1, m.y1)] for m in iron])
    d = seg[:, 1] - seg[:, 0]
    L = np.hypot(d[:, 0], d[:, 1])
    mid = seg.mean(axis=1) - 105.0
    g = -0.08 * mid  # the slope's direction
    s = np.hypot(g[:, 0], g[:, 1])
    cos = np.abs((d * g).sum(axis=1)) / (L * np.maximum(s, 1e-9))
    sloped = s > 0.05
    assert (L * (cos > math.cos(math.radians(10))))[sloped].sum() > 0.95 * L[sloped].sum()
    # every point of the area is under the flat of the tip on some line
    pts = np.concatenate([seg[:, 0] + t * d for t in np.linspace(0, 1, 4)])
    grid = np.stack(np.meshgrid(np.arange(101.5, 108.5, 0.1), np.arange(101.5, 108.5, 0.1)), -1).reshape(-1, 2)
    from scipy.spatial import cKDTree
    assert cKDTree(pts).query(grid)[0].max() < R
    # the setting's plastic per area, where the lines bunch up and where they fan out
    e = sum(m.e for m in iron if m.e > 0) * math.pi * 0.875 ** 2
    assert e / 64.0 == pytest.approx(cfg.flow * cfg.layer_h, rel=0.1)
    # on the top: the flat's highest point presses at most PRESS
    for m in iron:
        rim = _bump(m.x1, m.y1) + R * 0.08 * math.hypot(m.x1 - 105.0, m.y1 - 105.0)
        assert m.z1 >= rim - PRESS - 0.04


def _plastic_per_area(moves, x0=100.0, size=10.0, res=0.02, flat=0.3):
    """Ironing plastic per area (um of a layer), smeared over the tip's flat, on a grid."""
    from scipy import ndimage
    n = int(size / res)
    grid = np.zeros((n, n))
    for m in moves:
        if not (m.e > 0 and m.xy_length > 0):
            continue
        k = max(2, int(math.ceil(m.xy_length / (0.5 * res))))
        t = (np.arange(k) + 0.5) / k
        ix = ((m.x0 + (m.x1 - m.x0) * t - x0) / res).astype(int)
        iy = ((m.y0 + (m.y1 - m.y0) * t - x0) / res).astype(int)
        ok = (ix >= 0) & (ix < n) & (iy >= 0) & (iy < n)
        np.add.at(grid, (iy[ok], ix[ok]), m.e * math.pi * 0.875 ** 2 / k)
    kk = int(round(flat / res))
    yy, xx = np.mgrid[-kk:kk + 1, -kk:kk + 1]
    disc = (xx * xx + yy * yy <= kk * kk).astype(float)
    sm = ndimage.convolve(grid, disc / disc.sum(), mode="constant") / (res * res) * 1000
    Y, X = np.mgrid[0:n, 0:n]
    return sm, x0 + (X + 0.5) * res, x0 + (Y + 0.5) * res


def test_curved_tops_are_ironed_downhill_with_even_plastic():
    # On the TPU Dome (0.1.9) neighbouring lines often went the same way, and only downhill strokes
    # got plastic: it came out in bands a few lines wide, from half to one and a half times the
    # setting, felt as ridges down the slope. Now every line is ironed downhill and gets its own.
    cfg = SmoothSettings(spacing=0.12, flow=0.1, speed=20, press=PRESS)
    out, info = smooth_ironing(_bump_program(), R, surface=_bump, cfg=cfg)
    moves = _ironing(out)
    printing = [m for m in moves if m.e > 0 and m.xy_length > 0]
    uphill = [m for m in printing if m.z1 > m.z0 + 0.02 * m.xy_length]
    # uphill only on the crown, where the slope doesn't hold the tip off (the 0.3 mm flat rises
    # 0.024 r mm on this bump, under the 0.05 mm press inside r 2.1 mm): it irons the same either way
    assert len(uphill) <= 0.02 * len(printing)
    assert max(math.hypot(m.x0 - 105.0, m.y0 - 105.0) for m in uphill) < 2.1
    sm, X, Y = _plastic_per_area(printing)
    r = np.hypot(X - 105.0, Y - 105.0)
    v = sm[(r > 1.0) & (r < 3.6)]
    nominal = cfg.flow * cfg.layer_h * 1000
    # each point gets the plastic for the top nearest it, so it comes out even where lines fan
    # out or end too (by the gaps beside the lines: 5% short on average, thin bands to 0.8)
    assert abs(v.mean() - nominal) < 0.03 * nominal
    assert np.percentile(v, 5) > 0.88 * nominal and np.percentile(v, 95) < 1.1 * nominal
    # the nozzle glides back up each line clear of the top, outside the ironing brackets
    glides = [m for m in moves if m.f == cfg.travel_speed * 60 and m.xy_length > 0]
    assert info["climbs"] > 100 and glides
    assert min(m.z1 - _bump(m.x1, m.y1) for m in glides) > 0.09


def test_a_flat_crown_is_ironed_one_way():
    # The fall line turns fast near a top's highest point: lines along it ran into the crown from
    # every side (the TPU Dome's star). Below a few degrees of slope the lines turn to the
    # slicer's direction instead (here along Y).
    cfg = SmoothSettings(spacing=0.12, flow=0.1, speed=20, press=PRESS)
    out, _ = smooth_ironing(_bump_program(), R, surface=_bump, cfg=cfg)
    crown = [m for m in _ironing(out) if m.f == cfg.speed * 60 and m.xy_length > 0.05
             and math.hypot(0.5 * (m.x0 + m.x1) - 105.0, 0.5 * (m.y0 + m.y1) - 105.0) < 0.25]
    assert len(crown) >= 5
    for m in crown:
        assert abs(m.x1 - m.x0) < math.sin(math.radians(10)) * m.xy_length


def _egg(x, y):
    """The wave sample's top, an egg crate: peaks, pits and saddles."""
    return 5.0 + 2.0 * np.sin(2 * np.pi * np.asarray(x) / 40.0) * np.cos(2 * np.pi * np.asarray(y) / 40.0)


def test_lines_that_close_on_themselves_stop():
    # On the wave, the slicer's direction (here along X) and the fall line, blended where the top
    # flattens, closed into loops: down a slope, across the flat pit, up the slope beside and back
    # across the flat peak. Lines went round them for metres, and Smooth ironing took 173 minutes
    # in Bambu Studio's estimate. A line now stops where it comes back to itself.
    top, iron = [], []
    for y in np.arange(0.0, 20.01, 0.4):
        for x in np.arange(0.0, 19.51, 0.5):
            top.append(G.Line("", G.Move(x, y, _egg(x, y), x + 0.5, y, _egg(x + 0.5, y), e=0.02,
                                         feature="Top surface", layer=0)))
    for k, y in enumerate(np.arange(1.0, 19.01, 0.15)):
        xs = np.arange(1.0, 19.01, 0.5)
        xs = xs if k % 2 == 0 else xs[::-1]
        for xa, xb in zip(xs, xs[1:]):
            iron.append(G.Line("", G.Move(xa, y, _egg(xa, y), xb, y, _egg(xb, y), e=0.001, f=1800,
                                          feature="Ironing", layer=0), modified=True))
    cfg = SmoothSettings(spacing=0.12, flow=0.1, speed=20, press=PRESS)
    _, info = smooth_ironing(top + iron, R, surface=_egg, cfg=cfg)
    assert info.get("curved")
    # about one line per spacing over the 18 x 18 mm ironed (it was 8 times that)
    assert 0.85 < info["length_mm"] * cfg.spacing / (18 * 18) < 1.1


def test_the_last_run_blends_into_the_one_before():
    # A later pass of curved layers (the Dome's middle) is ironed by the last run. It irons a band
    # around the pass too, its plastic fading out across it while the run before fades in: the
    # two runs blend instead of both stopping at the pass's edge (the TPU Dome's ring).
    cfg = SmoothSettings(spacing=0.12, flow=0.1, speed=20, press=PRESS)
    prog = _bump_program()
    top = [ln for ln in prog if ln.move.feature != "Ironing"]
    iron = [ln for ln in prog if ln.move.feature == "Ironing"]
    later = [G.Line("", replace(ln.move, layer=1), modified=True) for ln in iron
             if math.hypot(0.5 * (ln.move.x0 + ln.move.x1) - 105, 0.5 * (ln.move.y0 + ln.move.y1) - 105) < 2.0]
    ring = [ln for ln in iron if math.hypot(0.5 * (ln.move.x0 + ln.move.x1) - 105,
                                             0.5 * (ln.move.y0 + ln.move.y1) - 105) >= 1.8]
    pause = G.Line("", G.Move(110, 110, 8, 110, 110, 8, e=0.0, layer=1))
    rr = lambda x, y: np.hypot(np.asarray(x) - 105.0, np.asarray(y) - 105.0)  # noqa: E731
    weight = lambda x, y: np.clip((3.5 - rr(x, y)) / 1.5, 0.0, 1.0)  # noqa: E731
    blend = (lambda x, y: weight(x, y) > 0, weight, (101.5, 101.5, 108.5, 108.5))
    out, info = smooth_ironing(top + ring + [pause] + later, R, surface=_bump, cfg=cfg, blend=blend)
    assert info["runs"] == 2
    moves = [ln.move for ln in out if ln.move is not None and ln.move.feature == "Ironing"]
    first = [m for m in moves if m.layer == 0 and m.e > 0]
    last = [m for m in moves if m.layer == 1 and m.e > 0]
    mid = lambda ms: rr([0.5 * (m.x0 + m.x1) for m in ms], [0.5 * (m.y0 + m.y1) for m in ms])  # noqa: E731
    assert mid(first).min() > 1.9  # the run before leaves the later pass alone
    assert mid(last).max() > 3.2  # the last run reaches across the band
    nominal = cfg.flow * cfg.layer_h * 1000
    a, X, Y = _plastic_per_area(first)
    b, _, _ = _plastic_per_area(last)
    r = rr(X, Y)
    band = (r > 2.4) & (r < 3.0)
    assert 0.2 * nominal < np.median(a[band]) < 0.8 * nominal  # each lays part of it there
    assert 0.2 * nominal < np.median(b[band]) < 0.8 * nominal
    assert np.median((a + b)[band]) == pytest.approx(nominal, rel=0.2)  # together, the setting


def _bracketed(prog):
    """Bambu Studio's way: M1031 S1 before each ironing path, S0 after it."""
    out, inside = [], False
    for ln in prog:
        iron = ln.move is not None and ln.move.feature == "Ironing"
        if iron and not inside:
            out.append(G.Line("M1031 S1 ;IRONING_EXTRUSIONS_START"))
            inside = True
        elif not iron and inside:
            out.append(G.Line("M1031 S0 ;IRONING_EXTRUSIONS_END"))
            inside = False
        out.append(ln)
    if inside:
        out.append(G.Line("M1031 S0 ;IRONING_EXTRUSIONS_END"))
    return out


@pytest.mark.parametrize("shape", ["slope", "bump"])
def test_smooth_ironing_keeps_bambus_ironing_brackets_around_its_own_paths(shape):
    cfg = SmoothSettings(spacing=0.12, flow=0.1, speed=20, press=PRESS)
    if shape == "slope":
        prog, surface = _top(0.3) + _bracketed(_slicer_ironing(0.3)), (lambda x, y: _surface(x, 0.3))
    else:
        prog, surface = _bracketed(_bump_program()), _bump
    out, _ = smooth_ironing(prog + [G.Line("; CHANGE_LAYER")], R, surface=surface, cfg=cfg)
    state, seen = False, []
    for ln in out:
        if ln.move is None and ln.raw.startswith("M1031"):
            want = ln.raw.startswith("M1031 S1")
            assert want != state  # alternates: never on twice or off twice
            state = want
            seen.append(want)
            continue
        m = ln.move
        if m is None or m.feature != "Ironing" or m.xy_length == 0:
            continue
        if m.e > 0:
            assert state, "Smooth's ironing ran outside Bambu's ironing brackets"
        if m.f == cfg.travel_speed * 60:
            assert not state, "a hop between lines ran inside the ironing brackets"
    assert seen and seen[0] is True and state is False


def _cooling_program(temp=True):
    """A top and the slicer's ironing over it, after a start that sets the nozzle and fans as
    Bambu Studio does and purges a line along the front edge (no layer yet: not the part)."""
    start = [G.Line("M109 S230")] if temp else []
    start += [G.Line("", G.Move(18, 1, 0.3, 240, 1, 0.3, e=12.0, f=1800)),
              G.Line("M106 S255"), G.Line("M106 P2 S178")]
    return start + _top(0.3) + _bracketed(_slicer_ironing(0.3)) + [G.Line("; CHANGE_LAYER")]


def test_each_run_can_wait_beside_the_part_to_cool_first():
    # TPU ironed within 6 to 7 min of its top layer came out rough, the rest smooth (TPU Dome, 0.1.10)
    cfg = SmoothSettings(spacing=0.12, flow=0.1, speed=15, press=0.02, cool_s=480, cool_area=50)
    surface = lambda x, y: _surface(x, 0.3)  # noqa: E731
    out, info = smooth_ironing(_cooling_program(), R, surface=surface, cfg=cfg)
    assert info["cooled_runs"] == 1
    plain, info0 = smooth_ironing(_cooling_program(), R, surface=surface, cfg=replace(cfg, cool_s=0))
    assert not any(ln.raw.startswith("M400") for ln in plain) and info0["cool_s"] == 0
    a = next(i for i, ln in enumerate(out) if ln.raw == "M400")
    b = max(i for i, ln in enumerate(out) if ln.raw.startswith("M106"))
    # fans on full, the nozzle 60 °C cooler until the last minute, then as they were
    assert [ln.raw for ln in out[a:b + 1]] == (
        ["M400", "M104 S170", "M106 P1 S255", "M106 P2 S255"] + ["M400 S60"] * 7
        + ["M104 S230", "M400 S60", "M109 S230", "M106 P1 S255", "M106 P2 S178"])
    # up off the top, retracted, over to beside the top (not the purge line), and back
    assert out[a - 1].raw.startswith("; anyplanar: cooling 8 min before ironing")
    there = [ln.move for ln in out[:a] if ln.move is not None][-3:]
    back = [ln.move for ln in out[b + 1:] if ln.move is not None][:3]
    assert there[0].e == -cfg.retract and back[2].e == cfg.retract
    start = (there[0].x0, there[0].y0, there[0].z0)
    assert start == pytest.approx((101.0, 101.0, _surface(101.0, 0.3)))
    park = (there[2].x1, there[2].y1, there[2].z1)
    assert park == pytest.approx((90.0, 101.0, 8.0 + 1.0))  # 10 mm left of the top, 1 above it
    assert there[1].z1 == back[0].z1 == park[2] and (back[2].x1, back[2].y1, back[2].z1) == pytest.approx(start)
    moves = there + back
    assert all(math.dist((p.x1, p.y1, p.z1), (q.x0, q.y0, q.z0)) < 1e-9 for p, q in zip(moves, moves[1:]))
    assert info["cool_s"] == pytest.approx(480, abs=1)
    # outside Bambu's ironing brackets, and the ironing itself as without the wait
    assert not any(ln.raw.startswith("M1031 S1") for ln in out[:b + 4])
    ironed = [(m.x0, m.y0, m.z0, m.x1, m.y1, m.z1, m.e) for m in _ironing(out) if m.e > 0 and m.xy_length > 0]
    assert ironed == [(m.x0, m.y0, m.z0, m.x1, m.y1, m.z1, m.e) for m in _ironing(plain) if m.e > 0 and m.xy_length > 0]
    # where the program set no temperature, the nozzle stays as it is
    out, _ = smooth_ironing(_cooling_program(temp=False), R, surface=surface, cfg=cfg)
    raws = [ln.raw for ln in out if ln.move is None]
    assert raws.count("M400 S60") == 8 and not any(r.startswith(("M104", "M109")) for r in raws)
    # a run over a few square millimetres doesn't wait (the rim: 22 of them, up to 76 mm² each);
    # this one irons 8 x 8 mm
    out, info = smooth_ironing(_cooling_program(), R, surface=surface, cfg=replace(cfg, cool_area=200))
    assert "cooled_runs" not in info and info["cool_s"] == 0
    assert not any(ln.raw.startswith("M400") for ln in out)


def _ramp(tmp_path, monkeypatch, **opts):
    monkeypatch.setenv("ANYPLANAR_HOME", str(tmp_path / "home"))
    job = engine.Job.create(Path("data/models/ramp.3mf"))
    engine.analyze(job, engine.Options(**opts))
    engine.prepare(job)
    app = bs.SlicerApp("prusa", [shutil.which("prusa-slicer")], "prusa-slicer")
    return job, bs.slice_model(app, job.dir / "warped.3mf", job.dir, job.options,
                               prepared=job.meta["prepared"]).read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_ramp_is_ironed_along_its_slope(tmp_path, monkeypatch):
    job, src = _ramp(tmp_path, monkeypatch, ironing="grip", align_top_lines=False)
    text, report = engine.finish_text(job, src)
    assert report["check"]["ok"], report["check"]["problems"]
    assert report["ironing_moves"] > 0

    def printing(t):
        return [ln.move for ln in G.parse(t) if ln.move is not None and ln.move.feature == "Ironing"
                and ln.move.e > 0 and ln.move.xy_length > 0]

    flat, bent = printing(src), printing(text)
    assert len({round(m.z1, 3) for m in flat}) == 1  # the slicer irons one flat top
    z = np.array([m.z1 for m in bent])
    top = job.meta["prepared"]["real_top_z"]
    assert z.max() > top - 0.5 and z.max() - z.min() > 0.5 * top  # bent onto the whole ramp
    assert z.max() < top + 0.2  # and not above it

    def per_mm(ms):
        return sum(m.e for m in ms) / sum(m.xy_length for m in ms)

    # ironing keeps the slicer's flow (it isn't scaled with the thicker or thinner layers below)
    assert per_mm(bent) == pytest.approx(per_mm(flat), rel=0.03)


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_ramp_smooth_top_lines_and_ironing_run_down_the_slope(tmp_path, monkeypatch):
    job, src = _ramp(tmp_path, monkeypatch, ironing="smooth", align_top_lines=True)
    prep = job.meta["prepared"]
    assert prep["fall_line"]["coherence"] > 0.9 and prep["top_line_deg"] is not None
    text, report = engine.finish_text(job, src)
    assert report["check"]["ok"], report["check"]["problems"]
    assert report["top_lines_vs_fall_line_deg"] <= 10  # the top layer's lines run down the slope
    fall = math.radians(prep["fall_line"]["deg"])
    iron = [ln.move for ln in G.parse(text) if ln.move is not None and ln.move.feature == "Ironing"
            and ln.move.e > 0 and ln.move.xy_length > 0.1]
    w = np.array([m.xy_length for m in iron])
    cos = np.abs([((m.x1 - m.x0) * math.cos(fall) + (m.y1 - m.y0) * math.sin(fall)) / m.xy_length for m in iron])
    assert (w * (cos > math.cos(math.radians(15)))).sum() > 0.9 * w.sum()
    z = np.array([m.z1 for m in iron])
    top = prep["real_top_z"]
    assert z.max() < top + 0.2 and z.max() - z.min() > 0.5 * top


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_ramp_top_skin_is_thick_where_the_layers_are_thin(tmp_path, monkeypatch):
    # The ramp's low end is 2 mm high: its curved layers are squeezed to 0.035 mm, and the first
    # print showed the infill through the 5-layer top there (0.18 mm). Too thin for an even skin,
    # it gets enough layers for 0.4 mm of solid there; 1 mm (29 layers, up to 6 mm at the high end)
    # made the top far stiffer than the sides.
    job, src = _ramp(tmp_path, monkeypatch)
    k = job.meta["prepared"]["top_shell_layers"]
    f = job.field()
    j_min = (np.nanmin(f.target.z) - f.z_base) / (f.z_top_slicer - f.z_base)
    assert k * 0.2 * j_min >= engine.THIN_SKIN_MIN_MM - 1e-6 and k < 20
    layers = {ln.move.layer for ln in G.parse(src) if ln.move is not None
              and ln.move.feature in ("Solid infill", "Top solid infill") and ln.move.e > 0}
    assert len(layers) >= k  # PrusaSlicer got the count


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_a_wrong_fill_direction_guess_is_measured_and_sliced_again(tmp_path, monkeypatch):
    # Bambu Studio's angle convention is only known from its source: if the top lines come out
    # the wrong way, slice_model measures them and slices once more with the difference.
    monkeypatch.setenv("ANYPLANAR_HOME", str(tmp_path / "home"))
    job = engine.Job.create(Path("data/models/ramp.3mf"))
    engine.analyze(job, engine.Options(align_top_lines=True))
    engine.prepare(job)
    prep = dict(job.meta["prepared"])
    prep["infill_direction"] = (prep["infill_direction"] + 90.0) % 180.0
    app = bs.SlicerApp("prusa", [shutil.which("prusa-slicer")], "prusa-slicer")
    out = bs.slice_model(app, job.dir / "warped.3mf", job.dir, job.options, prepared=prep)
    got, coherence = bs.top_line_direction(out)
    assert bs.angle_between(got, prep["top_line_deg"]) <= 2 and coherence > 0.9
    assert "slicing again" in (job.dir / "top_lines.txt").read_text(encoding="utf-8")
