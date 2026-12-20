"""Překlady: každý text z kódu má anglický překlad a přepnutí jazyka funguje."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from speechscope_app import contract, i18n
from speechscope_app.backend.protocol import Protocol, builtin_protocols

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
from extract_strings import collect  # noqa: E402

PLACEHOLDER = re.compile(r"\{[a-z_]+(?:![rs])?(?::[^}]*)?\}")


@pytest.fixture(autouse=True)
def czech_after_test():
    yield
    i18n.activate("cs")


def test_every_source_text_has_english() -> None:
    keys = collect()
    en = json.loads((ROOT / "src/speechscope_app/assets/i18n/en.json").read_text("utf-8"))
    missing = sorted(k for k in keys if not en.get(k))
    assert not missing, f"bez překladu: {missing[:10]}"
    stale = sorted(set(en) - set(keys))
    assert not stale, f"přebývá v en.json: {stale[:10]}"
    # zástupné symboly musí sedět, jinak .format() spadne až u uživatele
    for key, value in en.items():
        assert set(PLACEHOLDER.findall(key)) == set(PLACEHOLDER.findall(value)), key


def test_activate_and_labels() -> None:
    assert i18n.available()[:2] == ["cs", "en"]
    assert i18n.activate("cs") == "cs"
    assert i18n.tr("Úlohy") == "Úlohy"
    assert contract.TASK_LABELS["spontaneous"] == "Spontánní řeč (pohádka, monolog)"
    assert i18n.activate("en") == "en"
    assert i18n.tr("Úlohy") == "Tasks"
    assert i18n.tr("text bez překladu") == "text bez překladu"
    assert contract.TASK_LABELS["spontaneous"] == "Spontaneous speech (story, monologue)"
    assert contract.TASK_LABELS.get("spontaneous") == "Spontaneous speech (story, monologue)"
    assert dict(contract.PROVIDER_SHORT.items())["nlp"] == "linguistics"
    assert contract.language_label("cs") == "Czech" and contract.language_label("xx") == "xx"
    assert i18n.activate("xx") == "cs"  # neznámý jazyk = čeština
    assert i18n.activate("") in i18n.available()


def test_protocol_translated_names_roundtrip(tmp_path: Path) -> None:
    protocols = {p.name: p for p in builtin_protocols()}
    spontaneous = protocols["Spontánní řeč, akustika"]
    assert spontaneous.names["en"] == "Spontaneous speech, acoustics"
    assert spontaneous.descriptions["en"]
    assert all(p.names.get("en") and p.descriptions.get("en") for p in protocols.values())
    assert spontaneous.display_name == "Spontánní řeč, akustika"
    i18n.activate("en")
    assert spontaneous.display_name == "Spontaneous speech, acoustics"
    assert spontaneous.display_description.startswith("Acoustic features")
    assert spontaneous.slug() == "spontanni-rec-akustika"  # klíč se nepřekládá

    copy = Protocol.from_dict(spontaneous.to_dict())
    assert copy.names == spontaneous.names and copy.descriptions == spontaneous.descriptions
    plain = Protocol(name="Moje", task="spontaneous")
    assert plain.display_name == "Moje" and "name_en" not in plain.to_dict()
    path = tmp_path / "p.yaml"
    spontaneous.save(path)
    assert "name_en: Spontaneous speech, acoustics" in path.read_text(encoding="utf-8")


def test_free_words_keep_placeholders() -> None:
    """Ve Free se „feature“ mění na „measure“, ale ne uvnitř zástupných symbolů.

    V anglickém Free dřív „without a value: {features}“ dalo „{measures}“ a format()
    spadl na KeyError: nešel otevřít pacient ani Hodnoty běhu s poznámkou knihovny.
    """
    import json
    import string
    from pathlib import Path

    from speechscope_app import i18n

    assert i18n._free_words("{n} features in {features}", "en") == "{n} measures in {features}"
    assert i18n._free_words("feature {feature}", "cs") == "měření {feature}"
    path = Path(i18n.__file__).parent / "assets" / "i18n" / "en.json"
    table = json.loads(path.read_text(encoding="utf-8"))

    def fields(text: str) -> set[str]:
        return {name for _, name, _, _ in string.Formatter().parse(text) if name}

    for source, target in table.items():
        if isinstance(target, str):
            assert fields(i18n._free_words(target, "en")) == fields(target), source
            assert fields(i18n._free_words(source, "cs")) == fields(source), source
