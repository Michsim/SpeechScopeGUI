"""Edice aplikace: Free (základ) a Team (vše).

Rozhodnuto 20. 12. 2026: jeden kód, edice vzniká až při sestavení instalátoru. Free nemá
rozšířený režim a má omezený seznam feature (ten hlídá knihovna); všechno ostatní, co Free
neumí, je v Team verzi pod rozšířeným režimem. GUI se proto ptá jen na
`settings.advanced`, které ve Free vrací vždy False; tenhle modul říká, která edice běží.

Při vývoji se edice bere z přepínače `--edition free` nebo z proměnné
`SPEECHSCOPE_EDITION` (výchozí Team). Instalace ji má v souboru `edition.txt` vedle exe
(zapisuje `packaging/build.ps1 -Edition free`); instalace Free je Free vždy, přepínač ani
proměnná ji neodemknou. Až bude edici hlásit knihovna, změní se jen `current()`.
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path

FREE, TEAM = "free", "team"
ENV = "SPEECHSCOPE_EDITION"

_override: str | None = None


def set_edition(name: str | None) -> None:
    """Edice pro tento běh (přepínač `--edition`, testy); None vrátí výchozí."""
    global _override
    _override = name if name in (FREE, TEAM) else None


MARKER = "edition.txt"


@lru_cache(maxsize=1)
def packaged() -> str | None:
    """Edice zapsaná v instalaci; při vývoji (nezabalená aplikace) None."""
    if not getattr(sys, "frozen", False):
        return None
    try:
        value = (Path(sys.executable).parent / MARKER).read_text(encoding="utf-8")
    except OSError:
        return None
    value = value.strip().lower()
    return value if value in (FREE, TEAM) else None


def current() -> str:
    if packaged() == FREE:
        return FREE
    if _override is not None:
        return _override
    value = os.environ.get(ENV, "").strip().lower()
    return value if value in (FREE, TEAM) else TEAM


def is_free() -> bool:
    return current() == FREE


def allows_advanced() -> bool:
    """Rozšířený režim existuje jen v Team verzi."""
    return not is_free()
