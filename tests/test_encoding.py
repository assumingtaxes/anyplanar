"""Text files are read and written as UTF-8 everywhere.

Without ``encoding=`` Python uses the computer's own code page: on Windows that is usually
cp1252, which read the Generic TPU note's "mm³/s" as "mmÂ³/s" (0.1.13), and which can't write a
path with, say, Chinese characters in it at all."""

import ast
import json
from pathlib import Path

from anyplanar import engine

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("src", "packaging", "scripts", "tests")


def _default_encoding_calls(tree: ast.AST):
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        kw = {k.arg for k in n.keywords}
        f = n.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
        if "encoding" in kw:
            continue
        if name in ("read_text", "write_text") and isinstance(f, ast.Attribute):
            yield n.lineno, f"{name}()"
        elif name == "open" and isinstance(f, ast.Name):
            mode = n.args[1] if len(n.args) > 1 else next((k.value for k in n.keywords if k.arg == "mode"), None)
            if not (isinstance(mode, ast.Constant) and "b" in str(mode.value)):
                yield n.lineno, "open()"
        elif name in ("run", "Popen", "check_output") and ({"text", "universal_newlines"} & kw):
            yield n.lineno, f"{name}(text=True)"


def test_every_text_file_says_its_encoding():
    found = []
    for folder in FOLDERS:
        for p in sorted((ROOT / folder).rglob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"), str(p))
            found += [f"{p.relative_to(ROOT)}:{line}: {what}" for line, what in _default_encoding_calls(tree)]
    assert not found, "pass encoding=\"utf-8\" to:\n" + "\n".join(found)


def test_the_filament_notes_keep_their_symbols():
    folder = ROOT / "data" / "filaments"
    for p in folder.glob("*.json"):
        assert json.loads(p.read_bytes().decode("utf-8")) == engine.filaments()[p.stem]
    assert "3.2 mm³/s" in engine.filaments()["generic_tpu"]["help"]
