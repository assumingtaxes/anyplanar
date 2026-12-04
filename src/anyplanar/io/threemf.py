"""Minimal, dependency-free 3MF reader/writer (core spec + production-extension paths).

Why our own reader: Fusion 360, Bambu Studio and OrcaSlicer all write 3MF, but with
different layouts:

* Fusion 360 / most CAD: one ``3D/3dmodel.model`` with ``<object><mesh>`` and a ``<build>``.
* Bambu Studio / OrcaSlicer projects: ``3D/3dmodel.model`` holds ``<components>`` that point
  (via the production extension ``p:path``) to ``3D/Objects/object_N.model`` files.

We only need triangle geometry in printer millimetres, with every build/component transform
applied, so this reader flattens everything to one ``(vertices, faces)`` pair per build item.

3MF transform convention: ``transform="m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32"``;
points are row vectors, ``p' = [x y z 1] @ M`` with ``M`` the 4x3 matrix above.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
PROD_NS = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
MODEL_REL_TYPE = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"

UNIT_TO_MM = {
    "micron": 1e-3,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}


@dataclass
class Mesh:
    """Indexed triangle mesh in millimetres."""

    vertices: np.ndarray  # (N, 3) float64
    faces: np.ndarray  # (M, 3) int64
    name: str = ""
    meta: dict = field(default_factory=dict)

    @property
    def bounds(self) -> np.ndarray:
        return np.array([self.vertices.min(axis=0), self.vertices.max(axis=0)])

    def triangles(self) -> np.ndarray:
        """(M, 3, 3) array of triangle corner coordinates."""
        return self.vertices[self.faces]

    def face_normals(self) -> np.ndarray:
        tri = self.triangles()
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        norm = np.linalg.norm(n, axis=1, keepdims=True)
        norm[norm == 0] = 1.0
        return n / norm

    def transformed(self, m4: np.ndarray) -> "Mesh":
        """Apply a 4x4 column-vector transform (p' = M @ [p,1])."""
        v = np.c_[self.vertices, np.ones(len(self.vertices))] @ m4.T
        return Mesh(v[:, :3].copy(), self.faces.copy(), self.name, dict(self.meta))

    @staticmethod
    def concatenate(meshes: list["Mesh"], name: str = "") -> "Mesh":
        if not meshes:
            return Mesh(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), name)
        verts, faces, off = [], [], 0
        for m in meshes:
            verts.append(m.vertices)
            faces.append(m.faces + off)
            off += len(m.vertices)
        return Mesh(np.vstack(verts), np.vstack(faces), name)


def _parse_transform(s: str | None) -> np.ndarray:
    """3MF 12-number row-vector transform -> 4x4 column-vector matrix."""
    if not s:
        return np.eye(4)
    vals = [float(x) for x in s.split()]
    if len(vals) != 12:
        raise ValueError(f"bad 3MF transform: {s!r}")
    m43 = np.array(vals).reshape(4, 3)  # rows: m0*, m1*, m2*, m3* (translation)
    out = np.eye(4)
    out[:3, :3] = m43[:3, :].T
    out[:3, 3] = m43[3, :]
    return out


def _format_transform(m4: np.ndarray) -> str:
    m43 = np.vstack([m4[:3, :3].T, m4[:3, 3]])
    return " ".join(f"{v:.9g}" for v in m43.ravel())


def _find_root_model(zf: zipfile.ZipFile) -> str:
    try:
        rels = ET.fromstring(zf.read("_rels/.rels"))
        for rel in rels.findall(f"{{{REL_NS}}}Relationship"):
            if rel.get("Type") == MODEL_REL_TYPE:
                return rel.get("Target").lstrip("/")
    except KeyError:
        pass
    return "3D/3dmodel.model"


class _ModelFile:
    """One parsed .model part: objects by id, unit scale."""

    def __init__(self, path: str, xml_bytes: bytes):
        self.path = path
        self.root = ET.fromstring(xml_bytes)
        self.scale = UNIT_TO_MM.get(self.root.get("unit", "millimeter"), 1.0)
        self.objects: dict[str, ET.Element] = {}
        res = self.root.find(f"{{{CORE_NS}}}resources")
        if res is not None:
            for obj in res.findall(f"{{{CORE_NS}}}object"):
                self.objects[obj.get("id")] = obj


class ThreeMFReader:
    def __init__(self, source: str | Path | bytes):
        if isinstance(source, (bytes, bytearray)):
            self._zf = zipfile.ZipFile(io.BytesIO(source))
        else:
            self._zf = zipfile.ZipFile(source)
        self._models: dict[str, _ModelFile] = {}
        self.root_path = _find_root_model(self._zf)

    def _model(self, path: str) -> _ModelFile:
        path = path.lstrip("/")
        if path not in self._models:
            self._models[path] = _ModelFile(path, self._zf.read(path))
        return self._models[path]

    def _object_mesh(self, model: _ModelFile, obj_id: str, depth: int = 0) -> Mesh:
        if depth > 32:
            raise ValueError("3MF component recursion too deep")
        obj = model.objects[obj_id]
        parts: list[Mesh] = []
        mesh_el = obj.find(f"{{{CORE_NS}}}mesh")
        if mesh_el is not None:
            vs = mesh_el.find(f"{{{CORE_NS}}}vertices")
            ts = mesh_el.find(f"{{{CORE_NS}}}triangles")
            v = np.array(
                [(float(e.get("x")), float(e.get("y")), float(e.get("z"))) for e in vs],
                dtype=np.float64,
            ).reshape(-1, 3)
            f = np.array(
                [(int(e.get("v1")), int(e.get("v2")), int(e.get("v3"))) for e in ts],
                dtype=np.int64,
            ).reshape(-1, 3)
            parts.append(Mesh(v * model.scale, f, obj.get("name", "")))
        comps = obj.find(f"{{{CORE_NS}}}components")
        if comps is not None:
            for c in comps.findall(f"{{{CORE_NS}}}component"):
                sub_path = c.get(f"{{{PROD_NS}}}path")
                sub_model = self._model(sub_path) if sub_path else model
                sub = self._object_mesh(sub_model, c.get("objectid"), depth + 1)
                t = _parse_transform(c.get("transform"))
                t[:3, 3] *= model.scale
                parts.append(sub.transformed(t))
        return Mesh.concatenate(parts, obj.get("name", ""))

    def build_items(self) -> list[Mesh]:
        """One mesh per <build><item>, transforms applied, in mm."""
        root = self._model(self.root_path)
        build = root.root.find(f"{{{CORE_NS}}}build")
        items: list[Mesh] = []
        if build is None:
            return items
        for it in build.findall(f"{{{CORE_NS}}}item"):
            sub_path = it.get(f"{{{PROD_NS}}}path")
            model = self._model(sub_path) if sub_path else root
            mesh = self._object_mesh(model, it.get("objectid"))
            t = _parse_transform(it.get("transform"))
            t[:3, 3] *= root.scale
            items.append(mesh.transformed(t))
        return items

    def close(self) -> None:
        self._zf.close()


def load_3mf(path: str | Path | bytes, merge: bool = True) -> Mesh | list[Mesh]:
    """Load a 3MF file. ``merge=True`` returns one Mesh of all build items."""
    r = ThreeMFReader(path)
    try:
        items = r.build_items()
    finally:
        r.close()
    if merge:
        return Mesh.concatenate(items, name=Path(str(path)).stem if not isinstance(path, bytes) else "")
    return items


_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    "</Types>"
)
_RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    f'<Relationships xmlns="{REL_NS}">'
    f'<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="{MODEL_REL_TYPE}"/>'
    "</Relationships>"
)


def save_3mf(path: str | Path, meshes: Mesh | list[Mesh], transforms: list[np.ndarray] | None = None,
             metadata: dict | None = None, extra_files: dict | None = None) -> None:
    """Write a core-spec 3MF (like a CAD export). ``metadata`` adds model-level <metadata>
    entries (e.g. the ``Application`` tag Bambu Studio uses to recognise its projects) and
    ``extra_files`` adds archive members (e.g. ``Metadata/project_settings.config``)."""
    from xml.sax.saxutils import escape, quoteattr
    if isinstance(meshes, Mesh):
        meshes = [meshes]
    transforms = transforms or [np.eye(4)] * len(meshes)
    out = io.StringIO()
    out.write('<?xml version="1.0" encoding="UTF-8"?>\n')
    out.write(f'<model unit="millimeter" xml:lang="en-US" xmlns="{CORE_NS}">\n')
    for k, v in (metadata or {}).items():
        out.write(f'<metadata name={quoteattr(str(k))}>{escape(str(v))}</metadata>\n')
    out.write("<resources>\n")
    for i, m in enumerate(meshes, start=1):
        out.write(f'<object id="{i}" type="model" name={quoteattr(m.name or f"object_{i}")}><mesh><vertices>\n')
        out.writelines(f'<vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>\n' for x, y, z in m.vertices)
        out.write("</vertices><triangles>\n")
        out.writelines(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a, b, c in m.faces)
        out.write("</triangles></mesh></object>\n")
    out.write("</resources>\n<build>\n")
    for i, t in enumerate(transforms, start=1):
        out.write(f'<item objectid="{i}" transform="{_format_transform(t)}"/>\n')
    out.write("</build>\n</model>\n")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES)
        zf.writestr("_rels/.rels", _RELS)
        zf.writestr("3D/3dmodel.model", out.getvalue())
        for name, data in (extra_files or {}).items():
            zf.writestr(name, data)

