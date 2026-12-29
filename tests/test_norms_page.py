"""Stránka Normy: seznam a detail, export, import a smazání, napojení na Hodnocení."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot
from test_norms import controls_frame

from speechscope_app.backend import norms as norms_mod
from speechscope_app.backend import tasks
from speechscope_app.backend.norms import Norm, NormInfo
from speechscope_app.backend.settings import AppSettings
from speechscope_app.ui.main_window import PAGE_ENV, PAGE_NORMS, PAGE_PROTOCOLS, MainWindow


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppSettings:
    monkeypatch.setattr(
        "speechscope_app.backend.settings.app_data_dir", lambda: tmp_path / "appdata"
    )
    s = AppSettings(tmp_path / "settings.ini")
    s.use_fake_library = True
    s.models_dir = tmp_path / "models"
    s.work_root = tmp_path / "work"
    return s


def test_norms_page_lists_exports_imports_and_deletes(
    qtbot: QtBot, settings: AppSettings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    small = controls_frame(n=12)  # málo kontrol: varování
    Norm(NormInfo(name="Malá norma", source="SAMI"), small).save(settings.norms_dir() / "mala")
    Norm(
        NormInfo(name="Zdravé kontroly", conditions="tichá místnost", created="2026-10-28"),
        controls_frame(),
    ).save(settings.norms_dir() / "zdrave")

    window = MainWindow(settings)
    qtbot.addWidget(window)
    assert window.nav_labels[PAGE_NORMS] == "Normy"
    assert PAGE_PROTOCOLS < PAGE_NORMS < PAGE_ENV  # dole mezi Protokoly a Prostředím
    window.nav.setCurrentRow(PAGE_NORMS)
    page = window.norms_page
    assert page.count() == 2 and page.empty.isHidden()
    assert page.card(0).title.text() == "Malá norma" and page.card(0).pill.text() == "varování: 2"
    assert page.card(1).pill.text() == "připravená"
    # přehled = tabulka řádků, detail až po dvojkliku nebo Enter (21. 12. 2026)
    table = page.norm_table
    assert not page.in_detail() and table.rowCount() == 2
    assert table.item(0, 0).text() == "Malá norma" and table.item(0, 1).text() == "varování: 2"
    assert table.item(1, 1).text() == "připravená" and table.item(1, 7).text() == "28. 10. 2026"
    assert table.item(1, 2).text() == str(page._norms[1].subjects)
    page.open_row(1)
    assert page.in_detail() and page.header.title.text() == "Zdravé kontroly"
    page.step(-1)
    assert page.header.title.text() == "Malá norma" and table.currentRow() == 0
    page.show_overview()
    assert not page.in_detail()
    assert "60 osob · 40 až 85 let · úlohy: 2" in page.card(1).detail.text()
    assert "vznikla 28. 10. 2026" in page.card(1).detail.text()

    # detail: varování u malé normy, tabulka po úlohách
    assert page.current().info.name == "Malá norma"
    assert not page.problems.isHidden() and "jen 12 kontrol" in page.problems.text()
    assert page.table.rowCount() == 2 and page.table.item(0, 0).text().startswith("Fonace")
    assert page.table.item(0, 1).text() == "12" and page.table.item(0, 2).text() == "6 / 6"
    page.list.setCurrentRow(1)
    assert page.problems.isHidden() and page.header.title.text() == "Zdravé kontroly"
    assert "Podmínky: tichá místnost" in page.header.subtitle.text()
    assert page.table.item(0, 3).text() == "40 až 85" and page.histogram.bins()[0] == (40, 14)
    assert page.delete_btn.isEnabled() and page.export_btn.isEnabled()

    # export a import: kopie vedle, Hodnocení ji hned nabízí
    target = page.export_to(tmp_path / "zdrave.ssnorm")
    assert target is not None and target.is_file()
    imported = page.import_from(target)
    assert imported is not None and imported.path == settings.norms_dir() / "zdrave-kontroly"
    assert page.count() == 3 and page.current().path == imported.path
    assert window.assessment_page.norm_combo.count() == 3 + 1  # + „žádná norma“

    # smazání do Koše (v testu natrvalo)
    monkeypatch.setattr(norms_mod, "send_to_trash", shutil.rmtree)
    assert page.delete_current(confirm=False)
    assert page.count() == 2 and not imported.path.exists()
    assert window.assessment_page.norm_combo.count() == 2 + 1


def test_new_norm_wizard_runs_batches_and_builds_norm(
    qtbot: QtBot, settings: AppSettings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "kontroly"
    for folder, names in (
        ("fonace", ["HC01_a.wav", "HC02_a.wav", "HC03_a.wav"]),
        ("ddk", ["HC01_b.wav", "HC02_b.wav"]),
    ):
        (data / folder).mkdir(parents=True)
        for name in names:
            (data / folder / name).write_bytes(b"RIFF")
    (data / "vek.csv").write_text("subject;age;sex\nHC01;64;m\nHC02;70;f\n", encoding="utf-8")
    before = {p.name for p in data.rglob("*")}

    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.nav.setCurrentRow(PAGE_NORMS)
    page = window.norms_page
    assert page.count() == 0 and page.new_btn.isEnabled()

    dialog = window.make_new_norm_dialog()
    qtbot.addWidget(dialog)
    assert dialog.step() == 0 and not dialog.next_btn.isEnabled()  # bez jména a složek
    dialog.name.setText("Zdravé kontroly")
    dialog.set_folder("phonation", data / "fonace")
    dialog.set_folder("ddk", data / "ddk")
    assert dialog.rows["phonation"].count.text() == "3 ✓"
    assert not dialog.rows["phonation"].protocol.isEnabled()  # klinik: jen přibalený
    assert dialog.next_btn.isEnabled() and "nahrávek: 5" in dialog.hint.text()
    dialog.go_next()
    # bez manifestu se nic neodhaduje: volba manifest, nebo nouzově z názvu souboru
    assert dialog.step() == 1 and dialog.table.rowCount() == 0
    assert dialog.names_box.isVisibleTo(dialog) and not dialog.next_btn.isEnabled()
    assert len(dialog.loose()) == 5 and dialog.loose_box.isVisibleTo(dialog)
    dialog.set_from_names(True)
    assert dialog.table.rowCount() == 3 and dialog.source_pill.text() == "odhad z názvu souboru"
    assert "HC01_a.wav → HC01" in dialog.example.text()
    assert dialog.table.item(0, 4).text() == "z názvu"
    assert dialog.load_controls_csv(data / "vek.csv") == 2
    dialog.set_age("HC03", 58)
    controls = dialog.controls()
    assert controls["HC01"].age == 64 and controls["HC02"].sex == "f"
    assert controls["HC03"].age == 58 and controls["HC03"].sex == ""
    assert "chybí pohlaví" in dialog.table.item(2, 5).text()
    assert "bez DDK" in dialog.table.item(2, 5).text()
    assert "odhadnutých z názvu" in dialog.warnings.text()
    # dva kroky: souhrn v patičce a varování pod kontrolami (dřív krok 3 Souhrn)
    assert dialog.summary.figures()[:2] == ["3 kontrol", "5 nahrávek"]
    assert dialog.next_btn.text() == "Spustit"
    assert not dialog.warnings.isHidden() and "Čtení se vynechá" in dialog.warnings.text()
    plan = dialog.plan()
    assert [t.task for t in plan.tasks] == ["phonation", "ddk"]
    assert plan.info.controls_from == "name"

    # Spustit: dávky do fronty, rozpracovaná norma na stránce Normy
    assert window.start_norm(plan) == 2
    assert page.count() == 1 and page.current_plan() is not None
    assert "počítá se" in page.card(0).pill.text()
    qtbot.waitUntil(lambda: (plan.folder / "norm.yaml").is_file(), timeout=30000)
    qtbot.waitUntil(lambda: not window.run_page.runner.running, timeout=10000)
    page.reload()
    assert page.count() == 1 and page.current() is not None
    norm = page.current()
    assert norm.subjects == 3 and norm.tasks == ["ddk", "phonation"]
    assert norm.info.protocols == {"phonation": "Fonace, základní", "ddk": "DDK, základní"}
    people = norm.controls.drop_duplicates("subject").set_index("subject")
    assert people.loc["HC02", "age"] == 70 and people.loc["HC02", "sex"] == "f"
    assert window.assessment_page.norm_combo.count() == 1 + 1
    runs = [r for r in window.results_page.history.all_runs() if r.norm]
    assert len(runs) == 2 and all(r.norm == str(plan.folder) for r in runs)
    history = window.results_page.history
    history.refresh()
    cards = [history.card(i) for i in range(history.count())]
    assert all(c.norm_pill.text() == "norma" and "kontroly normy" in c.detail.text() for c in cards)
    window.assessment_page.refresh()
    assert window.assessment_page.count() == 0  # kontroly normy nejsou pacienti
    assert {p.name for p in data.rglob("*")} == before  # do složek s nahrávkami nic


def test_pending_norm_build_resume_and_discard(
    qtbot: QtBot, settings: AppSettings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_norm_build import make_plan

    plan = make_plan(tmp_path)
    plan.folder = settings.norms_dir() / "kontroly"
    plan.save()
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.nav.setCurrentRow(PAGE_NORMS)
    page = window.norms_page
    assert page.count() == 1 and page.current_plan() is not None
    assert page.card(0).pill.text() == "dávky 0 z 2" and not page.plan_detail.isHidden()
    assert page.plan_table.rowCount() == 2 and page.plan_table.item(0, 3).text() == "čeká"
    assert not page.build_btn.isEnabled() and page.resume_btn.isEnabled()
    assert not window.build_norm(plan.folder)  # nic hotového

    monkeypatch.setattr("speechscope_app.ui.main_window.send_to_trash", shutil.rmtree)
    assert window.discard_norm(plan.folder, confirm=False)
    assert page.count() == 0 and not plan.folder.exists()


def test_norms_page_empty(qtbot: QtBot, settings: AppSettings) -> None:
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.nav.setCurrentRow(PAGE_NORMS)
    page = window.norms_page
    assert page.count() == 0 and not page.empty.isHidden() and page.detail.isHidden()
    assert "stránce Normy" in window.assessment_page.no_norm.text()


def test_new_norm_wizard_with_custom_task(
    qtbot: QtBot, settings: AppSettings, tmp_path: Path
) -> None:
    """Vlastní úloha v kroku 1: řádek s podtitulkem, dávka jako základní úloha, norma
    si klíč zapíše do tabulky kontrol i do norm.yaml a registr ji uloží pro příště."""
    data = tmp_path / "data"
    for folder in ("fonace", "obrazek"):
        (data / folder).mkdir(parents=True)
        for name in ("HC01_a.wav", "HC02_a.wav"):
            (data / folder / name).write_bytes(b"RIFF")
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.nav.setCurrentRow(PAGE_NORMS)
    page = window.norms_page
    dialog = window.make_new_norm_dialog()
    qtbot.addWidget(dialog)
    dialog.name.setText("Obrázky")
    dialog.set_folder("phonation", data / "fonace")
    obrazek = tasks.CustomTask("popis-obrazku", "Popis obrázku", "phonation", "Fonace, základní")
    row = dialog.add_custom_task(obrazek)
    assert row.label.text() == "Popis obrázku" and "jako Fonace" in row.sub.text()
    assert row.current_protocol() is not None and row.current_protocol().task == "phonation"
    assert dialog.rows["popis-obrazku"] is row and row.remove.isVisibleTo(dialog)
    extra = dialog.add_custom_task(tasks.CustomTask("zpev", "Zpěv", "reading"))
    dialog.remove_custom_task("zpev")
    assert "zpev" not in dialog.rows and extra.widget.isHidden()
    dialog.set_folder("popis-obrazku", data / "obrazek")
    assert "úloh: 2" in dialog.hint.text()
    dialog.go_next()
    dialog.set_from_names(True)
    assert dialog.step() == 1 and dialog.table.rowCount() == 2
    dialog.set_age("HC01", 60)
    dialog.set_age("HC02", 70)
    plan = dialog.plan()
    assert [t.task for t in plan.tasks] == ["phonation", "popis-obrazku"]
    assert plan.tasks[1].proto().task == "phonation"  # knihovna dostane základní úlohu
    assert [t.key for t in plan.info.custom_tasks] == ["popis-obrazku"]
    assert settings.tasks_file().is_file() and tasks.registry().get("popis-obrazku") is not None

    assert window.start_norm(plan) == 2
    qtbot.waitUntil(lambda: (plan.folder / "norm.yaml").is_file(), timeout=30000)
    qtbot.waitUntil(lambda: not window.run_page.runner.running, timeout=10000)
    page.reload()
    norm = page.current()
    assert norm is not None and norm.tasks == ["phonation", "popis-obrazku"]
    assert norm.info.protocols["popis-obrazku"] == "Fonace, základní"
    assert norm.info.custom_tasks[0].name == "Popis obrázku"
    assert "Popis obrázku" in page.table.item(1, 0).text()
    # běh dávky je v historii pod vlastním jménem
    runs = window.results_page.history
    assert any("Popis obrázku" in runs.card(i).title.text() for i in range(runs.count()))


def test_norms_page_warns_about_changed_feature_versions(
    qtbot: QtBot, settings: AppSettings
) -> None:
    Norm(
        NormInfo(
            name="Stará",
            feature_versions={
                "phonation": {"acoustic.quality.cpp": "1.2"},
                "reading": {"acoustic.quality.cpp": "1.2", "acoustic.pitch.f0": "1.3"},
            },
        ),
        controls_frame(),
    ).save(settings.norms_dir() / "stara")
    window = MainWindow(settings)
    qtbot.addWidget(window)
    page = window.norms_page
    assert page.current().info.name == "Stará"
    text = page.problems.text()  # faleška má CPP 1.4 a F0 1.3
    assert not page.problems.isHidden()
    assert "acoustic.quality.cpp 1.2 \u2192 1.4 (Fonace, Čtení)" in text
    assert "f0" not in text and "spočítat znovu" in text


def test_recompute_norm_reruns_batches_and_overwrites(
    qtbot: QtBot, settings: AppSettings, tmp_path: Path
) -> None:
    from test_norm_build import make_plan

    plan = make_plan(tmp_path)
    plan.folder = settings.norms_dir() / "kontroly"
    plan.tasks = plan.tasks[:1]  # jen fonace, DDK v plánu nemá nahrávky
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.nav.setCurrentRow(PAGE_NORMS)
    page = window.norms_page
    assert window.start_norm(plan) == 1
    qtbot.waitUntil(lambda: (plan.folder / "norm.yaml").is_file(), timeout=30000)
    qtbot.waitUntil(lambda: not window.run_page.runner.running, timeout=10000)
    page.reload()
    first = page.current()
    assert first is not None and first.info.feature_versions["phonation"]
    assert page.recompute_btn.isEnabled() and "přepíše" in page.recompute_btn.toolTip()
    history = window.results_page.history
    history.refresh()
    assert len([r for r in history.all_runs() if r.norm]) == 1

    # přepočet: norma je zase rozpracovaná, stará zůstává, pak se přepíše
    assert window.recompute_norm(plan.folder, confirm=False) == 1
    assert page.current_plan() is not None and "přepočítává se" in page.card(0).pill.text()
    assert "Přepočet normy" in page.plan_header.subtitle.text()
    assert page.discard_btn.text() == "Zrušit přepočet…"
    assert window.assessment_page.norm_combo.count() == 1 + 1  # stará norma dál použitelná
    qtbot.waitUntil(lambda: not window.run_page.runner.running, timeout=30000)
    from speechscope_app.backend.norm_build import load_plan

    qtbot.waitUntil(lambda: not load_plan(plan.folder).recomputing, timeout=5000)
    page.reload()
    assert page.count() == 1 and page.current_plan() is None and page.current() is not None
    history.refresh()
    assert len([r for r in history.all_runs() if r.norm]) == 2
    assert not page.recompute_btn.toolTip().startswith("Chybí")

    # zrušení přepočtu bez běžící dávky: norma zůstane
    plan_now = norms_mod.Norm.load(plan.folder)
    load_plan(plan.folder).reset_for_recompute()
    page.reload()
    assert page.current_plan() is not None
    assert window.discard_norm(plan.folder, confirm=False)
    assert page.current_plan() is None and page.current().info.name == plan_now.info.name
    assert not load_plan(plan.folder).recomputing

    # chybějící nahrávka: tlačítko neaktivní s důvodem, přepočet odmítne
    (tmp_path / "fonace" / "HC01_a.wav").unlink()
    page.reload()
    assert not page.recompute_btn.isEnabled() and "Chybí 1" in page.recompute_btn.toolTip()
    assert window.recompute_norm(plan.folder, confirm=False) == 0

    # norma bez plánu (import): přepočítat nejde
    Norm(NormInfo(name="Importovaná"), controls_frame()).save(settings.norms_dir() / "import")
    page.reload()
    assert page.select(settings.norms_dir() / "import")
    assert not page.recompute_btn.isEnabled() and "uložené zdroje" in page.recompute_btn.toolTip()


def _quality_norm(folder: Path) -> Path:
    """Vlastní norma s plánem a sloupci kvality; HC000 fonace nepoužitelná, HC001 podezřelá."""
    from test_norms import controls_frame as frame_of

    frame = frame_of()
    frame["acoustic.recording.duration.total"] = frame["task"].map(
        {"phonation": 8.0, "reading": 40.0}
    )
    frame.loc[0, "acoustic.recording.duration.total"] = 1.5
    frame.loc[2, "acoustic.recording.duration.total"] = 3.0
    path = folder / "kontroly-q"
    Norm(NormInfo(name="Kontroly Q"), norms_mod.normalize_controls(frame)).save(path)
    (path / "plan.json").write_text("{}", encoding="utf-8")  # vlastní, přepočitatelná
    return path


def test_norm_quality_warning_dialog_and_exclusion(qtbot: QtBot, settings: AppSettings) -> None:
    """Normy: varování o kvalitě kontrol, dialog vyřadí jen nepoužitelné, nic samo."""
    path = _quality_norm(settings.norms_dir())
    window = MainWindow(settings)
    qtbot.addWidget(window)
    page = window.norms_page
    assert page.select(path)
    card = page.card(page.list.currentRow())
    assert not card.quality_pill.isHidden() and card.quality_pill.text() == "kvalita: 2"
    assert not page.quality_box.isHidden()
    assert "2 nahrávek kontrol neprošlo" in page.quality_text.text()
    assert "HC0" not in page.quality_text.text()  # které to jsou, ukáže až dialog

    dialog = page.make_quality_dialog()
    qtbot.addWidget(dialog)
    assert dialog.editable and dialog.table.rowCount() == 2  # jen problémové
    assert dialog.excluded() == []  # nic samo
    assert dialog.exclude_bad() == 1
    assert [e.key for e in dialog.excluded()] == [("HC000", "phonation")]
    assert "délka nahrávky 1.5 s < 3 s" in dialog.excluded()[0].reason
    dialog.all_rows.click()
    assert dialog.table.rowCount() == 120
    page.save_excluded(dialog.norm, dialog.excluded())

    norm = page.current()
    assert [e.key for e in norm.info.excluded] == [("HC000", "phonation")]
    assert Norm.load(path).info.excluded[0].subject == "HC000"
    card = page.card(page.list.currentRow())
    assert card.quality_pill.text() == "kvalita: 1"
    assert "Vyřazeno z normy: 1 nahrávek." in page.quality_text.text()
    assert page.table.item(0, 5).text() == "1"  # fonace: vyřazeno 1
    # vrátit zpět
    dialog = page.make_quality_dialog()
    qtbot.addWidget(dialog)
    assert dialog.table.rowCount() == 2  # vyřazená zůstává vidět
    dialog.set_use(("HC000", "phonation"), True)
    page.save_excluded(dialog.norm, dialog.excluded())
    assert page.current().info.excluded == []


def test_imported_norm_quality_is_read_only(qtbot: QtBot, settings: AppSettings) -> None:
    path = _quality_norm(settings.norms_dir())
    (path / "plan.json").unlink()  # jako importovaná: bez plánu
    window = MainWindow(settings)
    qtbot.addWidget(window)
    page = window.norms_page
    assert page.select(path)
    dialog = page.make_quality_dialog()
    qtbot.addWidget(dialog)
    assert not dialog.editable and not dialog.exclude_bad_btn.isVisibleTo(dialog)
    dialog.set_use(("HC000", "phonation"), False)
    assert dialog.excluded() == []


def test_quality_thresholds_dialog_saves_and_refreshes(qtbot: QtBot, settings: AppSettings) -> None:
    """Prahy kvality: změna se uloží jako odchylka a Normy hned počítají podle ní."""
    from speechscope_app.backend import quality

    path = _quality_norm(settings.norms_dir())
    window = MainWindow(settings)
    qtbot.addWidget(window)
    page = window.norms_page
    assert page.select(path)
    dialog = window.make_quality_dialog()
    qtbot.addWidget(dialog)
    assert dialog.changes() == 0 and not dialog.reset_btn.isEnabled()
    dialog.set_values("phonation_total", warn=2.5)  # 3 s už není podezřelých
    assert dialog.changes() == 1 and dialog.note_text("phonation_total") == "výchozí 5"
    field = dialog._spin("phonation_total", dialog.COL_WARN)
    assert field.text() == "2.5" and field.unit.text() == "s"  # tečka, jednotka uvnitř
    field.set_text("abc")  # nečitelné: hodnota zůstane, pole se vrátí
    assert field.value() == 2.5 and field.text() == "2.5"
    dialog.reset_check("phonation_total")
    assert dialog.changes() == 0 and dialog.note_text("phonation_total") == ""
    dialog.set_values("phonation_total", warn=2.5)
    dialog.set_values("phonation_total", bad=3.0)
    assert dialog.problems()  # červený práh nad žlutým
    dialog.set_values("phonation_total", bad=1.0)
    assert not dialog.problems()
    dialog.accept()
    assert settings.quality_file().is_file()
    window.quality_changed()
    card = page.card(page.list.currentRow())
    assert card.quality_pill.text() == "kvalita: 1"  # zbyla jen 1,5 s (pod 2,5)
    assert {c.key: c.warn for c in quality.load_checks()}["phonation_total"] == 2.5

    dialog = window.make_quality_dialog()
    qtbot.addWidget(dialog)
    dialog.reset_defaults()
    dialog.accept()
    assert not settings.quality_file().exists()


def test_norm_from_runs_and_add_controls(
    qtbot: QtBot, settings: AppSettings, tmp_path: Path
) -> None:
    from test_norm_build import HNR, _rec, _run

    from speechscope_app.backend.norm_build import load_plan
    from speechscope_app.ui.new_norm_dialog import RUNS

    a, b, p = _rec(tmp_path, "HC01.wav"), _rec(tmp_path, "HC02.wav"), _rec(tmp_path, "PD01.wav")
    _run(
        tmp_path,
        "2026-10-14_10-00-00_fonace",
        [
            {"path": a, "subject": "HC01", "age": 60, "sex": "m", "group": "HC", HNR: 10.0},
            {"path": b, "subject": "HC02", "age": "", "sex": "f", "group": "HC", HNR: 12.0},
            {"path": p, "subject": "PD01", "age": 66, "sex": "f", "group": "PD", HNR: 5.0},
        ],
    )
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.nav.setCurrentRow(PAGE_NORMS)
    page = window.norms_page

    # nová norma z hotového běhu, jen skupina HC
    dialog = window.make_new_norm_dialog()
    qtbot.addWidget(dialog)
    assert dialog.runs_card.isEnabled()
    dialog.set_source(RUNS)
    assert dialog.runs_box.isVisibleTo(dialog) and not dialog.folders_box.isVisibleTo(dialog)
    dialog.name.setText("Z běhů")
    holder = dialog.runs_table.cellWidget(0, 5)  # Vybrat…: obal musí myš propustit
    assert not holder.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    dialog.set_runs("phonation", dialog.runs_for("phonation"))
    assert dialog.set_group_filter("group", "HC")
    assert dialog.next_btn.isEnabled() and "2 nahrávek · 2 kontrol" in dialog.hint.text()
    assert dialog.group_count.text() == "(2 z 3)"
    assert dialog.runs_table.item(0, 3).text() == "2"  # fonace: nahrávek po filtru
    assert dialog.runs_table.item(0, 2).text() == "Fonace, základní"
    dialog.go_next()
    assert dialog.table.rowCount() == 2 and not dialog.rule.isVisibleTo(dialog)
    assert "chybí věk" in dialog.table.item(1, 5).text()
    assert dialog.source_pill.text() == "kontroly z metadat běhů"
    dialog.set_age("HC02", 58)
    assert dialog.next_btn.text() == "Sestavit" and "Nic se nepočítá" in dialog.hint.text()
    plan = dialog.plan()
    assert window.start_norm(plan) == 0  # nic do fronty, sestaví se hned
    norm = norms_mod.Norm.load(plan.folder)
    assert norm.subjects == 2 and norm.info.protocols == {"phonation": "Fonace, základní"}
    people = norm.controls.set_index("subject")
    assert people.loc["HC02", "age"] == 58 and "PD01" not in people.index
    page.reload(select=plan.folder)
    assert page.current().path == plan.folder and page.add_btn.isEnabled()
    assert page.recompute_btn.isEnabled()  # zdrojové nahrávky jsou na disku

    # Přidat kontroly z dalšího běhu: HC01 už v normě je (přeskočí se), HC03 přibude
    c, a2 = _rec(tmp_path, "HC03.wav"), _rec(tmp_path, "HC01_znovu.wav")
    _run(
        tmp_path,
        "2026-10-20_10-00-00_fonace-dalsi",
        [
            {"path": c, "subject": "HC03", "age": 71, "sex": "m", HNR: 14.0},
            {"path": a2, "subject": "HC01", "age": 60, "sex": "m", HNR: 30.0},
        ],
    )
    extend = window.make_new_norm_dialog(extend=load_plan(plan.folder))
    qtbot.addWidget(extend)
    assert "Přidat kontroly" in extend.windowTitle() and extend.about_box.isHidden()
    extend.set_source(RUNS)
    newest = extend.runs_for("phonation")[0]
    assert newest.dir.name.endswith("fonace-dalsi")
    extend.set_runs("phonation", [newest])
    extend.go_next()  # Přidat kontroly má dva kroky: tabulka kontrol je poslední
    assert len(extend.step_pills) == 2  # zdroj a kontroly, jako nová norma
    assert not extend.policy_row.isHidden() and extend.next_btn.text() == "Přidat"
    states = {extend.table.item(r, 0).text(): extend.table.item(r, 3).text() for r in range(2)}
    assert states == {"HC01": "už v normě · přeskočí se", "HC03": "nová"}
    assert "Přidá se 1 nahrávek, 1 se přeskočí" in extend.extend_summary.text()
    extend.set_replace(True)
    assert "Přidá se 2 nahrávek" in extend.extend_summary.text()
    assert extend.table.item(0, 3).text() == "nahradí se"
    extend.set_replace(False)
    ext, replace = extend.extension()
    assert window.extend_norm(load_plan(plan.folder), ext, replace=replace) == 0
    norm = norms_mod.Norm.load(plan.folder)
    people = norm.controls.set_index("subject")
    assert norm.subjects == 3 and people.loc["HC01", HNR] == 10.0  # stará HC01 zůstala

    # Přidat kontroly z nahrávek: dávka s protokolem normy, norma zůstane, pak se sestaví
    data = tmp_path / "nove"
    data.mkdir()
    (data / "HC04_a.wav").write_bytes(b"RIFF")
    extend = window.make_new_norm_dialog(extend=load_plan(plan.folder))
    qtbot.addWidget(extend)
    extend.set_folder("phonation", data)
    assert not extend.rows["phonation"].protocol.isEnabled()
    extend.go_next()
    # nahrávka bez manifestu: kontrola se doplní ručně v oddílu Bez kontroly
    (loose,) = extend.loose()
    extend.fill_loose([loose[1]], "HC04")
    assert extend.table.item(0, 0).text() == "HC04" and extend.controls_from() == "manual"
    extend.set_age("HC04", 66)
    extend.set_sex("HC04", "f")
    assert extend.next_btn.text() == "Spustit" and extend.next_btn.isEnabled()
    ext, replace = extend.extension()
    assert ext.tasks[0].proto().name == "Fonace, základní"
    assert window.extend_norm(load_plan(plan.folder), ext, replace=replace) == 1
    page.reload(select=plan.folder)
    assert page.current_plan() is not None and "Přidávají se kontroly" in (
        page.plan_header.subtitle.text()
    )
    assert page.discard_btn.text() == "Zrušit přidání…"
    qtbot.waitUntil(lambda: not load_plan(plan.folder).recomputing, timeout=30000)
    qtbot.waitUntil(lambda: not window.run_page.runner.running, timeout=10000)
    norm = norms_mod.Norm.load(plan.folder)
    assert norm.subjects == 4
    assert norm.controls.set_index("subject").loc["HC04", "age"] == 66
    assert not load_plan(plan.folder).extending


def test_pick_runs_analyses_and_assessments_with_patient_warning(
    qtbot: QtBot, tmp_path: Path
) -> None:
    import json

    from test_norm_build import HNR, _rec, _run

    from speechscope_app.backend.history import read_run
    from speechscope_app.backend.protocol import builtin_protocols
    from speechscope_app.ui.new_norm_dialog import RUNS, NewNormDialog, PickRunsDialog

    analysis = _run(
        tmp_path,
        "2026-10-14_10-00-00_fonace",
        [{"path": _rec(tmp_path, "HC01.wav"), "subject": "HC01", HNR: 1.0}],
    )
    visit = _run(
        tmp_path,
        "2026-10-28_21-21-29_hodnoceni-hn032",
        [{"path": _rec(tmp_path, "HN032.wav"), "subject": "HN032", HNR: 2.0}],
    )
    run_json = visit.dir / "run.json"
    data = json.loads(run_json.read_text(encoding="utf-8"))
    data.update(assessment="a1", patient="HN032")
    run_json.write_text(json.dumps(data), encoding="utf-8")
    visit = read_run(visit.dir)
    assert visit is not None and visit.kind == "assessment"

    pick = PickRunsDialog("phonation", [visit, analysis], [])
    qtbot.addWidget(pick)
    assert pick.table.rowCount() == 1 and pick.note.isHidden()  # výchozí jen analýzy
    pick.show_assessments(True)
    assert pick.table.rowCount() == 1 and pick.table.item(0, 2).text() == "HN032"
    pick.search.setText("xyz")
    assert pick.table.rowCount() == 0
    pick.search.setText("hn0")
    pick.check_all(True)
    pick.show_assessments(False)  # výběr přežije přepnutí, analýza zůstane nevybraná
    assert [r.dir for r in pick.chosen()] == [visit.dir] and pick.count.text() == "vybráno 1"

    # pojistka: kontrola normy je zároveň pacient na stránce Pacienti
    dialog = NewNormDialog(
        builtin_protocols(), tmp_path / "norms", runs=[analysis, visit], patients={"hn032"}
    )
    qtbot.addWidget(dialog)
    dialog.name.setText("S hodnocením")
    dialog.set_source(RUNS)
    dialog.set_runs("phonation", [analysis, visit])
    dialog.go_next()
    assert dialog.patients_in_norm() == ["HN032"]
    assert "1 kontrol je zároveň na stránce Pacienti." in dialog.warnings.text()
    assert "HN032" not in dialog.warnings.text() and "HN032" in dialog.warnings.toolTip()


def test_new_norm_one_manifest_for_all_tasks(
    qtbot: QtBot, settings: AppSettings, tmp_path: Path
) -> None:
    """Jeden manifest se sloupcem task: úlohy bez složek, kontroly z něj, zdroj v normě."""
    data = tmp_path / "kontroly"
    data.mkdir()
    for name in ("HC01_a.wav", "HC01_b.wav", "HC02_a.wav", "rec_9.wav"):
        (data / name).write_bytes(b"RIFF")
    manifest = tmp_path / "jinde" / "kontroly.csv"
    manifest.parent.mkdir()
    manifest.write_text(
        "path;pacient;task;věk;pohlaví\n"
        f"{data / 'HC01_a.wav'};HC01;phonation;64;muž\n"
        f"{data / 'HC01_b.wav'};HC01;ddk;64;muž\n"
        f"{data / 'HC02_a.wav'};HC02;phonation;58;žena\n"
        f"{data / 'rec_9.wav'};;ddk;;\n",
        encoding="utf-8",
    )
    window = MainWindow(settings)
    qtbot.addWidget(window)
    dialog = window.make_new_norm_dialog()
    qtbot.addWidget(dialog)
    dialog.name.setText("Z manifestu")
    assert dialog.load_manifest(manifest)
    assert dialog.rows["phonation"].count.text() == "2 ✓"
    assert dialog.rows["ddk"].count.text() == "2 ✓"
    assert not dialog.rows["phonation"].folder.isEnabled()  # nahrávky dává manifest
    assert "4 nahrávek · 2 kontrol" in dialog.manifest_pill.text()
    dialog.go_next()
    assert dialog.table.rowCount() == 2 and not dialog.names_box.isVisibleTo(dialog)
    assert dialog.source_pill.text() == "kontroly z manifestu"
    assert dialog.controls()["HC02"].sex == "f" and dialog.controls()["HC01"].age == 64
    (loose,) = dialog.loose()
    assert loose[1].name == "rec_9.wav" and loose[2] == "prázdný pacient"
    assert "1 nahrávek bez kontroly se vynechá" in dialog.warnings.text()
    dialog.skip_loose([loose[1]])
    assert "bez kontroly se vynechá" not in dialog.warnings.text()
    plan = dialog.plan()
    assert plan.info.controls_from == "manifest"
    assert sorted(p.name for t in plan.tasks for p in t.inputs) == [
        "HC01_a.wav", "HC01_b.wav", "HC02_a.wav",
    ]  # fmt: skip
    dialog.clear_manifest()
    assert (
        dialog.rows["phonation"].folder.isEnabled() and dialog.rows["phonation"].count.text() == "–"
    )
