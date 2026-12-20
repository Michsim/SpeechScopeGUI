"""Moduly knihovny, které do instalace edice Free nepatří.

Vstup: soubor s výstupem `speechscope list --json` zabalené knihovny (pole `module`
u každé feature, knihovna od 20. 12. 2026). Na výstup vypíše po řádcích moduly feature,
které Free nepočítá (`backend/free_features.py`); `--keep` vypíše naopak jména feature,
které zůstávají. Volá `packaging/build.ps1 -Edition free`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from speechscope_app.backend import free_features


def split(catalog: list[dict]) -> tuple[list[str], list[str]]:
    """(jména feature, které zůstávají; moduly k vynechání)."""
    allowed = set().union(*free_features.by_task().values())
    missing = [f["name"] for f in catalog if "module" not in f]
    if missing:
        raise SystemExit("knihovna nehlásí pole module (starší než 20. 12. 2026)")
    unknown = sorted(allowed - {f["name"] for f in catalog})
    if unknown:
        raise SystemExit("knihovna nezná feature edice Free: " + ", ".join(unknown))
    keep = sorted(f["name"] for f in catalog if f["name"] in allowed)
    kept_modules = {f["module"] for f in catalog if f["name"] in allowed}
    drop = sorted({f["module"] for f in catalog if f["name"] not in allowed} - kept_modules)
    return keep, drop


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        print("použití: free_modules.py [--keep] LIST.json", file=sys.stderr)
        return 2
    catalog = json.loads(Path(args[0]).read_text(encoding="utf-8-sig"))
    keep, drop = split(catalog)
    print("\n".join(keep if "--keep" in argv else drop))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
