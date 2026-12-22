"""Přibalené YAML zabalené do modulu (nativní sestavení) dají totéž co soubory."""

from __future__ import annotations

import importlib.util
import shutil
import sys
from importlib import resources
from pathlib import Path

from speechscope_app.backend import bundled, dimensions, feature_labels, quality
from speechscope_app.backend.protocol import builtin_protocols

ROOT = Path(__file__).resolve().parents[1]


def _pack(tmp_path: Path) -> dict[str, bytes]:
    """Zabalí kopii přibalených souborů skriptem sestavení a vrátí jeho `DATA`."""
    package = tmp_path / "speechscope_app"
    source = Path(str(resources.files("speechscope_app")))
    for folder in ("assets", "protocols"):
        shutil.copytree(source / folder, package / folder)
    sys.path.insert(0, str(ROOT / "packaging"))
    try:
        import pack_assets
    finally:
        sys.path.pop(0)
    keys = pack_assets.pack(package)
    assert "assets/dimensions.yaml" in keys
    assert not list(package.rglob("*.yaml"))  # na disku po zabalení nezůstanou
    assert (package / "assets" / "mark.png").is_file()  # obrázky se nebalí
    spec = importlib.util.spec_from_file_location("_packed_test", package / "_packed.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.DATA


def test_packed_files_match_sources(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    assert not bundled.packed()  # ve zdrojácích se čte ze souborů
    names = bundled.names("protocols")
    texts = {name: bundled.read_text("protocols", name) for name in names}
    dims = dimensions.load_dimensions()
    axes = dimensions.load_task_items()
    protos = [(p.name, p.task, p.config) for p in builtin_protocols()]

    data = _pack(tmp_path)
    assert b"voice" not in data["assets/dimensions.yaml"]  # obsah není čitelný text
    monkeypatch.setattr(bundled, "DATA", data)
    quality._cache.clear()
    feature_labels._table.cache_clear()
    try:
        assert bundled.packed()
        assert bundled.names("protocols") == names
        assert {n: bundled.read_text("protocols", n) for n in names} == texts
        assert dimensions.load_dimensions() == dims
        assert dimensions.load_task_items() == axes
        assert [(p.name, p.task, p.config) for p in builtin_protocols()] == protos
        assert quality.default_checks()
        assert feature_labels._table()
    finally:
        quality._cache.clear()
        feature_labels._table.cache_clear()
