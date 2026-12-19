# -*- mode: python ; coding: utf-8 -*-
import os

ROOT = os.path.abspath(SPECPATH)


def _list_pkg_modules(pkg_name):
    pkg_dir = os.path.join(ROOT, *pkg_name.split("."))
    mods = []
    if not os.path.isdir(pkg_dir):
        return mods
    for r, dirs, files in os.walk(pkg_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in files:
            if fn.endswith(".py"):
                rel = os.path.relpath(os.path.join(r, fn), ROOT)
                mod = os.path.splitext(rel)[0].replace(os.sep, ".")
                if mod.endswith(".__init__"):
                    mod = mod[:-9]
                mods.append(mod)
    return sorted(set(mods))


datas = []
for rel_src, rel_dst in (
    ("assets", "assets"),
    ("bin", "bin"),
    ("core", "core"),
    ("subnets.txt", "."),
    ("LICENSE", "."),
    ("NOTICE", "."),
):
    p = os.path.join(ROOT, rel_src)
    if os.path.exists(p):
        datas.append((p, rel_dst))

hiddenimports = (
    _list_pkg_modules("alan_dpi")
    + ["ssl", "json", "sqlite3", "csv", "ipaddress", "faulthandler"]
)

excludes = ['PySide6.QtWebEngine', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebChannel', 'PySide6.QtWebSockets', 'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets', 'PySide6.QtQuick3D', 'PySide6.Qt3DCore', 'PySide6.Qt3DRender', 'PySide6.Qt3DInput', 'PySide6.Qt3DLogic', 'PySide6.Qt3DExtras', 'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtCharts', 'PySide6.QtDataVisualization', 'PySide6.QtGraphs', 'PySide6.QtSql', 'PySide6.QtDesigner', 'PySide6.QtHelp', 'PySide6.QtUiTools', 'PySide6.QtLocation', 'PySide6.QtPositioning', 'PySide6.QtSensors', 'PySide6.QtSerialPort', 'PySide6.QtBluetooth', 'PySide6.QtNfc', 'PySide6.QtRemoteObjects', 'PySide6.QtScxml', 'PySide6.QtStateMachine', 'PySide6.QtTest', 'PySide6.QtDBus', 'PySide6.QtPrintSupport', 'PySide6.QtOpenGL', 'PySide6.QtOpenGLWidgets', 'PySide6.QtNetwork', 'PySide6.QtXml', 'PySide6.QtSvg', 'PySide6.QtSvgWidgets', 'PySide6.QtConcurrent', 'tkinter', '_tkinter', 'turtle', 'unittest', 'pydoc', 'doctest', 'test', 'lib2to3', 'ensurepip', 'venv', 'pip', 'setuptools', 'wheel', 'distutils', 'pytest', 'IPython', 'jupyter', 'matplotlib', 'numpy', 'scipy', 'pandas']

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

DROP_PATTERNS = (
    "opengl32sw.dll",
    "d3dcompiler_47.dll",
    "qt6pdf",
    "qt6qml",
    "qt6quick",
    "qt6virtualkeyboard",
    "qt6webengine",
    "qt6multimedia",
    "qt6designer",
    "qt6sql",
    "qt63d",
    "qt6charts",
    "qt6dbus",
    "qt6opengl",
    "qt6printsupport",
    "translations\\",
    "translations/",
    "qml\\",
    "qml/",
    ".pyi",
    ".pdb",
)
a.binaries = [b for b in a.binaries if not any(tok in b[0].lower() for tok in DROP_PATTERNS)]
a.datas = [d for d in a.datas if not any(tok in d[0].lower() for tok in DROP_PATTERNS)]

pyz = PYZ(a.pure)

icon_path = os.path.join(ROOT, "assets", "logo.ico")
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Alan-RIP-Dpi",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    contents_directory=".",
    icon=icon_path if os.path.isfile(icon_path) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Alan-RIP-Dpi",
)
