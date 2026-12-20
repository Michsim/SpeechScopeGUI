"""Záznam neošetřených chyb aplikace do souboru.

Výjimka v obsluze kliknutí aplikaci neshodí, jen se „nic nestane“, a zabalená aplikace
nemá konzoli, kam by ji Qt vypsalo (20. 12. 2026: na jednom počítači nešel otevřít pacient
a nebylo podle čeho hledat). Proto se každá neošetřená výjimka připíše do `errors.log`
v datech aplikace (jde do zipu Diagnostiky) a pošle se dál původní obsluze.
"""

from __future__ import annotations

import sys
import traceback
from datetime import datetime
from pathlib import Path

MAX_BYTES = 400_000  # starší polovina se při překročení zahodí


def write(path: Path, text: str) -> None:
    """Připíše záznam; chyby zápisu spolkne (záznam nesmí shodit aplikaci)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        old = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        if len(old) > MAX_BYTES:
            old = old[-MAX_BYTES // 2 :]
        path.write_text(old + text, encoding="utf-8")
    except OSError:
        return


def install(path: Path, info: str = "") -> None:
    """Nasadí `sys.excepthook`, který výjimku zapíše do `path` a předá dál."""
    previous = sys.excepthook

    def hook(kind, value, trace) -> None:  # noqa: ANN001
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        body = "".join(traceback.format_exception(kind, value, trace))
        write(path, f"--- {stamp} {info}\n{body}\n")
        previous(kind, value, trace)

    sys.excepthook = hook
