# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller: GUI jako onedir `dist/SpeechScope/`.

Onedir schválně (rychlejší start, méně poplachů antiviru). Knihovna
SpeechScope se sem nebalí, build.ps1 ji dá vedle jako `speechscope-lib/`.
Spouští se: uv run --group build pyinstaller packaging/speechscope-app.spec
"""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"

# build.ps1 předává edici a složku s nativně přeloženým GUI proměnnými prostředí
FREE = os.environ.get("SPEECHSCOPE_BUILD_EDITION", "").lower() == "free"
NATIVE = os.environ.get("SPEECHSCOPE_BUILD_NATIVE", "")

includes = ["protocols/*.yaml", "assets/*"]
if not FREE:  # falešná knihovna je režim pro vývoj; její katalog prozrazuje feature mimo Free
    includes += ["fake/fixtures/*.json", "fake/fixtures/params/*.json"]
datas = collect_data_files("speechscope_app", includes=includes)
if NATIVE:
    # YAML (dimenze, osy úloh, názvy, prahy, protokoly) jsou v nativním balíku uvnitř
    # přeloženého modulu `_packed` (packaging/pack_assets.py), na disk nejdou
    datas = [d for d in datas if not d[0].lower().endswith((".yaml", ".yml"))]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=[] if FREE else ["speechscope_app.fake.cli"],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        *(["speechscope_app.fake"] if FREE else []),
        "tkinter",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.Qt3DCore",
        "PySide6.QtMultimedia",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtPdf",
    ],
    noarchive=False,
)
if NATIVE:
    # Závislosti našla analýza ze zdrojáků; do balíku jdou místo bajtkódu aplikace
    # nativní moduly ze složky, kterou předem přeložil packaging/native_build.py.
    native_root = Path(NATIVE)
    built = sorted((native_root / "speechscope_app").rglob("*.pyd"))
    names = {
        ".".join(p.relative_to(native_root).parts[:-1] + (p.name.split(".")[0],)) for p in built
    }
    names |= {n[: -len(".__init__")] for n in names if n.endswith(".__init__")}
    if "speechscope_app._packed" not in names:
        raise SystemExit("nativní překlad GUI nemá modul _packed (packaging/pack_assets.py)")
    missing = [
        e[0] for e in a.pure if e[0].startswith("speechscope_app") and e[0] not in names
    ]
    if missing:
        raise SystemExit("nativní překlad GUI nemá moduly: " + ", ".join(missing))
    a.pure = [e for e in a.pure if not e[0].startswith("speechscope_app")]
    a.binaries += [(str(p.relative_to(native_root)), str(p), "EXTENSION") for p in built]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="SpeechScope",
    icon=str(SRC / "speechscope_app" / "assets" / "speechscope.ico"),
    console=False,
    disable_windowed_traceback=False,
    upx=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="SpeechScope",
)
