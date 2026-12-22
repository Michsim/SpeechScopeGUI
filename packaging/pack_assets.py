"""Zabalí přibalené YAML (assets, protocols) do modulu `_packed.py` v kopii balíčku.

    python packaging/pack_assets.py <složka s kopií speechscope_app>

Volá ho build.ps1 před nativním překladem GUI: modul se přeloží s ostatním kódem a spec
pak YAML do balíku nedá (čte je `backend/bundled.py`). Obsah je stlačený zlib, takže
v přeloženém souboru není čitelný ani přepsatelný; šifrování to není.
"""

from __future__ import annotations

import sys
import zlib
from pathlib import Path

FOLDERS = ("assets", "protocols")
SUFFIXES = (".yaml", ".yml")


def collect(package: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for folder in FOLDERS:
        for path in sorted((package / folder).iterdir()):
            if path.suffix in SUFFIXES:
                # konce řádků jako při čtení souboru textově (ve Windows kopii bývá CRLF)
                out[f"{folder}/{path.name}"] = path.read_bytes().replace(b"\r\n", b"\n")
    return out


def pack(package: Path) -> list[str]:
    """Zapíše `_packed.py`, zdrojové YAML z kopie smaže a vrátí zabalené klíče."""
    files = collect(package)
    if not files:
        raise SystemExit(f"v {package} nejsou žádné YAML k zabalení")
    lines = ['"""Přibalené YAML (vyrobil packaging/pack_assets.py, needitovat)."""', "", "DATA = {"]
    for key, raw in files.items():
        lines.append(f"    {key!r}: {zlib.compress(raw, 9)!r},")
    lines += ["}", ""]
    (package / "_packed.py").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    for key in files:
        (package / key).unlink()
    return list(files)


if __name__ == "__main__":
    target = Path(sys.argv[1])
    packed = pack(target)
    print(f"zabaleno {len(packed)} souborů do {target / '_packed.py'}")
