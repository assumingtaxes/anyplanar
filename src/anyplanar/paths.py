"""Where anyplanar finds its bundled data and keeps its working files.

Works the same from a source checkout, a pip install and a PyInstaller-frozen app:

* data:    $ANYPLANAR_DATA, else <frozen bundle>/data, else <repo>/data, else <package>/_data
* jobs:    $ANYPLANAR_HOME/jobs, else the platform's per-user app-data folder
* outputs: $ANYPLANAR_OUTPUT, else ~/Documents/anyplanar (falls back to ~/anyplanar)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "anyplanar"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def data_dir() -> Path:
    env = os.environ.get("ANYPLANAR_DATA")
    candidates = [Path(env)] if env else []
    if is_frozen():
        candidates.append(Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "data")
    here = Path(__file__).resolve()
    candidates += [here.parents[2] / "data", here.parent / "_data"]
    for c in candidates:
        if (c / "printers").is_dir():
            return c
    raise FileNotFoundError("anyplanar data folder not found (set ANYPLANAR_DATA)")


def web_dir() -> Path:
    if is_frozen():
        p = Path(getattr(sys, "_MEIPASS", "")) / "anyplanar" / "app" / "web"
        if p.is_dir():
            return p
    return Path(__file__).resolve().parent / "app" / "web"


def app_home() -> Path:
    env = os.environ.get("ANYPLANAR_HOME")
    if env:
        base = Path(env)
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def jobs_dir() -> Path:
    p = app_home() / "jobs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def output_dir() -> Path:
    env = os.environ.get("ANYPLANAR_OUTPUT")
    if env:
        p = Path(env)
    else:
        docs = Path.home() / "Documents"
        p = (docs if docs.is_dir() else Path.home()) / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def settings_file() -> Path:
    return app_home() / "settings.json"
