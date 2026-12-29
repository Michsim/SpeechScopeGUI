"""Výčet položek do nápovědy (tooltipu).

Upozornění na stránce říká jen kolik a čeho (rozhodnuto 29. 12. 2026); jednotlivé
nahrávky, kontroly nebo feature patří do tabulky či dialogu, na který vede tlačítko,
a do nápovědy u upozornění, kterou skládá `tooltip_list`.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..i18n import tr

TOOLTIP_LIMIT = 30  # delší výčet by se do nápovědy nevešel na obrazovku


def tooltip_list(names: Iterable[str], *, title: str = "", limit: int = TOOLTIP_LIMIT) -> str:
    """Položky pod sebou, nejvýš `limit`, pak „… a dalších n“; prázdný výčet = prázdný text."""
    items = [str(n) for n in names]
    if not items:
        return ""
    lines = [title] if title else []
    lines += items[:limit]
    if len(items) > limit:
        lines.append(tr("… a dalších {n}").format(n=len(items) - limit))
    return "\n".join(lines)
