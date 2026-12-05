"""Ironing on curved tops: the slicer's flat ironing pass is bent onto the curved top with the
rest of its layer, keeps the slicer's (small) flow, and is lifted on slopes just enough that the
nozzle's flat tip doesn't dig its uphill edge into the printed top."""

import shutil
from pathlib import Path

import numpy as np
import pytest

from anyplanar import engine
from anyplanar.integrations import bambu_studio as bs
from anyplanar.io import gcode as G
from anyplanar.toolpath.ironing import lift_ironing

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


def test_iron_top_option_turns_on_slicer_ironing(tmp_path):
    for on, want in ((False, "no ironing"), (True, "top")):
        assert bs.process_overrides(engine.Options(iron_top=on))["ironing_type"] == want
    app = bs.SlicerApp("prusa", ["prusa-slicer"], "prusa-slicer")
    profiles = (tmp_path / "m.json", tmp_path / "p.json", tmp_path / "f.json")
    off, _ = bs.slice_command(app, tmp_path / "w.3mf", tmp_path, profiles, "Cool Plate")
    on, _ = bs.slice_command(app, tmp_path / "w.3mf", tmp_path, profiles, "Cool Plate", iron=True)
    assert "--ironing" not in off and on[on.index("--ironing-type") + 1] == "top"


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_ramp_is_ironed_along_its_slope(tmp_path, monkeypatch):
    monkeypatch.setenv("ANYPLANAR_HOME", str(tmp_path / "home"))
    job = engine.Job.create(Path("data/models/ramp.3mf"))
    engine.analyze(job, engine.Options(iron_top=True))
    engine.prepare(job)
    app = bs.SlicerApp("prusa", [shutil.which("prusa-slicer")], "prusa-slicer")
    src = bs.slice_model(app, job.dir / "warped.3mf", job.dir, job.options).read_text()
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
