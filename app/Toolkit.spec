# PyInstaller build recipe for Toolkit - used by setup/install.ps1 and the Release GitHub Action
# -*- mode: python ; coding: utf-8 -*-

excluded = [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DExtras", "PySide6.Qt3DInput",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtQuick3D",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtDesigner", "PySide6.QtBluetooth",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtLocation", "PySide6.QtPositioning",
    "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtRemoteObjects", "PySide6.QtScxml",
    "PySide6.QtTextToSpeech", "PySide6.QtWebSockets", "PySide6.QtHttpServer",
    "tkinter", "unittest", "pydoc",
]

# the Background Remover's AI model is built into the app (the build sets TOOLKIT_MODEL) - never downloaded
import os
_model = os.environ.get("TOOLKIT_MODEL", "")
_datas = [("assets", "assets"), ("version.json", ".")]
if _model and os.path.exists(_model):
    _datas.append((_model, "assets/models"))

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=_datas,
    hiddenimports=["PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "pillow_heif", "segno", "segno.helpers", "PIL.Image",
                   "PIL.ImageOps", "PIL.ImageFilter", "PIL.ImageDraw", "PIL.ImageFont",
                   "PIL.ImageColor", "numpy", "onnxruntime"],
    excludes=excluded,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Toolkit",
    console=False,
    icon="assets/icon.ico",
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Toolkit")
