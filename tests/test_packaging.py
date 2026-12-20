"""Pomocné skripty sestavení: které moduly knihovny do edice Free nepatří."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from speechscope_app.backend import free_features

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "src" / "speechscope_app" / "fake" / "fixtures" / "list.json"


def _free_modules():  # noqa: ANN202
    spec = importlib.util.spec_from_file_location(
        "free_modules", ROOT / "packaging" / "free_modules.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_free_modules_split_catalog() -> None:
    catalog = json.loads(FIXTURE.read_text(encoding="utf-8"))
    keep, drop = _free_modules().split(catalog)
    allowed = set().union(*free_features.by_task().values())
    assert set(keep) == allowed
    by_module = {f["module"]: f["name"] for f in catalog}
    assert drop and all(by_module[m] not in allowed for m in drop)
    assert len(keep) + len(drop) == len(catalog)  # jedna feature = jeden modul
    assert "speechscope.features.acoustic.spectral.mfcc" in drop
    assert "speechscope.features.acoustic.quality.perturbation" not in drop


def test_free_modules_need_module_field() -> None:
    catalog = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for feature in catalog:
        feature.pop("module")
    with pytest.raises(SystemExit):
        _free_modules().split(catalog)
