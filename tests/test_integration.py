"""Bambu Studio integration (profiles, command line, editable project) and the
post-processing hook. These run without Bambu Studio; they check what we hand to it."""

import json
import shutil
import zipfile
from pathlib import Path

import numpy as np
import pytest

from anyplanar import engine, postprocess
from anyplanar.io.meshio import load_mesh
from anyplanar.io import gcode as G
from anyplanar.integrations import bambu_studio as bs


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ANYPLANAR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ANYPLANAR_OUTPUT", str(tmp_path / "out"))
    return tmp_path


@pytest.fixture()
def prepared(home):
    job = engine.Job.create(Path("data/models/wave.3mf"))
    engine.analyze(job, engine.Options(auto_rotate=False))
    engine.prepare(job)
    return job


def test_profiles_keep_vendor_settings_and_apply_options(home):
    opts = engine.Options(infill_percent=25, supports=True)
    m, p, f = bs.write_profiles(home / "profiles", opts)
    proc = json.loads(p.read_text(encoding="utf-8"))
    assert proc["sparse_infill_density"] == "25%" and proc["enable_support"] == "1"
    assert int(proc["top_shell_layers"]) >= 4 and proc["top_shell_thickness"] == "0"
    # the solid top is exactly what anyplanar counted (the top skin the user chose), even when
    # that is fewer layers than the vendor profile has: no minimum thickness adds more
    _, p2, _ = bs.write_profiles(home / "p2", opts, {"top_shell_layers": 3})
    assert json.loads(p2.read_text(encoding="utf-8"))["top_shell_layers"] == "3"
    assert json.loads(m.read_text(encoding="utf-8"))["name"] and json.loads(f.read_text(encoding="utf-8"))["name"]


def test_flat_copy_is_a_normal_print_with_the_users_choices(home):
    """The flat copy to compare: the vendor profile, changed only where the user chose something,
    never by the settings the squashed slice needs (arc fitting off, plain lifts...)."""
    vendor = bs._vendor("process")
    flat = bs.flat_overrides(engine.Options(infill_percent=25, supports=True))
    assert flat["sparse_infill_density"] == "25%" and flat["enable_support"] == "1"
    assert flat["ironing_type"] == "no ironing"
    assert bs.flat_overrides(engine.Options(ironing="smooth"))["ironing_type"] == "top"
    assert bs.flat_overrides(engine.Options(filament="generic_tpu"))["sparse_infill_pattern"] == "gyroid"
    # a top as thick as the smooth print's skin, in flat layers, thinner than the vendor's too
    assert bs.flat_overrides(engine.Options(), {"top_shell_layers": 3})["top_shell_layers"] == "3"
    assert bs.flat_overrides(engine.Options(), {"top_shell_layers": 3})["top_shell_thickness"] == "0"
    assert bs.flat_overrides(engine.Options(), {"top_shell_layers": 12})["top_shell_layers"] == "12"
    _, proc, _ = bs.write_profiles(home / "flat", engine.Options(), flat=True)
    proc = json.loads(proc.read_text(encoding="utf-8"))
    squashed_only = set(bs.process_overrides(engine.Options())) - set(flat)
    assert "enable_arc_fitting" in squashed_only
    for k in squashed_only:
        assert proc.get(k) == vendor.get(k), k


def test_flat_copy_model_sits_where_the_smooth_print_does(home):
    job = engine.Job.create(Path("data/models/ramp.3mf"))
    engine.analyze(job, engine.Options(top_skin_mm=1.2))
    model, settings = engine.flat_model(job)
    assert settings == {"top_shell_layers": 6}  # 1.2 mm in 0.2 mm layers
    flat = load_mesh(model.read_bytes(), model.name)
    placed = job.placed_mesh()
    assert np.allclose(flat.bounds, placed.bounds, atol=1e-4)
    key = engine.flat_key(job)
    job.meta["options"]["infill_percent"] = 40
    assert engine.flat_key(job) != key  # an older flat copy no longer matches


def test_bambu_slice_command(home):
    app = bs.SlicerApp("bambu", ["bambu-studio"], "bambu-studio")
    profiles = bs.write_profiles(home / "profiles", engine.Options())
    cmd, out = bs.slice_command(app, home / "warped.3mf", home / "slice", profiles, "Cool Plate")
    assert cmd[:3] == ["bambu-studio", "--slice", "1"]
    assert "--arrange" in cmd and cmd[cmd.index("--arrange") + 1] == "0"  # never move the part
    assert cmd[cmd.index("--orient") + 1] == "0"
    assert cmd[cmd.index("--curr-bed-type") + 1] == "Cool Plate"
    assert cmd[-1].endswith("warped.3mf") and out.name == "sliced.gcode.3mf"
    # Bambu Studio turns option names into flags by replacing "_" with "-" and rejects anything
    # else with "Invalid option" (src/libslic3r/Config.cpp: cli_args, read_cli)
    flags = {c.split("=")[0] for c in cmd if c.startswith("--")}
    known = {"--" + k.replace("_", "-") for k in ("slice", "arrange", "orient", "load_settings", "load_filaments",
                                                     "curr_bed_type", "min_save", "outputdir", "export_3mf")}
    assert flags <= known, flags - known
    # min_save is an on/off option: it takes no value, so the next word must be another flag
    assert cmd[cmd.index("--min-save") + 1].startswith("--")


def test_stand_in_slicer_gets_supports_and_infill(home):
    """PrusaSlicer, standing in for Bambu Studio in tests, gets the Supports switch and the infill
    as flags (Bambu Studio reads them from the profile files)."""
    app = bs.SlicerApp("prusa", ["prusa-slicer"], "prusa-slicer")
    profiles = bs.write_profiles(home / "profiles", engine.Options())
    cmd, _ = bs.slice_command(app, home / "m.3mf", home, profiles, "Cool Plate", supports=True, infill_percent=10)
    assert "--support-material" in cmd and cmd[cmd.index("--fill-density") + 1] == "10%"
    cmd, _ = bs.slice_command(app, home / "m.3mf", home, profiles, "Cool Plate")
    assert "--support-material" not in cmd


def test_plate_names_are_bambu_bed_types():
    # s_keys_map_BedType in Bambu Studio's src/libslic3r/PrintConfig.cpp
    bambu = {"Cool Plate", "Engineering Plate", "High Temp Plate", "Textured PEI Plate", "Supertack Plate",
             "3D Effect Plate"}
    assert set(engine.PLATE_TYPES) <= bambu


def test_slice_failure_message_is_short_and_says_why():
    log = """Invalid option --curr_bed_type
Usage: bambu-studio [ OPTIONS ] [ file.3mf/file.stl ... ]
 --no-check          Do not run any validity checks, such as gcode path conflicts check.
 --slice option      Slice the plates: 0-all plates, i-plate i, others-invalid
Print settings priorites:
\t1) setting values from the command line (highest priority)
setup params error
"""
    msg = bs.describe_failure("Bambu Studio", 4294967294, log)  # -2 as Windows reports it
    assert "didn't accept the options" in msg and "Invalid option --curr_bed_type" in msg
    assert "(code -2)" in msg and "--no-check" not in msg and "priorites" not in msg
    # result.json's reason wins; unknown codes fall back to the end of the log
    assert "Model is empty" in bs.describe_failure("Bambu Studio", -100, "", "Model is empty")
    assert "boom" in bs.describe_failure("Bambu Studio", 7, "line 1\nboom")


def test_hook_command_points_at_the_job(home):
    cmd = bs.hook_command(home / "jobs" / "x")
    assert "anyplanar.postprocess" in cmd and '--job "' in cmd and str(home / "jobs" / "x") in cmd


def test_editable_project_has_bambu_structure(prepared, home):
    out = bs.make_project(prepared, home / "proj.3mf")
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        assert {"3D/3dmodel.model", "Metadata/project_settings.config", "Metadata/model_settings.config"} <= names
        model = z.read("3D/3dmodel.model").decode()
        assert 'name="Application">BambuStudio-' in model
        cfg = json.loads(z.read("Metadata/project_settings.config"))
    assert cfg["post_process"] == [bs.hook_command(prepared.dir)]
    assert cfg["printer_settings_id"] and cfg["filament_settings_id"]


def test_postprocess_leaves_unrelated_gcode_alone(home):
    g = home / "other.gcode"
    text = "; other print\nG28\nG1 X10 Y10 Z0.2 F3000\nG1 X20 Y10 E1\n"
    g.write_text(text, encoding="utf-8")
    assert postprocess.main([str(g)]) == 0
    assert g.read_text(encoding="utf-8") == text


def test_postprocess_reports_a_missing_job(home, capsys):
    g = home / "x.gcode"
    g.write_text("G28\n", encoding="utf-8")
    assert postprocess.main(["--job", str(home / "nope"), str(g)]) == 1
    assert "anyplanar:" in capsys.readouterr().err
    assert g.read_text(encoding="utf-8") == "G28\n"


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_postprocess_smooths_matching_gcode_in_place(prepared, home):
    app = next(a for a in bs.find_slicers(include_prusa=True) if a.kind == "prusa")
    sliced = bs.slice_model(app, prepared.dir / "warped.3mf", prepared.dir, prepared.options)
    g = home / "hook.gcode"
    shutil.copy(sliced, g)
    before = g.read_text(encoding="utf-8")
    assert postprocess.main([str(g)]) == 0  # found by footprint, no --job needed
    after = g.read_text(encoding="utf-8")
    assert after != before and engine.Job.open(prepared.id).meta["status"] == "done"


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_bambu_machine_moves_are_left_alone(prepared, home):
    # Bambu Studio's P1S G-code wipes the nozzle on the steel strip behind the plate (arcs at
    # Y~260, Z-1.01) and parks at X-13 for the timelapse on every layer. Those are the printer's
    # own moves: they must come out unchanged and must not fail the safety check (they did, on
    # the first run with a real Bambu Studio).
    app = bs.SlicerApp("prusa", [shutil.which("prusa-slicer")], "prusa-slicer")
    sliced = bs.slice_model(app, prepared.dir / "warped.3mf", prepared.dir, prepared.options)
    wipe = ["G0 X128 Y261 Z-1.5 F20000", "G0 X125 Y259.5 Z-1.01", "G2 I0.5 J0 F300", "G2 I0.5 J0 F3000",
            "G0 Z5 F1200"]
    out, layers, z, x, y, zs = [], 0, None, 0.0, 0.0, set()
    for ln in sliced.read_text(encoding="utf-8").splitlines():
        if ln.startswith(";LAYER_CHANGE") and not layers:
            out += wipe
        out.append(ln)
        words = dict((w[0], w[1:]) for w in ln.split(";")[0].split()[1:] if w[:1] in "XY")
        if ln.startswith(("G0 ", "G1 ")):
            x, y = float(words.get("X", x)), float(words.get("Y", y))
        if ln.startswith(";Z:"):
            z = float(ln[3:])
        if ln.startswith(";HEIGHT:"):
            layers += 1  # Bambu's timelapse: spiral to the layer height, park off the plate, come back
            zs.add(round(z, 2))
            out += [f"G2 Z{z:.2f} I0.86 J0.86 P1 F20000", "G1 X0 Y128 F18000", "G1 X-13.0 F3000",
                    "M400 P300", "G1 X0 F18000", f"G1 X{x:.3f} Y{y:.3f} F18000"]
    text, report = engine.finish_text(prepared, "\n".join(out) + "\n")
    assert report["check"]["ok"], report["check"]["problems"]
    assert report["bent_moves"] > 1000
    lines = text.splitlines()
    for w in wipe:
        assert w in lines  # written back exactly as the slicer wrote it
    # the park position keeps the slicer's height: written back as is, or (when the move starts on
    # the plate and is bent there) re-written with the slicer's Z at X-13
    parks = [ln for ln in lines if ln.startswith("G1 X-13")]
    assert len(parks) == layers
    for ln in parks:
        z_word = [w for w in ln.split() if w.startswith("Z")]
        assert not z_word or round(float(z_word[0][1:]), 2) in zs, ln


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_finish_creates_the_output_folder(prepared, home):
    app = bs.SlicerApp("prusa", [shutil.which("prusa-slicer")], "prusa-slicer")
    sliced = bs.slice_model(app, prepared.dir / "warped.3mf", prepared.dir, prepared.options)
    out = engine.finish(prepared, sliced, home / "new" / "folder")
    assert out.exists() and out.parent == home / "new" / "folder"


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_bambu_end_of_print_lift_follows_the_curved_top(home):
    # After the last line Bambu Studio wipes, retracts and spiral-lifts (G3 Z... P1) before its
    # end G-code. That tail must be bent with the print, not left at squashed heights: left
    # alone, the spiral started half a millimetre inside the finished dome (first real run).
    job = engine.Job.create(Path("data/models/dome.3mf"))
    engine.analyze(job, engine.Options())
    engine.prepare(job)
    app = bs.SlicerApp("prusa", [shutil.which("prusa-slicer")], "prusa-slicer")
    src = bs.slice_model(app, job.dir / "warped.3mf", job.dir, job.options).read_text(encoding="utf-8").splitlines()
    last = max(i for i, ln in enumerate(src) if ln.startswith("G1 X") and " E" in ln and " E-" not in ln)
    x, y = (float(w[1:]) for w in src[last].split()[1:3])
    z = max(float(ln[3:]) for ln in src[:last] if ln.startswith(";Z:"))
    tail = ["; WIPE_START", "G1 F12000", f"G1 X{x - 0.4:.3f} Y{y:.3f} E-.2", f"G1 X{x - 0.8:.3f} Y{y:.3f} E-.2",
            "; WIPE_END", "G1 E-.04 F1800", "G17", f"G3 Z{z + 0.4:.3f} I1.217 J0 P1 F30000", "M106 S0",
            "; FEATURE: Custom", "; MACHINE_END_GCODE_START", f"G1 Z{z + 0.5:.3f} F900", "G1 X65 Y245 F12000"]
    text, report = engine.finish_text(job, "\n".join(src[:last + 1] + tail + src[last + 1:]) + "\n")
    assert report["check"]["ok"], report["check"]["problems"]
    moves = [ln.move for ln in G.parse(text) if ln.move is not None]
    k = max(i for i, m in enumerate(moves) if m.e > 0 and m.xy_length > 0)
    lift = [m for m in moves[k + 1:] if m.z1 != m.z0]
    assert lift
    # nothing goes down into the part: the wipe and the lift stay on or above the finished top
    # (which curves everywhere on the dome: its middle is printed last, in a second pass)
    top = engine.shift_field(job.field(), *report["offset_mm"])
    for m in moves[k + 1:]:
        t = np.linspace(0.0, 1.0, 6)
        x, y, z = m.x0 + (m.x1 - m.x0) * t, m.y0 + (m.y1 - m.y0) * t, m.z0 + (m.z1 - m.z0) * t
        assert np.all(z >= top.top_at(x, y) - 0.05), m
