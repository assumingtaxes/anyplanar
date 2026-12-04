"""Start anyplanar: a desktop window if pywebview is installed (the packaged app always has it),
otherwise a tab in the default web browser.

    anyplanar-app                 open the app
    anyplanar-app --browser       use the web browser even if a window is possible
    anyplanar-app --postprocess [--job <folder>] <gcode>
                                  Bambu Studio's post-processing hook (see anyplanar.postprocess)
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .. import engine
from .server import make_server, output_dir


class DesktopApi:
    """Native dialogs for the page (window.pywebview.api.*)."""

    def __init__(self):
        self.window = None

    def _dialog(self, kind, **kw):
        import webview

        kinds = {"open": getattr(webview, "OPEN_DIALOG", 10), "folder": getattr(webview, "FOLDER_DIALOG", 20),
                 "save": getattr(webview, "SAVE_DIALOG", 30)}
        try:  # pywebview >= 5
            kinds = {"open": webview.FileDialog.OPEN, "folder": webview.FileDialog.FOLDER, "save": webview.FileDialog.SAVE}
        except AttributeError:
            pass
        r = self.window.create_file_dialog(kinds[kind], **kw)
        if not r:
            return None
        return r if isinstance(r, str) else r[0]

    def pick_slicer(self):
        if sys.platform == "darwin":
            return self._dialog("open", directory="/Applications", file_types=("Applications (*.app)", "All files (*.*)"))
        if sys.platform == "win32":
            return self._dialog("open", directory=os.environ.get("ProgramFiles", "C:\\"),
                                file_types=("Programs (*.exe)", "All files (*.*)"))
        return self._dialog("open", directory=str(Path.home()))

    def pick_folder(self):
        return self._dialog("folder", directory=str(output_dir()))

    def save_file(self, job_id: str, kind: str):
        import shutil

        from .server import result_path

        job = engine.Job.open(job_id)
        if kind == "warped":
            src, name = job.dir / "warped.3mf", f"{job.name}_for_slicing.3mf"
        else:
            src = result_path(job)
            name = src.name if src.parent != job.dir else f"{job.name}_smooth{''.join(src.suffixes)}"
        dest = self._dialog("save", directory=str(output_dir()), save_filename=name)
        if not dest:
            return None
        shutil.copy2(src, dest)
        return dest


def _ensure_streams() -> None:
    """A windowed build has no console: send prints and tracebacks to a log file instead."""
    if sys.stdout is None or sys.stderr is None:
        from .. import paths

        log = open(paths.app_home() / "app.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


def _serve(port: int):
    srv, app = make_server(port)
    threading.Thread(target=srv.serve_forever, daemon=True, name="http").start()
    return srv, app, f"http://127.0.0.1:{app.port}/"


def run_window(url: str) -> bool:
    try:
        import webview
    except ImportError:
        return False
    api = DesktopApi()
    try:
        if hasattr(webview, "settings"):
            webview.settings["ALLOW_DOWNLOADS"] = True
        win = webview.create_window("anyplanar", url, width=1320, height=860, min_size=(960, 640), js_api=api,
                                    background_color="#F3F4F6")
        api.window = win
        webview.start()
        return True
    except Exception as e:  # noqa: BLE001 - e.g. no GUI backend on this Linux box
        print(f"anyplanar: couldn't open a window ({e}); using the web browser instead.", file=sys.stderr)
        return False


def run_browser(url: str, app, open_browser: bool = True, idle_exit: float = 45.0) -> None:
    print(f"anyplanar is running at {url}\nClose the browser tab (or press Ctrl+C here) to stop it.", flush=True)
    started = time.time()
    if open_browser:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(2)
            connected = app.last_seen > started
            idle = time.time() - app.last_seen
            if app.busy():
                continue
            if connected and idle > idle_exit:
                break  # the tab was closed
            if not connected and time.time() - started > 600:
                break  # nobody ever opened it
    except KeyboardInterrupt:
        pass


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--postprocess":
        from ..postprocess import main as postprocess

        return postprocess(argv[1:])
    _ensure_streams()
    ap = argparse.ArgumentParser(prog="anyplanar-app", description="Open the anyplanar app.")
    ap.add_argument("--browser", action="store_true", help="open in the web browser instead of a window")
    ap.add_argument("--no-open", action="store_true", help="don't open anything, just serve (for testing)")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("model", nargs="?", help="a 3MF / STL / OBJ to open straight away")
    a = ap.parse_args(argv)
    if not a.browser and not a.no_open:
        os.environ["ANYPLANAR_DESKTOP"] = "1"
    srv, app, url = _serve(a.port)
    if a.model:
        try:
            job = engine.Job.create(Path(a.model))
            url += f"#job={job.id}"
        except (engine.EngineError, OSError) as e:
            print(f"anyplanar: {e}", file=sys.stderr)
    try:
        if a.browser or a.no_open or not run_window(url):
            os.environ.pop("ANYPLANAR_DESKTOP", None)
            run_browser(url, app, open_browser=not a.no_open, idle_exit=1e9 if a.no_open else 45.0)
    finally:
        srv.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
