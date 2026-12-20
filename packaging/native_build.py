"""Přeloží balíček knihovny v instalaci do nativních modulů (.pyd) a zdrojáky smaže.

    python native_build.py <složka site-packages> [balíček]

Pouští se Pythonem stejné verze, jakou má instalace, s Cythonem a setuptools
(`uv run --no-project --python 3.11 --with cython --with setuptools python …`)
a v prostředí Visual Studio Build Tools (`vcvars64.bat`, `DISTUTILS_USE_SDK=1`), jinak
setuptools kompilátor nenajde. Datové soubory balíčku (modely, překlady) zůstávají.
Zkouška 20. 12. 2026: výstupy přeložené knihovny jsou shodné se zdrojovou.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path


def build(site: Path, package: str = "speechscope") -> int:
    from Cython.Build import cythonize
    from setuptools import Extension, setup

    # relativní cesty od site-packages: s absolutními skládal setuptools cesty objektů
    # přes 260 znaků a linker končil chybou LNK1104
    site = site.resolve()
    os.chdir(site)
    root = Path(package)
    sources = sorted(root.rglob("*.py"))
    if not sources:
        raise SystemExit(f"v {root} nejsou žádné zdrojáky")
    with tempfile.TemporaryDirectory(prefix="speechscope-native-") as tmp:
        work = Path(tmp)
        extensions = [Extension(".".join(p.with_suffix("").parts), [str(p)]) for p in sources]
        setup(
            name=f"{package}-native",
            ext_modules=cythonize(
                extensions,
                language_level=3,
                nthreads=0,
                compiler_directives={"binding": True, "annotation_typing": False},
                build_dir=str(work / "c"),
            ),
            script_args=[
                "build_ext",
                "--build-lib",
                str(work / "out"),
                "--build-temp",
                str(work / "tmp"),
                "-j",
                "8",
            ],
        )
        built = sorted((work / "out" / package).rglob("*.pyd"))
        if len(built) != len(sources):
            raise SystemExit(f"přeloženo {len(built)} z {len(sources)} modulů")
        for pyd in built:
            target = root / pyd.relative_to(work / "out" / package)
            shutil.copy2(pyd, target)
    for source in sources:
        source.unlink()
    for cache in root.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    return len(sources)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    count = build(Path(sys.argv[1]), *(sys.argv[2:3]))
    print(f"přeloženo modulů: {count}")
