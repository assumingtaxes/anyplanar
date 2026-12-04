# PyInstaller spec for the anyplanar desktop app:  pyinstaller packaging/anyplanar.spec
# Builds a folder app (Windows / Linux) or anyplanar.app (macOS). The same executable is the
# Bambu Studio post-processing hook (anyplanar --postprocess ...).
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parent
icon = root / "packaging" / "icon.png"

a = Analysis(
    [str(root / "packaging" / "app_main.py")],
    pathex=[str(root / "src")],
    datas=[(str(root / "data"), "data"),
           (str(root / "src" / "anyplanar" / "app" / "web"), "anyplanar/app/web")],
    hiddenimports=collect_submodules("anyplanar"),
    excludes=["matplotlib", "tkinter", "trimesh", "pytest", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="anyplanar",
    console=False,          # no terminal window; the hook writes its messages via _tell()
    icon=str(icon) if icon.exists() else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="anyplanar")
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="anyplanar.app",
        icon=str(icon) if icon.exists() else None,
        bundle_identifier="io.github.anyplanar",
        info_plist={"CFBundleShortVersionString": "0.1.0", "NSHighResolutionCapable": True,
                    "CFBundleDocumentTypes": [{"CFBundleTypeName": "3D model",
                                               "CFBundleTypeExtensions": ["3mf", "stl", "obj"],
                                               "CFBundleTypeRole": "Viewer"}]},
    )
