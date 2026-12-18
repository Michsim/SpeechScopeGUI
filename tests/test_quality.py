"""Kontrola kvality nahrávek: prahy z `assets/quality.yaml` nad řádkem tabulky."""

from __future__ import annotations

from pathlib import Path

from speechscope_app.backend import quality
from speechscope_app.backend.protocol import Protocol, builtin_protocols
from speechscope_app.backend.tasks import CustomTask, registry


def _row(**values) -> dict:
    return {"task": "phonation", **values}


def test_prahy_jsou_pribalene_a_pokryvaji_vsechny_ulohy() -> None:
    checks = quality.load_checks()
    assert checks
    for task in ("phonation", "ddk", "reading", "spontaneous"):
        assert any(task in c.tasks for c in checks)
    assert quality.min_duration("phonation") == 5
    assert quality.min_duration("spontaneous") == 60
    assert quality.min_duration("neznama") is None
    for check in checks:
        assert (check.bad < check.warn) if check.kind == "min" else (check.bad > check.warn)


def test_fonace_kratka_a_znela_cast() -> None:
    ok = quality.assess(
        _row(
            **{
                "acoustic.recording.duration.total": 8.0,
                "acoustic.recording.duration.voiced": 6.0,
                "acoustic.recording.snr.snr_db": 30.0,
                "acoustic.recording.clipping.fraction": 0.0,
            }
        ),
        "phonation",
    )
    assert ok == [] and quality.level_of(ok) == ""
    issues = quality.assess(
        _row(
            **{
                "acoustic.recording.duration.total": 8.0,
                "acoustic.recording.duration.voiced": 3.1,
                "acoustic.recording.snr.snr_db": 8.0,
            }
        ),
        "phonation",
    )
    assert [i.check.key for i in issues] == ["snr", "phonation_voiced"]  # horší napřed
    assert [i.level for i in issues] == [quality.BAD, quality.WARN]
    assert quality.level_of(issues) == quality.BAD
    assert "3.1 s < 5 s" in issues[1].text() and "8 dB < 10 dB" in issues[0].text()


def test_chybejici_sloupec_se_preskoci_a_poznamka_je_upozorneni() -> None:
    assert quality.assess({"task": "reading"}, "reading") == []
    issues = quality.assess(
        {"notes": "acoustic.quality.cpp=málo znělé řeči; acoustic.pitch.f0=nic"}, "reading"
    )
    assert len(issues) == 1 and issues[0].check.key == quality.NOTES_KEY
    assert issues[0].level == quality.WARN
    assert "acoustic.quality.cpp, acoustic.pitch.f0" in issues[0].text()
    assert quality.assess({"notes": float("nan")}, "reading") == []


def test_ddk_a_spontanni_slova_a_prebuzeni() -> None:
    ddk = quality.assess({"acoustic.ddk.count.triplets": 2}, "ddk")
    assert ddk and ddk[0].level == quality.BAD and "2 < 6" in ddk[0].text()
    for triplets, level in ((5, quality.BAD), (6, quality.WARN), (7, quality.WARN), (8, "")):
        row = {"acoustic.ddk.count.triplets": triplets}
        assert quality.level_of(quality.assess(row, "ddk")) == level
    words = quality.assess({"acoustic.timing.speech_rate.word_count": 70}, "spontaneous")
    assert [i.level for i in words] == [quality.WARN]
    assert quality.assess({"acoustic.timing.speech_rate.word_count": 70}, "reading") == []
    clip = quality.assess({"acoustic.recording.clipping.fraction": 2.5}, "reading")
    assert clip[0].level == quality.BAD and "2.5 % > 1 %" in clip[0].text()


def test_vlastni_uloha_se_kontroluje_podle_zakladni() -> None:
    registry().register(CustomTask(key="popis", name="Popis obrázku", base="spontaneous"))
    issues = quality.assess({"acoustic.recording.duration.total": 20}, "popis")
    assert issues and issues[0].check.key == "spontaneous_total"
    assert quality.min_duration("popis") == 60


def test_vlastni_soubor_prahu_ma_prednost(tmp_path: Path) -> None:
    custom = tmp_path / "quality.yaml"
    custom.write_text(
        "format: 1\nchecks:\n  - key: x\n    column: acoustic.recording.duration.total\n"
        "    tasks: [phonation]\n    kind: min\n    warn: 10\n    bad: 1\n    name: Délka\n",
        encoding="utf-8",
    )
    checks = quality.load_checks(custom)
    assert [c.key for c in checks] == ["x"]
    assert (
        quality.assess({"acoustic.recording.duration.total": 8}, "phonation", checks)[0].level
        == quality.WARN
    )
    assert quality.load_checks(tmp_path / "neni.yaml") == quality.default_checks()


def test_feature_kvality_pro_beh() -> None:
    names = {"acoustic.recording.duration", "acoustic.recording.snr", "acoustic.ddk.count"}
    assert quality.quality_features("phonation", names) == [
        "acoustic.recording.duration",
        "acoustic.recording.snr",
    ]
    assert quality.quality_features("ddk", names)[-1] == "acoustic.ddk.count"
    assert quality.quality_features("phonation", set()) == []  # starší knihovna bez nich


def test_protokol_s_domenou_prida_feature_kvality_pres_vzor(tmp_path: Path) -> None:
    proto = Protocol(name="x", task="phonation", domain="acoustic")
    req = proto.to_request(
        [tmp_path / "a.wav"],
        out=tmp_path / "f.csv",
        work_dir=tmp_path,
        config_path=None,
        extra_features=["acoustic.recording.snr"],
    )
    assert req.features == ["acoustic.*", "acoustic.recording.snr"] and req.domain is None
    proto = Protocol(name="y", task="phonation", features=["acoustic.pitch.f0"])
    req = proto.to_request(
        [tmp_path / "a.wav"],
        out=tmp_path / "f.csv",
        work_dir=tmp_path,
        config_path=None,
        extra_features=["acoustic.pitch.f0", "acoustic.recording.snr"],
    )
    assert req.features == ["acoustic.pitch.f0", "acoustic.recording.snr"]
    plain = proto.to_request(
        [tmp_path / "a.wav"], out=tmp_path / "f.csv", work_dir=tmp_path, config_path=None
    )
    assert plain.features == ["acoustic.pitch.f0"]


def test_protokol_vse_bez_vyberu_zustane_vse(tmp_path: Path) -> None:
    """Bez výběru i domény = všechno pro úlohu; kvalita se nepřidá, jinak by z „všeho“
    byla jen kvalita (chyba 31. 10. 2026: Spontánní řeč, akustika i lingvistika)."""
    proto = Protocol(name="vše", task="spontaneous")
    req = proto.to_request(
        [tmp_path / "a.wav"],
        out=tmp_path / "f.csv",
        work_dir=tmp_path,
        config_path=None,
        extra_features=["acoustic.recording.snr", "acoustic.recording.duration"],
    )
    assert req.features == [] and req.domain is None
    bundled = next(p for p in builtin_protocols() if not p.features and not p.domain)
    req = bundled.to_request(
        [tmp_path / "a.wav"],
        out=tmp_path / "f.csv",
        work_dir=tmp_path,
        config_path=None,
        extra_features=["acoustic.recording.snr"],
    )
    assert req.features == []


def test_upravy_prahu_se_ukladaji_jako_odchylky(tmp_path: Path) -> None:
    from dataclasses import replace

    path = tmp_path / "quality.yaml"
    quality.use_user_file(path)
    checks = quality.load_checks()
    assert checks == quality.default_checks()
    changed = [replace(c, warn=4.0) if c.key == "phonation_voiced" else c for c in checks]
    changed = [replace(c, enabled=False) if c.key == "clipping" else c for c in changed]
    assert quality.save_checks(changed) == path
    text = path.read_text(encoding="utf-8")
    assert "phonation_voiced" in text and "clipping" in text and "snr" not in text
    quality.use_user_file(path)  # nové načtení
    loaded = {c.key: c for c in quality.load_checks()}
    assert loaded["phonation_voiced"].warn == 4.0 and not loaded["clipping"].enabled
    # vypnutá kontrola se nehlásí, upravený práh platí
    row = {
        "acoustic.recording.duration.voiced": 4.5,
        "acoustic.recording.clipping.fraction": 5.0,
    }
    assert quality.assess(row, "phonation") == []
    # bez odchylek se soubor smaže a platí přibalené
    assert quality.save_checks(quality.default_checks()) is None and not path.exists()
    assert quality.load_checks() == quality.default_checks()


def test_validace_prahu() -> None:
    from dataclasses import replace

    voiced = next(c for c in quality.default_checks() if c.key == "phonation_voiced")
    assert quality.validate(voiced) == ""
    assert "nejvýš" in quality.validate(replace(voiced, bad=6))
    clip = next(c for c in quality.default_checks() if c.key == "clipping")
    assert "aspoň" in quality.validate(replace(clip, bad=0.05))


def test_vadny_soubor_prahu_da_vychozi(tmp_path: Path) -> None:
    path = tmp_path / "quality.yaml"
    path.write_text("overrides: [nesmysl", encoding="utf-8")
    assert quality.load_checks(path) == quality.default_checks()


SNR_NOTE = (
    "acoustic.recording.snr=odstup od šumu nelze změřit: ticha před hlasem a za ním je jen 0.05 s"
)


def test_nemeritelny_odstup_od_sumu_neni_problem() -> None:
    """Knihovna 17. 12. 2026 (SNR 1.1): oříznutá fonace odstup nemá, není to vada nahrávky."""
    assert quality.assess({"notes": SNR_NOTE}, "phonation") == []
    assert quality.problem_notes(SNR_NOTE) == ""
    assert quality.snr_unmeasured(SNR_NOTE).startswith("odstup od šumu nelze změřit")
    both = f"acoustic.quality.cpp=málo; ještě něco; {SNR_NOTE}"
    issues = quality.assess({"notes": both}, "phonation")
    assert [i.detail for i in issues] == ["acoustic.quality.cpp"]
    assert quality.problem_notes(both) == "acoustic.quality.cpp=málo; ještě něco"
    # pád feature se schovat nesmí
    crash = "acoustic.recording.snr=neočekávaná chyba: x"
    assert quality.assess({"notes": crash}, "phonation") and not quality.snr_unmeasured(crash)
    assert quality.snr_unmeasured(float("nan")) == "" and quality.problem_notes(None) == ""


def test_hodnoty_ukazou_nelze_zmerit(qtbot, fake_library) -> None:  # noqa: ANN001
    import pandas as pd
    from PySide6.QtCore import Qt

    from speechscope_app.ui.recording_detail import RecordingDetailDialog
    from speechscope_app.ui.widgets.values_table import STATUS, ValuesModel, problem_mask

    frame = pd.DataFrame(
        {
            "file": ["a.wav", "b.wav"],
            "task": ["phonation"] * 2,
            quality.SNR_COLUMN: [float("nan"), 30.0],
            "notes": [SNR_NOTE, None],
        }
    )
    assert not problem_mask(frame, "notes").any()
    catalog = fake_library.features("phonation")
    model = ValuesModel(frame, catalog)
    snr = model.position(quality.SNR_COLUMN)
    assert model.index(0, snr).data() == "nelze změřit"
    assert "ticha před hlasem" in model.index(0, snr).data(Qt.ItemDataRole.ToolTipRole)
    assert model.index(1, snr).data().startswith("30")
    assert model.index(0, model.position(STATUS)).data() == "hotovo"
    dialog = RecordingDetailDialog(frame.iloc[0].to_dict(), catalog)
    qtbot.addWidget(dialog)
    value = dialog.tree.topLevelItem(0).child(0).child(0)
    assert value.text(1) == "nelze změřit"


def test_fonace_pod_tri_sekundy_je_nepouzitelna() -> None:
    """Soubor pod 3 s knihovna (provider phonation_f0) nehodnotí."""
    for total, level in ((2.9, quality.BAD), (3.0, quality.WARN), (4.9, quality.WARN), (5.0, "")):
        row = {"acoustic.recording.duration.total": total}
        assert quality.level_of(quality.assess(row, "phonation")) == level
