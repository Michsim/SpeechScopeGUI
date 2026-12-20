"""Normy zdravých kontrol: výběr podle věku a pohlaví, z-skóre, stavba a soubory."""

from __future__ import annotations

import math
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from speechscope_app.backend import meta
from speechscope_app.backend import norms as norms_mod
from speechscope_app.backend.norms import (
    BOTH,
    HIGHER,
    LOWER,
    Norm,
    NormInfo,
    age_histogram,
    band,
    build_norm,
    export_norm,
    import_norm,
    norm_problems,
    outdated_features,
    read_norm_file,
    task_summaries,
    trash_norm,
    user_norms,
    version_changes,
)

JIT = "acoustic.quality.perturbation.jitter_local"
HNR = "acoustic.quality.perturbation.hnr"
RATE = "acoustic.timing.speech_rate.speech_rate"


def controls_frame(n: int = 60, seed: int = 1) -> pd.DataFrame:
    """Syntetické kontroly: věk 40 až 85, střídavě ženy a muži, dvě úlohy."""
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        age = 40 + (i * 45) // (n - 1)
        sex = "f" if i % 2 == 0 else "m"
        rows.append(
            {
                "subject": f"HC{i:03d}",
                "task": "phonation",
                "age": age,
                "sex": sex,
                JIT: float(np.exp(rng.normal(math.log(0.8), 0.4))),
                HNR: float(rng.normal(20, 3)),
            }
        )
        rows.append(
            {
                "subject": f"HC{i:03d}",
                "task": "reading",
                "age": age,
                "sex": sex,
                RATE: float(rng.normal(4.2, 0.5)),
            }
        )
    return pd.DataFrame(rows)


@pytest.fixture
def norm() -> Norm:
    return Norm(NormInfo(name="Test"), controls_frame())


def test_select_age_window_and_sex(norm: Norm) -> None:
    sel = norm.select("phonation", age=64)  # výchozí ±5: 60 kontrol 40 až 85 dá v okně 15
    assert sel.window == 5 and not sel.widened and sel.n >= 15
    lo, hi = sel.age_range
    assert lo >= 59 and hi <= 69
    wide = norm.select("phonation", age=64, window=10)
    assert wide.window == 10 and not wide.widened and wide.n > sel.n
    both = norm.select("phonation", age=64, sex="m", same_sex=True)
    assert both.same_sex and both.n_female == 0 and both.n_male == both.n
    # bez věku celá norma
    whole = norm.select("phonation")
    assert whole.window is None and whole.n == 60
    # neznámé pohlaví: přepínač se tiše ignoruje
    assert not norm.select("phonation", age=64, sex="", same_sex=True).same_sex


def test_select_widens_when_few_controls() -> None:
    norm = Norm(NormInfo(name="Malá"), controls_frame(n=24))
    sel = norm.select("phonation", age=85)  # na kraji věku je v okně ±5 jen pár lidí
    assert sel.widened and sel.n >= 15 and sel.window in (10, 15, 20, None)
    sel = norm.select("phonation", age=85, window=10)  # rozšiřuje se jen nad zvolené okno
    assert sel.widened and sel.window in (15, 20, None)
    tiny = Norm(NormInfo(name="Mini"), controls_frame(n=6))
    sel = tiny.select("phonation", age=60)
    assert sel.window is None and sel.n == 6  # ani bez okna není dost, vrátí se vše


def test_score_direction_log_and_percentile(norm: Norm) -> None:
    sel = norm.select("phonation")
    worse = sel.score(JIT, 3.0, direction=HIGHER, log=True)
    assert worse is not None and worse.z > 2 and worse.percentile > 95 and worse.band == "bad"
    better = sel.score(JIT, 0.3, direction=HIGHER, log=True)
    assert better is not None and better.z < 0 and better.band == "ok"
    low_hnr = sel.score(HNR, 12.0, direction=LOWER)
    assert low_hnr is not None and low_hnr.z > 2  # nižší HNR = horší, z kladné
    assert sel.score(HNR, 20.0, direction=LOWER).band == "ok"
    assert sel.score(JIT, None) is None and sel.score(JIT, float("nan")) is None
    assert sel.score(JIT, -1.0, log=True) is None  # logaritmus záporného čísla
    assert sel.score("acoustic.nope", 1.0) is None
    assert band(0.99) == "ok" and band(1.0) == "warn" and band(2.0) == "bad"
    # strana odchylky zůstává i po otočení
    assert worse.mean == pytest.approx(sel.stats(JIT).mean) and worse.n == 60
    assert low_hnr.signed_z < 0 and worse.signed_z > 0


def test_score_both_directions(norm: Norm) -> None:
    """Směr BOTH: odchylka na kteroukoli stranu je horší, z v absolutní hodnotě."""
    sel = norm.select("reading")
    slow = sel.score(RATE, 3.0, direction=BOTH)
    fast = sel.score(RATE, 5.4, direction=BOTH)
    assert slow is not None and fast is not None
    assert slow.z > 2 and slow.signed_z < 0 and slow.band == "bad"
    assert fast.z > 2 and fast.signed_z > 0 and fast.band == "bad"
    assert slow.percentile > 95 and fast.percentile > 95
    typical = sel.score(RATE, 4.2, direction=BOTH)
    assert typical is not None and typical.z < 0.5 and typical.percentile < 40
    # kontroly: |z| po osobách, průměr nad nulou
    cz = sel.control_z(RATE, direction=BOTH)
    assert len(cz) == sel.n and (cz >= 0).all() and 0.6 < cz.mean() < 1.0
    plain = sel.control_z(RATE, direction=LOWER)
    assert abs(float(plain.mean())) < 1e-9 and float(plain.std(ddof=1)) == pytest.approx(1.0)


def test_norma_se_pocita_po_osobach_ne_po_nahravkach() -> None:
    """Víc nahrávek jedné kontroly = jedna hodnota (průměr), jako u pacienta."""
    rows = []
    for i, (a, b) in enumerate([(10.0, 14.0), (20.0, 20.0), (28.0, 32.0), (40.0, 40.0)]):
        for value in (a, b, b):  # tři nahrávky, dvě stejné
            rows.append(
                {"subject": f"HC{i}", "task": "phonation", "age": 60, "sex": "f", HNR: value}
            )
    # kontrola s jedinou nahrávkou a jedna bez hodnoty
    rows.append({"subject": "HC4", "task": "phonation", "age": 60, "sex": "f", HNR: 50.0})
    rows.append({"subject": "HC5", "task": "phonation", "age": 60, "sex": "f", HNR: float("nan")})
    sel = Norm(NormInfo(name="Osoby"), pd.DataFrame(rows)).select("phonation", min_controls=1)
    persons = pd.Series([38 / 3, 20.0, 92 / 3, 40.0, 50.0])
    stats = sel.stats(HNR)
    assert stats is not None and stats.n == 5  # osoby s hodnotou, ne 13 nahrávek
    assert stats.mean == pytest.approx(persons.mean())
    assert stats.sd == pytest.approx(persons.std(ddof=1))
    score = sel.score(HNR, 20.0, direction=LOWER)
    assert score is not None and score.n == 5
    assert score.signed_z == pytest.approx((20.0 - persons.mean()) / persons.std(ddof=1))
    assert score.percentile == pytest.approx(80.0)  # čtyři z pěti osob mají HNR ≥ 20
    # kontroly dostanou z-skóre proti témuž rozdělení: průměr 0, SD 1
    cz = sel.control_z(HNR, direction=LOWER)
    assert len(cz) == 5 and abs(float(cz.mean())) < 1e-9
    assert float(cz.std(ddof=1)) == pytest.approx(1.0)
    # logaritmus se bere až z průměru osoby
    logs = sel.values(HNR, log=True)
    assert float(logs.loc["HC0"]) == pytest.approx(math.log(38 / 3))


def test_build_norm_from_run_tables_with_aliases(tmp_path: Path) -> None:
    run = pd.DataFrame(
        {
            "file": ["a.wav", "b.wav", "c.wav", "d.wav"],
            "path": ["C:/x/a.wav", "C:/x/b.wav", "C:/x/c.wav", "C:/x/d.wav"],
            "task": ["story", "story", "story", "story"],
            "Pacient": ["HC1", "HC2", "PD1", ""],
            "Věk": ["61", "70,5", "66", "50"],
            "Pohlaví": ["Ž", "muž", "F", "M"],
            "skupina": ["HC", "HC", "PD", "HC"],
            "speechscope_version": ["0.4.0"] * 4,
            RATE: [4.1, 3.9, 2.5, 4.0],
        }
    )
    norm = build_norm([run], NormInfo(name="Vlastní"), group_column="skupina", group_value="HC")
    assert norm.tasks == ["spontaneous"]  # alias úlohy převedený
    assert norm.subjects == 2  # PD1 vyřazen skupinou, prázdný pacient vyřazen
    assert list(norm.controls.columns) == [
        "task",
        meta.SUBJECT,
        meta.AGE,
        meta.SEX,
        meta.GROUP,
        RATE,
    ]
    assert norm.controls[meta.AGE].tolist() == [61.0, 70.5]
    assert norm.controls[meta.SEX].tolist() == ["f", "m"]
    assert "path" not in norm.controls and "file" not in norm.controls
    assert norm.info.created
    problems = norm_problems(norm)
    assert any("jen 2 kontrol" in p for p in problems)

    folder = tmp_path / "norms" / "vlastni"
    norm.save(folder)
    assert (folder / "norm.yaml").is_file() and (folder / "controls.csv").is_file()
    loaded = user_norms(tmp_path / "norms")
    assert len(loaded) == 1 and loaded[0].info.name == "Vlastní" and loaded[0].subjects == 2
    assert loaded[0].path == folder and not loaded[0].builtin

    with pytest.raises(ValueError):
        build_norm([run.drop(columns=["Pacient"])], NormInfo(name="bez pacienta"))
    with pytest.raises(ValueError):
        build_norm([run], NormInfo(name="nic"), group_column="skupina", group_value="XY")


def test_norm_info_roundtrip_and_display_name() -> None:
    info = NormInfo(name="Norma", names={"en": "Norm"}, source="SAMI", library_version="0.4.0")
    data = info.to_dict()
    assert data["name_en"] == "Norm" and data["format"] == 1
    copy = NormInfo.from_dict(data)
    assert copy == info
    with pytest.raises(ValueError):
        NormInfo.from_dict({"name": "x", "format": 99})


def test_task_summaries_and_age_histogram(norm: Norm) -> None:
    summaries = task_summaries(norm)
    assert [s.task for s in summaries] == ["phonation", "reading"]  # pořadí úloh knihovny
    phon = summaries[0]
    assert phon.subjects == 60 and phon.female == 30 and phon.male == 30
    assert phon.age_range == (40.0, 85.0) and phon.columns == 2
    assert summaries[1].columns == 1
    bins = age_histogram(norm)
    assert bins[0][0] == 40 and bins[-1][0] == 80 and sum(n for _s, n in bins) == 60
    assert age_histogram(Norm(NormInfo(name="x"), norm.controls.drop(columns=["age"]))) == []


def test_export_import_and_trash(tmp_path: Path, norm: Norm, monkeypatch) -> None:
    norm.info = NormInfo(name="Zdravé kontroly", source="SAMI")
    target = export_norm(norm, tmp_path / "out" / "kontroly.ssnorm")
    folder = tmp_path / "norms"
    first = import_norm(target, folder)
    second = import_norm(target, folder)  # podruhé vedle, nepřepíše
    assert first.path == folder / "zdrave-kontroly" and second.path == folder / "zdrave-kontroly-2"
    loaded = user_norms(folder)
    assert len(loaded) == 2 and loaded[0].subjects == 60 and loaded[0].info.source == "SAMI"

    broken = tmp_path / "rozbita.ssnorm"
    broken.write_text("není zip", encoding="utf-8")
    with pytest.raises(ValueError):
        read_norm_file(broken)
    with zipfile.ZipFile(tmp_path / "pul.ssnorm", "w") as zf:
        zf.writestr("norm.yaml", "name: jen popis\n")
    with pytest.raises(ValueError):
        read_norm_file(tmp_path / "pul.ssnorm")

    trashed: list[Path] = []
    monkeypatch.setattr(norms_mod, "send_to_trash", trashed.append)
    trash_norm(first)
    assert trashed == [first.path]
    first.builtin = True
    with pytest.raises(ValueError):
        trash_norm(first)


def test_feature_versions_roundtrip_outdated_and_changes() -> None:
    info = NormInfo(name="N", feature_versions={"phonation": {"acoustic.quality.cpp": "1.2"}})
    assert NormInfo.from_dict(info.to_dict()) == info
    assert "feature_versions" not in NormInfo(name="N").to_dict()
    assert (
        NormInfo.from_dict({"name": "N", "feature_versions": {"phonation": "x"}}).feature_versions
        == {}
    )
    n = Norm(info, controls_frame())
    assert outdated_features(n, {"acoustic.quality.cpp": "1.3", "jina": "9"}) == [
        ("phonation", "acoustic.quality.cpp", "1.2", "1.3")
    ]
    assert outdated_features(n, {"acoustic.quality.cpp": "1.2"}) == []
    assert outdated_features(n, {}) == []  # bez katalogu se nic nehlásí
    assert version_changes({"a": "1.3", "b": "1"}, {"a": "1.2", "c": "2"}) == {"a": ("1.3", "1.2")}


def test_vyrazene_nahravky_kontrol_se_nevybiraji(tmp_path: Path) -> None:
    """Vyřazení nahrávky (kontrola × úloha) přežije uložení i export, řádek zůstává."""
    from speechscope_app.backend.norms import Excluded, control_quality, quality_problems

    frame = controls_frame()
    frame["acoustic.recording.duration.total"] = frame["task"].map(
        {"phonation": 8.0, "reading": 40.0}
    )
    frame.loc[0, "acoustic.recording.duration.total"] = 1.5  # HC000 fonace nepoužitelná
    frame.loc[2, "acoustic.recording.duration.total"] = 3.0  # HC001 fonace podezřelá
    norm = Norm(NormInfo(name="Q"), norms_mod.normalize_controls(frame))
    problems = quality_problems(norm)
    assert [(c.subject, c.task, c.level) for c in problems] == [
        ("HC000", "phonation", "bad"),
        ("HC001", "phonation", "warn"),
    ]
    assert len(control_quality(norm)) == len(frame)
    before = norm.select("phonation").frame
    assert "HC000" in set(before["subject"])

    norm.set_excluded([Excluded("HC000", "phonation", "délka 1.5 s")])
    after = norm.select("phonation").frame
    assert "HC000" not in set(after["subject"]) and len(after) == len(before) - 1
    assert "HC000" in set(norm.select("reading").frame["subject"])  # jen ta nahrávka
    assert len(norm.controls) == len(frame)  # řádek v normě zůstává
    summary = {s.task: s for s in norms_mod.task_summaries(norm)}
    assert summary["phonation"].excluded == 1 and summary["reading"].excluded == 0
    assert summary["phonation"].subjects == 59
    assert quality_problems(norm)[0].excluded

    norm.save(tmp_path / "q")
    loaded = Norm.load(tmp_path / "q")
    assert [e.key for e in loaded.info.excluded] == [("HC000", "phonation")]
    assert loaded.info.excluded[0].reason == "délka 1.5 s"
    assert "HC000" not in set(loaded.select("phonation").frame["subject"])
    exported = norms_mod.read_norm_file(norms_mod.export_norm(loaded, tmp_path / "q.ssnorm"))
    assert [e.key for e in exported.info.excluded] == [("HC000", "phonation")]
    assert not norms_mod.has_quality_data(Norm(NormInfo(name="x"), controls_frame()))
