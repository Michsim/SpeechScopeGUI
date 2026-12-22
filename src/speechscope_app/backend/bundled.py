"""Přibalené textové soubory aplikace: dimenze, osy úloh, názvy, prahy kvality a protokoly.

Při vývoji a v běžném balíku jsou to soubory v balíčku (`assets/*.yaml`, `protocols/*.yaml`).
Nativní sestavení (Free vždy, viz `packaging/pack_assets.py`) je místo toho zabalí do
modulu `speechscope_app._packed`, který se přeloží s ostatním kódem: na disku pak nejsou,
takže je uživatel nepřepíše a aplikaci si úpravou nerozbije. Je to schování, ne šifrování.
"""

from __future__ import annotations

import zlib
from importlib import resources

try:  # modul vzniká až při sestavení, ve zdrojácích není
    from .. import _packed
except ImportError:
    _packed = None

# klíč „složka/soubor“ → obsah stlačený zlib; None = čte se ze souborů balíčku
DATA: dict[str, bytes] | None = getattr(_packed, "DATA", None)


def packed() -> bool:
    """Jsou přibalené soubory uvnitř přeloženého kódu (ne na disku)?"""
    return DATA is not None


def read_text(folder: str, name: str) -> str:
    """Text přibaleného souboru `folder/name` (UTF-8)."""
    if DATA is not None:
        return zlib.decompress(DATA[f"{folder}/{name}"]).decode("utf-8")
    return (resources.files("speechscope_app") / folder / name).read_text(encoding="utf-8")


def names(folder: str, suffixes: tuple[str, ...] = (".yaml", ".yml")) -> list[str]:
    """Jména přibalených souborů ve složce s danou příponou, podle abecedy."""
    if DATA is not None:
        prefix = f"{folder}/"
        found = [key[len(prefix) :] for key in DATA if key.startswith(prefix)]
    else:
        root = resources.files("speechscope_app") / folder
        found = [entry.name for entry in root.iterdir()]
    return sorted(name for name in found if name.endswith(suffixes))
