"""Start anyplanar: a desktop window if pywebview is installed (the packaged app always has it),
otherwise a tab in the default web browser.

    anyplanar-app                 open the app (or bring the open one forward)
    anyplanar-app model.3mf       open a model in it
    anyplanar-app --browser       use the web browser even if a window is possible
    anyplanar-app --postprocess [--job <folder>] <gcode>
                                  Bambu Studio's post-processing hook (see anyplanar.postprocess)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from .. import __version__, engine, paths
from .server import make_server, output_dir


class DesktopApi:
    """Native dialogs for the page (window.pywebview.api.*).

    pywebview exposes every public attribute of this object to the page, walking into attribute
    objects recursively from a background thread. Keep everything that isn't a dialog method
    private: a public reference to the window made it crawl the native Windows form, which could
    freeze the window and keep the process alive after it was closed.
    """

    def __init__(self):
        self._window = None

    def _dialog(self, kind, **kw):
        import webview

        kinds = {"open": getattr(webview, "OPEN_DIALOG", 10), "folder": getattr(webview, "FOLDER_DIALOG", 20),
                 "save": getattr(webview, "SAVE_DIALOG", 30)}
        try:  # pywebview >= 5
            kinds = {"open": webview.FileDialog.OPEN, "folder": webview.FileDialog.FOLDER, "save": webview.FileDialog.SAVE}
        except AttributeError:
            pass
        r = self._window.create_file_dialog(kinds[kind], **kw)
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

        from .server import download_name, result_path

        job = engine.Job.open(job_id)
        if kind == "warped":
            src, name = job.dir / "warped.3mf", f"{job.name}_for_slicing.3mf"
        else:
            kind = "flat" if kind == "flat" else "result"
            src = result_path(job, kind)
            name = download_name(job, src, kind)
        dest = self._dialog("save", directory=str(output_dir()), save_filename=name)
        if not dest:
            return None
        shutil.copy2(src, dest)
        return dest


# ----------------------------------------------------------------------------------------------
# one instance at a time: a second launch brings the open window forward
# ----------------------------------------------------------------------------------------------
def _instance_file() -> Path:
    return paths.app_home() / "instance.json"


def _local_opener():
    # never send loopback requests through a system or environment proxy
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _hand_over(model: str | None, timeout: float = 6.0) -> bool:
    """If anyplanar is already open and answering, ask it to come forward (opening `model`) and
    return True. A missing, stale or frozen instance returns False, and this launch starts normally."""
    try:
        info = json.loads(_instance_file().read_text(encoding="utf-8"))
        port, token, pid = int(info["port"]), str(info["token"]), int(info.get("pid") or 0)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if pid == os.getpid():
        return False
    if sys.platform == "win32" and pid:
        try:  # this launch has the right to take the foreground: pass it on to the open instance
            import ctypes

            ctypes.windll.user32.AllowSetForegroundWindow(pid)
        except (OSError, AttributeError):
            pass
    body = json.dumps({"model": str(Path(model).resolve()) if model else None}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/focus", data=body, method="POST",
                                 headers={"X-Anyplanar-Token": token, "Content-Type": "application/json"})
    try:
        with _local_opener().open(req, timeout=timeout) as r:
            return r.status == 200
    except (OSError, ValueError):
        return False


def _claim_instance(app) -> None:
    try:
        _instance_file().write_text(json.dumps({"pid": os.getpid(), "port": app.port, "token": app.token}),
                                    encoding="utf-8")
    except OSError:
        pass


def _release_instance() -> None:
    try:
        f = _instance_file()
        if json.loads(f.read_text(encoding="utf-8")).get("pid") == os.getpid():
            f.unlink()
    except (OSError, ValueError):
        pass


def _raise_own_windows_win32() -> bool:
    """Restore and bring forward this process's visible top-level windows (Windows only)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")  # own instance, so these argtypes don't affect anyone else
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    for name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    me, found = os.getpid(), []

    @enum_proc
    def each(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == me and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    ok = False
    for hwnd in found:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        ok = bool(user32.SetForegroundWindow(hwnd)) or ok
    return ok


# ----------------------------------------------------------------------------------------------
# start-up
# ----------------------------------------------------------------------------------------------
def _ensure_streams() -> None:
    """A windowed build has no console: send prints and tracebacks to a log file instead."""
    if sys.stdout is None or sys.stderr is None:
        log = open(paths.app_home() / "app.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
        print(f"\n--- anyplanar {__version__} started {time.strftime('%Y-%m-%d %H:%M:%S')} (pid {os.getpid()})",
              file=sys.stderr)


def _serve(port: int):
    srv, app = make_server(port)
    threading.Thread(target=srv.serve_forever, daemon=True, name="http").start()
    return srv, app, f"http://127.0.0.1:{app.port}/"


def _watch_startup(win, seconds: float = 45.0) -> None:
    """If the window hasn't finished loading after `seconds`, write every thread's stack to the log,
    so a frozen start can be diagnosed from app.log."""

    def check():
        if win.events.loaded.wait(seconds):
            return
        print(f"anyplanar: the window still hasn't finished loading after {seconds:.0f} s. "
              "Thread stacks follow.", file=sys.stderr, flush=True)
        try:
            import faulthandler

            faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
        except (AttributeError, OSError, ValueError, RuntimeError):
            pass

    threading.Thread(target=check, daemon=True, name="startup-watch").start()


def run_window(url: str, app=None) -> bool:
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
        api._window = win

        def focus(job_id: str | None) -> None:
            if job_id and re.fullmatch(r"[\w-]+", job_id):
                win.evaluate_js(f"location.hash = 'job={job_id}'")
            if sys.platform == "win32":
                try:
                    if _raise_own_windows_win32():
                        return
                except (OSError, AttributeError):
                    pass
            win.show()
            win.on_top = True  # lifts the window above others even where it may not take focus
            win.on_top = False

        if app is not None:
            app.on_focus = focus
        _watch_startup(win)
        webview.start()
        return True
    except Exception as e:  # noqa: BLE001 - e.g. no GUI backend on this Linux box
        print(f"anyplanar: couldn't open a window ({e}); using the web browser instead.", file=sys.stderr)
        return False


def run_browser(url: str, app, open_browser: bool = True, idle_exit: float = 45.0) -> None:
    print(f"anyplanar is running at {url}\nClose the browser tab (or press Ctrl+C here) to stop it.", flush=True)

    def focus(job_id: str | None) -> None:
        webbrowser.open(url + (f"#job={job_id}" if job_id else ""))

    app.on_focus = focus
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


def _exit_now(code: int = 0) -> None:
    """End the process once the window has closed. The web view and its .NET/Cocoa threads can
    otherwise keep it alive invisibly, which got in the way of the next launch."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.flush()
        except (AttributeError, OSError, ValueError):
            pass
    os._exit(code)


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
    if not a.no_open and _hand_over(a.model):
        return 0  # anyplanar was already open: it came forward instead
    if not a.browser and not a.no_open:
        os.environ["ANYPLANAR_DESKTOP"] = "1"
    srv, app, url = _serve(a.port)
    if not a.no_open:
        _claim_instance(app)
    if a.model:
        try:
            job = engine.Job.create(Path(a.model))
            url += f"#job={job.id}"
        except (engine.EngineError, OSError) as e:
            print(f"anyplanar: {e}", file=sys.stderr)
    windowed = False
    try:
        if not (a.browser or a.no_open):
            windowed = run_window(url, app)
        if not windowed:
            os.environ.pop("ANYPLANAR_DESKTOP", None)
            run_browser(url, app, open_browser=not a.no_open, idle_exit=1e9 if a.no_open else 45.0)
    finally:
        _release_instance()
        srv.shutdown()
    if windowed:
        _exit_now(0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
