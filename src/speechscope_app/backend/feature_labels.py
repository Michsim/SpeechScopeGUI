"""Klinické názvy feature (zkratka a krátký popis) pro stránku Dimenze.

Knihovna popisuje sloupce pro výzkumníka („Robustní směrodatná odchylka kontury F0,
1,4826 × MAD“) a jména má technická (`all.median`). Klinik zná zkratky F0 SD, DPI, NSR;
ty jsou v `assets/feature_labels.yaml` (česky a anglicky) jen pro feature, které se
v dimenzích a osách úloh používají. Co tam není, dostane začátek popisu z knihovny
(`fallback`), takže nová feature knihovny se ukáže i bez zápisu.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

import yaml

from .. import i18n


@dataclass(frozen=True, slots=True)
class FeatureLabel:
    label: str  # zkratka nebo krátký název: „F0 SD“
    text: str  # jedna věta, co to měří; může být prázdná
    unit: str = ""  # jen když ji popis knihovny nemá na konci v závorce


@lru_cache(maxsize=1)
def _table() -> dict[str, dict[str, str]]:
    text = (resources.files("speechscope_app") / "assets" / "feature_labels.yaml").read_text(
        encoding="utf-8"
    )
    data = yaml.safe_load(text) or {}
    return {str(k): dict(v or {}) for k, v in (data.get("labels") or {}).items()}


@lru_cache(maxsize=1)
def _features() -> dict[str, dict[str, str]]:
    text = (resources.files("speechscope_app") / "assets" / "feature_labels.yaml").read_text(
        encoding="utf-8"
    )
    data = yaml.safe_load(text) or {}
    return {str(k): dict(v or {}) for k, v in (data.get("features") or {}).items()}


def feature_label(name: str) -> str:
    """Název celé feature („měření“) v jazyce GUI; prázdný, když v tabulce není."""
    entry = _features().get(name)
    if entry is None:
        return ""
    return str(entry.get(f"label_{i18n.language()}") or entry.get("label") or "")


def known_features() -> list[str]:
    return list(_features())


def known() -> list[str]:
    """Sloupce, které mají klinický název (pro testy proti katalogu)."""
    return list(_table())


def label_for(column: str) -> FeatureLabel | None:
    """Klinický název sloupce v jazyce GUI; None, když v tabulce není."""
    entry = _table().get(column)
    if entry is None:
        return None
    lang = i18n.language()
    label = entry.get(f"label_{lang}") or entry.get("label") or ""
    text = entry.get(f"text_{lang}") or (entry.get("text") if lang == "cs" else "") or ""
    return FeatureLabel(str(label), str(text), str(entry.get("unit") or "")) if label else None


def fallback(description: str, short: str) -> FeatureLabel:
    """Název z popisu knihovny: část před první čárkou, dvojtečkou nebo středníkem."""
    head = re.split(r"[,:;]", description.strip(), maxsplit=1)[0].strip()
    return FeatureLabel(head or short, "")
