"""Překlady textů GUI.

Zdrojové texty v kódu jsou české a zároveň slouží jako klíče. Překlady
leží v `assets/i18n/<jazyk>.json` jako slovník český text → překlad.
Nový jazyk = nový soubor; klíče vyrobí `packaging/extract_strings.py`
z volání `tr(...)` a `N_(...)` v kódu.

`tr` překládá hned, `N_` jen označí text pro extrakci (tabulky v
`contract.py`, které se překládají až při zobrazení). Modul na Qt
nezávisí, ať jde použít i v backendu.
"""

from __future__ import annotations

import json
import locale
import re
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from importlib import resources

from .backend import edition

SOURCE_LANGUAGE = "cs"
LANGUAGE_NAMES: dict[str, str] = {
    "cs": "čeština",
    "en": "English",
    "de": "Deutsch",
    "sk": "slovenčina",
}

_current = SOURCE_LANGUAGE
_table: dict[str, str] = {}


def available() -> list[str]:
    """Jazyky, pro které je překlad, čeština první."""
    out = [SOURCE_LANGUAGE]
    root = resources.files("speechscope_app") / "assets" / "i18n"
    for entry in sorted(root.iterdir(), key=lambda e: e.name):
        if entry.name.endswith(".json"):
            code = entry.name[:-5]
            if code not in out:
                out.append(code)
    return out


def system_language() -> str:
    """Jazyk systému, když je pro něj překlad, jinak čeština."""
    try:
        code = (locale.getlocale()[0] or "").split("_")[0].lower()
    except ValueError:
        code = ""
    return code if code in available() else SOURCE_LANGUAGE


def activate(language: str | None) -> str:
    """Zapne jazyk (`""`/None = podle systému). Vrací, co se zapnulo."""
    global _current, _table
    code = language or system_language()
    if code == SOURCE_LANGUAGE or code not in available():
        _current, _table = SOURCE_LANGUAGE, {}
        return _current
    path = resources.files("speechscope_app") / "assets" / "i18n" / f"{code}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    _table = {k: v for k, v in data.items() if isinstance(v, str) and v}
    _current = code
    return _current


def language() -> str:
    return _current


@contextmanager
def using(language: str | None) -> Iterator[str]:
    """Dočasně jiný jazyk (PDF zpráva anglicky z české aplikace); pak se vrátí původní.

    Prázdné nebo stejné jako právě zapnuté nic nemění. Jen pro hlavní vlákno.
    """
    global _current, _table
    saved = (_current, _table)
    if language and language != _current:
        activate(language)
    try:
        yield _current
    finally:
        _current, _table = saved


def tr(text: str) -> str:
    """Překlad textu; bez překladu vrátí zdrojový český text.

    V edici Free se místo „feature“ a „sloupce“ říká „měření“ a „hodnoty“ (20. 12. 2026):
    celý text nahradí `FREE_TEXTS`, ve zbylých se slovo „feature“ nahradí samo.
    """
    free = edition.is_free()
    if free:
        text = FREE_TEXTS.get(text, text)
    out = text if _current == SOURCE_LANGUAGE else _table.get(text, text)
    return _free_words(out, _current) if free else out


def N_(text: str) -> str:  # noqa: N802
    """Označí text pro extrakci; překlad udělá až `tr` při zobrazení."""
    return text


_PLACEHOLDER = re.compile(r"(\{[^{}]*\})")

_FREE_WORDS = {
    "cs": (("FEATURE", "MĚŘENÍ"), ("Feature", "Měření"), ("feature", "měření")),
    "en": (
        ("FEATURES", "MEASURES"),
        ("FEATURE", "MEASURE"),
        ("Features", "Measures"),
        ("Feature", "Measure"),
        ("features", "measures"),
        ("feature", "measure"),
    ),
}


@lru_cache(maxsize=4096)
def _free_words(text: str, language: str) -> str:
    words = _FREE_WORDS.get(language, ())
    if not any(old in text for old, _ in words):
        return text
    # Zástupné symboly ({features}, {feature}) se nesmí změnit: volající je plní jménem
    # a „{measures}“ by ve format() skončilo KeyError (anglické Free, 20. 12. 2026).
    parts = _PLACEHOLDER.split(text)
    for i in range(0, len(parts), 2):
        for old, new in words:
            if old in parts[i]:
                parts[i] = re.sub(rf"\b{old}\b", new, parts[i])
    return "".join(parts)


# Texty, které má edice Free jinak (zdrojový český text → český text Free); „měření“ je
# střední rod a „hodnota“ ženský, takže pouhá záměna slova tady nestačí.
FREE_TEXTS: dict[str, str] = {
    N_("{n} feature, {columns} sloupců"): N_("měření: {n}, hodnot: {columns}"),
    N_("1 sloupec"): N_("1 hodnota"),
    N_("{n} sloupce"): N_("{n} hodnoty"),
    N_("{n} sloupců"): N_("{n} hodnot"),
    N_("sloupců v tabulce"): N_("hodnot na nahrávku"),
    N_("sloupce"): N_("hodnoty"),
    N_("sloupec"): N_("hodnota"),
    N_("sloupců"): N_("hodnot"),
    N_("Všechny sloupce…"): N_("Všechny hodnoty…"),
    N_("Sloupce feature {name}"): N_("Hodnoty měření {name}"),
    N_("Dvojklik na feature ukáže její sloupce v tabulce."): N_(
        "Dvojklik na měření ukáže jeho hodnoty v tabulce."
    ),
    N_("Seznam sloupců s jednotkou a popisem (i dvojklik na dlaždici)."): N_(
        "Seznam hodnot s jednotkou a popisem (i dvojklik na dlaždici)."
    ),
    N_("Seznam feature a sloupců s popisem (i dvojklik na kartu)."): N_(
        "Seznam měření a jejich hodnot s popisem (i dvojklik na kartu)."
    ),
    N_("Co protokol počítá: feature a sloupce s popisem."): N_(
        "Co protokol počítá: měření a jejich hodnoty s popisem."
    ),
    N_("feature / sloupec"): N_("měření / hodnota"),
    N_("hledat feature nebo sloupec"): N_("hledat měření nebo hodnotu"),
    N_("hledat sloupec"): N_("hledat měření"),
    N_("{rows} nahrávek · {cols} sloupců · {folder}"): N_(
        "{rows} nahrávek · {cols} hodnot · {folder}"
    ),
    N_("Jen feature, které nepotřebují žádný provider"): N_(
        "Jen měření, která nepotřebují žádný model"
    ),
    N_("Feature, které to potřebují, zůstanou prázdné. Řeší se na Prostředí."): N_(
        "Měření, která to potřebují, zůstanou prázdná. Řeší se na Prostředí."
    ),
    N_(
        "Není připraveno: {names}.\nFeature, které to potřebují, zůstanou ve výsledcích "
        "prázdné. Modely a součásti se řeší na stránce Prostředí.\n\nSpustit přesto?"
    ): N_(
        "Není připraveno: {names}.\nMěření, která to potřebují, zůstanou ve výsledcích "
        "prázdná. Modely se řeší na stránce Prostředí.\n\nSpustit přesto?"
    ),
    N_("některá feature jinou verzí než ostatní vyšetření"): N_(
        "některé měření jinou verzí než ostatní vyšetření"
    ),
    N_("Vybrat všechny feature pro úlohu"): N_("Vybrat všechna měření pro úlohu"),
    N_(
        "Protokol je pojmenované nastavení dávky: úloha, výběr feature a parametry. "
        "Přibalené protokoly se nemění, vlastní jdou upravit, poslat kolegovi nebo smazat."
    ): N_(
        "Protokol je pojmenované nastavení dávky: úloha a výběr měření. "
        "Přibalené protokoly se nemění, vlastní jdou upravit, poslat kolegovi nebo smazat."
    ),
    N_("Začne jako kopie protokolu „{name}“, výběr feature a parametry pak upravíte."): N_(
        "Začne jako kopie protokolu „{name}“, výběr měření pak upravíte."
    ),
    N_("feature v {n} skupinách"): N_("měření v {n} oblastech"),
    N_("Hledat ve všech skupinách…"): N_("Hledat ve všech oblastech…"),
    N_("Části knihovny"): N_("Co aplikace potřebuje"),
    N_("<b>Jen ke čtení.</b> Upravovat dimenze jde v rozšířeném režimu (Nastavení)."): N_(
        "<b>Jen ke čtení.</b> Dimenze a jejich položky jsou v této verzi pevně dané."
    ),
    N_("Jiný protokol jde vybrat jen v rozšířeném režimu."): N_(
        "Protokol úlohy je v této verzi pevně daný."
    ),
}


class Labels(dict):
    """Slovník kód → český popisek, který při čtení překládá.

    Hodnoty se v kódu píší jako `N_("…")`, aby je extrakce našla; `[]`,
    `get`, `values` a `items` vrací přeložený text pro aktuální jazyk.
    """

    def __getitem__(self, key):  # noqa: ANN001, ANN204
        return tr(super().__getitem__(key))

    def get(self, key, default=None):  # noqa: ANN001, ANN201
        if key in self:
            return self[key]
        return tr(default) if isinstance(default, str) else default

    def values(self):  # noqa: ANN201
        # dict.values(self), ne super(): v nativním překladu (Cython) super() uvnitř
        # výčtu padá na „__class__ cell not found“
        return [tr(v) for v in dict.values(self)]

    def items(self):  # noqa: ANN201
        return [(k, tr(v)) for k, v in dict.items(self)]
