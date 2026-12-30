# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for FrameK (Windows, onedir, no vendor SDK bundled).

Build:   pyinstaller FrameK.spec --noconfirm
Output:  dist/FrameK/FrameK.exe  (portable folder; zip it to share)

Vendor camera SDKs (Daheng Galaxy SDK, Hikrobot MVS, GenTL producers *.cti)
are intentionally NOT bundled: they are installed on the acquisition PC and
found at runtime by the backends.  The bundled app still includes the open
source GenTL client stack (harvesters + genicam), Qt/PySide6, numpy, OpenCV
and pyqtgraph.
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve()

qfw_datas, qfw_binaries, qfw_hidden = collect_all("qfluentwidgets")
hidden = list(dict.fromkeys(qfw_hidden + ["harvesters", "genicam"] + collect_submodules("genicam")))
datas = list(qfw_datas)
binaries = list(qfw_binaries)

a = Analysis(
    ["main.py"],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter", "unittest", "pytest", "matplotlib", "scipy", "pandas",
        "PIL", "IPython", "PyQt5", "PyQt6", "notebook", "jupyter",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FrameK",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "icon.ico"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="FrameK",
)
