"""Check a built app: the hook leaves unrelated G-code alone, and the app server starts and can
analyse a sample.   python packaging/smoke_test.py <path to the anyplanar executable>"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


def get(url, token=None, data=None):
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET",
                                 headers={"X-Anyplanar-Token": token} if token else {})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def main(exe: str) -> int:
    tmp = Path(tempfile.mkdtemp())
    env = dict(os.environ, ANYPLANAR_HOME=str(tmp / "home"), ANYPLANAR_OUTPUT=str(tmp / "out"))
    g = tmp / "other.gcode"
    g.write_text("G28\nG1 X10 Y10 Z0.2 F3000\n", encoding="utf-8")
    r = subprocess.run([exe, "--postprocess", str(g)], env=env, timeout=300)
    assert r.returncode == 0 and g.read_text(encoding="utf-8") == "G28\nG1 X10 Y10 Z0.2 F3000\n", "hook pass-through failed"
    print("hook: ok")
    port = 8799
    p = subprocess.Popen([exe, "--no-open", "--port", str(port)], env=env)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(120):
            try:
                page = get(base + "/").decode()
                break
            except OSError:
                time.sleep(1)
        else:
            raise SystemExit("server did not start")
        token = re.search(r'name="anyplanar-token" content="([^"]+)"', page).group(1)
        assert b"three.module" in get(base + "/vendor/OrbitControls.js")
        st = json.loads(get(base + "/api/status", token))
        print("status:", st["version"], [s["id"] for s in st["samples"]])
        job = json.loads(get(base + "/api/samples/wave", token, b""))
        t = json.loads(get(base + f"/api/jobs/{job['id']}/analyze", token, b"{}"))
        while t["state"] == "running":
            time.sleep(0.5)
            t = json.loads(get(base + f"/api/tasks/{t['id']}", token))
        assert t["state"] == "done", t
        print("analyze:", t["result"]["analysis"]["headline"])
    finally:
        p.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
