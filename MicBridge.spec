# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ver_name = os.environ.get("MICBRIDGE_EXE_NAME", "MicBridge")
onedir_mode = os.environ.get("MICBRIDGE_ONEDIR", "0") == "1"

datas = [("src/web", "src/web")]
datas += collect_data_files("_sounddevice_data")

binaries = collect_dynamic_libs("_sounddevice_data")

hiddenimports = [
    "aiohttp",
    "cryptography",
    "sounddevice",
    "_sounddevice_data",
    "numpy",
    "qrcode",
    "PIL",
    "PyQt5.sip",
]

excludes = [
    "tkinter",
    "unittest",
    "pydoc",
    "doctest",
    "pdb",
    "PyQt5.QtWebEngine",
    "PyQt5.QtWebEngineCore",
    "PyQt5.QtWebEngineWidgets",
    "PyQt5.QtQml",
    "PyQt5.QtQuick",
    "PyQt5.QtQuickWidgets",
    "PyQt5.Qt3DCore",
    "PyQt5.Qt3DRender",
    "PyQt5.QtMultimedia",
    "PyQt5.QtMultimediaWidgets",
    "PyQt5.QtBluetooth",
    "PyQt5.QtDesigner",
    "PyQt5.QtHelp",
    "PyQt5.QtSql",
    "PyQt5.QtTest",
    "PyQt5.QtPrintSupport",
    "PyQt5.QtPositioning",
    "PyQt5.QtLocation",
    "PyQt5.QtSensors",
    "PyQt5.QtSerialPort",
    "PyQt5.QtNfc",
    "PyQt5.QtWebSockets",
]

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

# Trim large unused Qt software rasterizer / compiler DLLs if pulled transitively
_SKIP_DLL_NAMES = {"opengl32sw.dll"}
a.binaries = [b for b in a.binaries if os.path.basename(b[0]).lower() not in _SKIP_DLL_NAMES]

pyz = PYZ(a.pure)

if onedir_mode:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=ver_name,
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
        icon="assets/micbridge.ico",
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name=ver_name,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=ver_name,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon="assets/micbridge.ico",
    )
