"""Load any common mesh export (3MF, STL binary/ASCII, OBJ) into an indexed :class:`Mesh`.

Fusion 360 exports 3MF (preferred: units + exact placement), STL and OBJ. STL/OBJ carry no
units; they are assumed to be millimetres and :func:`unit_warning` flags implausible sizes.
Vertices are welded (STL stores every triangle separately) because mesh refinement needs a
connected mesh.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path

import numpy as np

from .threemf import Mesh, load_3mf

SUPPORTED = (".3mf", ".stl", ".obj")


def weld(vertices: np.ndarray, faces: np.ndarray, tol: float = 1e-5, name: str = "") -> Mesh:
    q = np.round(np.asarray(vertices, float) / tol).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    v = np.asarray(vertices, float)[first]
    f = inv.reshape(-1)[np.asarray(faces, np.int64)]
    keep = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 2] != f[:, 0])
    return Mesh(v, f[keep], name=name)


def _load_stl(data: bytes, name: str) -> Mesh:
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        if 84 + 50 * n == len(data):
            rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]),
                                count=n, offset=84)
            tri = rec["v"].astype(float).reshape(-1, 3)
            return weld(tri, np.arange(len(tri)).reshape(-1, 3), name=name)
    text = data.decode("utf-8", errors="replace")
    nums = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", text)
    if not nums:
        raise ValueError("not a valid STL file")
    tri = np.array(nums, float)
    tri = tri[: len(tri) // 3 * 3]
    return weld(tri, np.arange(len(tri)).reshape(-1, 3), name=name)


def _load_obj(data: bytes, name: str) -> Mesh:
    verts, faces = [], []
    for line in data.decode("utf-8", errors="replace").splitlines():
        if line.startswith("v "):
            verts.append([float(t) for t in line.split()[1:4]])
        elif line.startswith("f "):
            idx = []
            for tok in line.split()[1:]:
                i = int(tok.split("/")[0])
                idx.append(i - 1 if i > 0 else len(verts) + i)
            for k in range(1, len(idx) - 1):  # fan-triangulate polygons
                faces.append([idx[0], idx[k], idx[k + 1]])
    if not faces:
        raise ValueError("OBJ file has no faces")
    return weld(np.array(verts, float), np.array(faces, np.int64), name=name)


def load_mesh(source: str | Path | bytes, filename: str | None = None) -> Mesh:
    """Load a mesh from a path or raw bytes; ``filename`` gives the type when passing bytes."""
    if isinstance(source, (str, Path)):
        filename = filename or str(source)
        data = Path(source).read_bytes()
    else:
        data = source
    if not filename:
        raise ValueError("filename (for the file type) is required when loading from bytes")
    ext = Path(filename).suffix.lower()
    name = Path(filename).stem
    if ext == ".3mf":
        m = load_3mf(data, merge=True)
        if len(m.faces) == 0:
            raise ValueError("this 3MF contains no printable objects")
        return weld(m.vertices, m.faces, name=name)
    if ext == ".stl":
        return _load_stl(data, name)
    if ext == ".obj":
        return _load_obj(data, name)
    raise ValueError(f"unsupported file type {ext!r} (use {', '.join(SUPPORTED)})")


def unit_warning(mesh: Mesh) -> str | None:
    size = mesh.bounds[1] - mesh.bounds[0]
    if size.max() < 3:
        return ("This model is tiny (under 3 mm). If it was exported in centimetres or inches, "
                "re-export it in millimetres, or set its Size to 1000 % (centimetres) or 2540 % (inches).")
    if size[:2].max() > 256 or size[2] > 250:
        return "This model is bigger than the P1S build plate (256 × 256 × 250 mm)."
    return None
