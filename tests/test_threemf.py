import io
import zipfile

import numpy as np

from anyplanar import testmodels
from anyplanar.io.threemf import Mesh, load_3mf, save_3mf


def test_roundtrip(tmp_path):
    m = testmodels.dome(n=16)
    p = tmp_path / "dome.3mf"
    save_3mf(p, m)
    m2 = load_3mf(p)
    assert np.allclose(m.vertices, m2.vertices, atol=1e-5)
    assert (m.faces == m2.faces).all()


def test_build_transform_applied(tmp_path):
    m = testmodels.wave(n=8)
    t = np.eye(4)
    t[:3, 3] = [100, 50, 0]
    p = tmp_path / "w.3mf"
    save_3mf(p, m, [t])
    m2 = load_3mf(p)
    assert np.allclose(m2.vertices, m.vertices + [100, 50, 0], atol=1e-5)


def _cube():
    v = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], float)
    f = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                  [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    return v, f


def test_components_units_and_production_paths():
    """Bambu/Orca-style project: root model has components pointing into another part file."""
    v, f = _cube()
    core = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
    prod = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
    verts = "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in v)
    tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in f)
    obj = (f'<model unit="centimeter" xmlns="{core}"><resources><object id="1" type="model"><mesh>'
           f"<vertices>{verts}</vertices><triangles>{tris}</triangles></mesh></object></resources><build/></model>")
    root = (f'<model unit="centimeter" xmlns="{core}" xmlns:p="{prod}"><resources>'
            f'<object id="2" type="model"><components>'
            f'<component p:path="/3D/Objects/object_1.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 1 0 0"/>'
            f"</components></object></resources>"
            f'<build><item objectid="2" transform="1 0 0 0 1 0 0 0 1 0 2 0"/></build></model>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("3D/3dmodel.model", root)
        zf.writestr("3D/Objects/object_1.model", obj)
    m = load_3mf(buf.getvalue())
    # cm -> mm (x10), component shift +1 cm in x, item shift +2 cm in y
    assert np.allclose(m.bounds, [[10, 20, 0], [20, 30, 10]])


def test_mesh_is_closed():
    for name, fn in testmodels.ALL.items():
        m = fn()
        e = np.sort(np.r_[m.faces[:, [0, 1]], m.faces[:, [1, 2]], m.faces[:, [2, 0]]], axis=1)
        _, counts = np.unique(e, axis=0, return_counts=True)
        assert (counts == 2).all(), name
        tri = m.triangles()
        vol = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6
        assert vol > 0, name


def test_size_tags_for_file_names():
    from anyplanar import engine

    assert engine.scale_tag((100, 100, 100)) == ""
    assert engine.scale_tag((100, 100, 150)) == "_z150"
    assert engine.scale_tag((80, 100, 133.33)) == "_x80z133.3"
    assert engine.scale_tag((50, 50, 50)) == "_xyz50"
    m = engine.scale_mesh(testmodels.ramp(), (200, 100, 50))
    size = m.bounds[1] - m.bounds[0]
    r = testmodels.ramp()
    assert np.allclose(size, (r.bounds[1] - r.bounds[0]) * [2, 1, 0.5])
