"""Klinické názvy místo technických jmen knihovny (edice Free, 20. 12. 2026).

Ve Free nemá být na obrazovce žádný kód knihovny (`perturbation`, `median_hz`,
`segments`). Stránky se proto na jméno feature a sloupce ptají tady: v Team verzi
dostanou technické jméno jako dřív, ve Free název z `feature_labels.yaml`, jinak začátek
popisu z knihovny. Názvy skupin a kroků výpočtu řeší `contract.EditionLabels`.
Soubory (`features.csv`, protokoly) mají technická jména vždy.
"""

from __future__ import annotations

import re

from . import edition, feature_labels


def enabled() -> bool:
    return edition.is_free()


def _from_description(description: str, short: str) -> str:
    text = re.sub(r"\s*\([^()]*\)\s*$", "", description.strip())  # jednotka na konci
    label = feature_labels.fallback(text, short).label if text else ""
    return label or short.replace("_", " ")


def feature_name(name: str, description: str = "") -> str:
    """Jméno feature na obrazovku: `acoustic.quality.perturbation` → „perturbation“,
    ve Free „Stabilita hlasu“."""
    short = name.rsplit(".", 1)[-1]
    if not enabled():
        return short
    label = feature_labels.feature_label(name)
    if label:
        return label
    column = feature_labels.label_for(name)  # feature s jediným sloupcem
    return column.label if column is not None else _from_description(description, short)


def column_name(column: str, short: str, description: str = "") -> str:
    """Jméno sloupce na obrazovku: „std“, ve Free „F0 SD“."""
    if not enabled():
        return short
    known = feature_labels.label_for(column)
    return known.label if known is not None else _from_description(description, short)


def code(text: str) -> str:
    """Technické jméno do tooltipu nebo vedlejšího sloupce; ve Free prázdné."""
    return "" if enabled() else text
