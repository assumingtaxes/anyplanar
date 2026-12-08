"""Filaments: PLA Basic and the TPUs Bambu Studio offers for the P1S with the 0.4 mm nozzle. Each
brings its own Bambu Studio profile, melt-rate limit and retraction, and starting values for
ironing; TPU's melt-rate limit is a fraction of PLA's, so the curved layers' thicker parts must
slow down to it."""

import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest

from anyplanar import engine, paths
from anyplanar.integrations import bambu_studio as bs
from anyplanar.io import gcode as G

P1S = "Bambu Lab P1S 0.4 nozzle"


def test_every_filament_has_its_p1s_profile():
    specs = engine.filaments()
    assert list(specs)[0] == "bambu_pla_basic"
    assert {"generic_tpu", "bambu_tpu_95a_hf", "bambu_tpu_90a"} <= set(specs)
    for fid, spec in specs.items():
        prof = json.loads((paths.data_dir() / "vendor" / "bambustudio" / "flattened" / spec["vendor_file"]).read_text(encoding="utf-8"))
        assert prof["name"] == spec["vendor_profile"], fid
        assert P1S in prof["compatible_printers"], fid  # Bambu Studio offers it for this printer
        limit = float(str(prof["filament_max_volumetric_speed"][0]))
        assert spec["max_volumetric_speed_mm3_s"] == limit, fid
        if spec["kind"] == "TPU":
            assert prof["filament_type"] == ["TPU"] and limit < 15 and not spec["ams"]


def test_tpu_slices_with_its_own_profile_and_gyroid_infill(tmp_path):
    tpu = engine.Options(filament="generic_tpu")
    assert bs.process_overrides(tpu)["sparse_infill_pattern"] == "gyroid"
    assert "sparse_infill_pattern" not in bs.process_overrides(engine.Options())
    machine, process, fil = bs.write_profiles(tmp_path, tpu)
    assert json.loads(fil.read_text(encoding="utf-8"))["name"] == "Generic TPU"
    assert json.loads(process.read_text(encoding="utf-8"))["sparse_infill_pattern"] == "gyroid"
    assert bs.project_settings(tpu, "hook")["filament_settings_id"] == ["Generic TPU"]
    app = bs.SlicerApp("prusa", ["prusa-slicer"], "prusa-slicer")
    cmd, _ = bs.slice_command(app, tmp_path / "w.3mf", tmp_path, (machine, process, fil), "Textured PEI Plate",
                              filament=engine.filament("generic_tpu"))
    assert cmd[cmd.index("--filament-max-volumetric-speed") + 1] == "3.2"
    assert cmd[cmd.index("--retract-length") + 1] == "0.4"


def test_retraction_is_the_filaments_own_where_it_has_one():
    block = "; retraction_length = 0.8\n; filament_retraction_length = {}\n"
    assert engine._retraction(block.format("0.4")) == 0.4  # TPU
    assert engine._retraction(block.format("nil")) == 0.8  # PLA: the printer's
    assert engine._retraction("", 0.4) == 0.4


def test_options_keep_a_known_filament():
    assert engine.Options.from_dict({"filament": "bambu_tpu_90a"}).filament == "bambu_tpu_90a"
    assert engine.Options.from_dict({"filament": "nylon"}).filament == "bambu_pla_basic"
    assert engine.Options.from_dict({}).filament == "bambu_pla_basic"
    d = engine.filament_option_defaults("generic_tpu")
    assert d["iron_speed_mm_s"] < engine.Options.iron_speed_mm_s and d["iron_press_mm"] < engine.Options.iron_press_mm


def test_tpu_waits_before_ironing_also_with_settings_saved_before_the_wait():
    # TPU ironed within 6 to 7 min of its top layer came out rough (TPU Dome, 0.1.10)
    for fid in ("generic_tpu", "bambu_tpu_95a_hf", "bambu_tpu_90a"):
        assert engine.filament_option_defaults(fid)["iron_cool_min"] == 8
    assert engine.filament_option_defaults("bambu_pla_basic")["iron_cool_min"] == 0
    # settings saved by 0.1.10 (no iron_cool_min): the filament's starting value, not PLA's
    saved = {"filament": "bambu_tpu_95a_hf", "ironing": "smooth", "iron_speed_mm_s": 15.0, "iron_press_mm": 0.02}
    assert engine.Options.from_dict(saved).iron_cool_min == 8
    assert engine.Options.from_dict({**saved, "filament": "bambu_pla_basic"}).iron_cool_min == 0
    o = engine.Options.from_dict({**saved, "iron_cool_min": 0})  # turned off: stays off
    assert o.iron_cool_min == 0 and o.iron_speed_mm_s == 15
    assert engine.Options.from_dict({**saved, "iron_cool_min": 99}).iron_cool_min == 20


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_tpu_ramp_never_melts_faster_than_tpu_can(tmp_path, monkeypatch):
    # The ramp's high end has layers 1.4 x as thick as the slicer planned: at the slicer's speed
    # that pushes 1.4 x the plastic. PLA has room for it (21 mm3/s); TPU (3.2) does not.
    monkeypatch.setenv("ANYPLANAR_HOME", str(tmp_path / "home"))
    job = engine.Job.create(Path("data/models/ramp.3mf"))
    engine.analyze(job, engine.Options(filament="generic_tpu", auto_rotate=False))
    engine.prepare(job)
    app = bs.SlicerApp("prusa", [shutil.which("prusa-slicer")], "prusa-slicer")
    sliced = bs.slice_model(app, job.dir / "warped.3mf", job.dir, job.options, prepared=job.meta["prepared"])
    text, rep = engine.finish_text(job, sliced.read_text(encoding="utf-8"))
    assert rep["check"]["ok"]
    area = math.pi * 0.875 ** 2
    # F is the speed along the whole move, Z included, so the plastic per second is per 3D mm
    rates = [m.e * area / m.length * m.f / 60.0 for ln in G.parse(text) if (m := ln.move) is not None
             and m.e > 0 and m.xy_length > 0.5 and m.layer >= 1]
    assert max(rates) <= 3.2 * 1.001
    assert sorted(rates)[int(0.9 * len(rates))] > 2.0  # and it isn't crawling everywhere


def test_polished_edges_stay_under_the_melt_limit_as_printed():
    # Edge polish (ZAA) moves the nozzle up and down within the top layer. The printer starts
    # every move where the last one ended, so polishing must not leave a move's start somewhere
    # else: the flow limit measures each move from its start, and a start left 0.1 mm up made it
    # measure a longer move than the printer makes (the ring in Generic TPU: 3.63 of 3.2 mm³/s).
    from anyplanar.geometry.heightfield import Grid, HeightField
    from anyplanar.planning.feed import limit_program
    from anyplanar.toolpath.zaa import apply_zaa

    cap = 3.2
    g = Grid(0, 0, 0.01, 2200, 200)
    X, _ = g.centers()
    surf = HeightField(g, 1.0 + 0.1 * np.cos(2 * np.pi * (X - 10.0) / 0.4))  # in and out of reach
    e_per_mm = 2 * cap / 50.0 / (math.pi * 0.875 ** 2)  # twice the limit at the slicer's 50 mm/s
    src = ["G90", "M83", "; FEATURE: Top surface", "G1 X10 Y1 Z1.0 F18000"]
    for k in range(10):  # short runs, each after a feed change (not polished): a new start
        x0 = 10.0 + k * 1.0
        src += ["G1 F3000", f"G1 X{x0 + 0.15:.2f} Y1 E{0.15 * e_per_mm:.5f}", f"G1 X{x0 + 1.0:.2f} Y1 E{0.85 * e_per_mm:.5f}"]
    lines = apply_zaa(G.parse("\n".join(src) + "\n"), surf, layer_h=0.2, min_dz=0.0)
    lines = limit_program(G.rechain(lines), vz_max=20.0, max_vol_speed=cap)
    area = math.pi * 0.875 ** 2
    rates = [m.e * area / m.length * m.f / 60.0 for m in G.moves(G.parse(G.emit(lines)))
             if m.e > 0 and m.xy_length > 0.05]
    assert len(rates) > 40 and max(rates) <= cap * 1.01
