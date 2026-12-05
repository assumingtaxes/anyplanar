"""Bambu Studio integration (profiles, command line, editable project) and the
post-processing hook. These run without Bambu Studio; they check what we hand to it."""

import json
import shutil
import zipfile
from pathlib import Path

import pytest

from anyplanar import engine, postprocess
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
    proc = json.loads(p.read_text())
    assert proc["sparse_infill_density"] == "25%" and proc["enable_support"] == "1"
    assert int(proc["top_shell_layers"]) >= 4
    assert json.loads(m.read_text())["name"] and json.loads(f.read_text())["name"]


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
                                                     "curr_bed_type", "outputdir", "export_3mf")}
    assert flags <= known, flags - known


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
    g.write_text(text)
    assert postprocess.main([str(g)]) == 0
    assert g.read_text() == text


def test_postprocess_reports_a_missing_job(home, capsys):
    g = home / "x.gcode"
    g.write_text("G28\n")
    assert postprocess.main(["--job", str(home / "nope"), str(g)]) == 1
    assert "anyplanar:" in capsys.readouterr().err
    assert g.read_text() == "G28\n"


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="needs a slicer")
def test_postprocess_smooths_matching_gcode_in_place(prepared, home):
    app = next(a for a in bs.find_slicers(include_prusa=True) if a.kind == "prusa")
    sliced = bs.slice_model(app, prepared.dir / "warped.3mf", prepared.dir, prepared.options)
    g = home / "hook.gcode"
    shutil.copy(sliced, g)
    before = g.read_text()
    assert postprocess.main([str(g)]) == 0  # found by footprint, no --job needed
    after = g.read_text()
    assert after != before and engine.Job.open(prepared.id).meta["status"] == "done"
