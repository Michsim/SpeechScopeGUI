"""PDF zpráva z hodnocení: data zprávy, kreslení do PDF, dialog a volby."""
# ruff: noqa: F811  fixtura `settings` je dovezená z test_assessment a testy ji berou parametrem

from __future__ import annotations

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot
from test_assessment import (  # noqa: F401  fixtury a pomocníci stránky Pacienti
    fixed_dimensions,
    make_runs,
    recording,
    save_norm,
    settings,
)

from speechscope_app import i18n
from speechscope_app.backend import report
from speechscope_app.backend.longitudinal import Timeline, TrendRow, VisitPoint
from speechscope_app.backend.report import DimensionRow, Report, ReportOptions
from speechscope_app.backend.settings import AppSettings
from speechscope_app.ui.main_window import MainWindow
from speechscope_app.ui.report_dialog import ReportDialog
from speechscope_app.ui.report_pdf import write_pdf


def page_count(path: Path) -> int:
    """Počet stran z PDF bez prohlížeče: objekty typu /Page."""
    data = path.read_bytes()
    assert data.startswith(b"%PDF")
    return data.count(b"/Type /Page\n") + data.count(b"/Type /Page ")


def test_formatting_and_summary_follow_report_language() -> None:
    rows = [
        DimensionRow("Artikulace", "bad", 2.3, "99."),
        DimensionRow("Tempo", "bad", 2.1, "98.", side=-1),
        DimensionRow("Fonace", "warn", 1.4, "91."),
        DimensionRow("Timing", "ok", -0.3, "38."),
    ]
    assert report.summary_parts(rows) == [
        ("bad", "Mimo normu", "Artikulace, Tempo ▼"),
        ("warn", "Hraniční", "Fonace"),
        ("ok", "V normě", "Timing"),
    ]
    assert report.summary_parts(rows[2:3]) == [("warn", "Hraniční", "Fonace")]
    assert report.format_score(2.34) == "+2,3" and report.format_score(-0.31) == "−0,3"
    assert report.format_score(0.04) == "0,0"
    assert report.format_date("2026-10-14") == "14. 10. 2026"
    assert report.format_change(0.9) == "▲ 0,9 SD horší" and report.format_change(None) == "–"
    assert report.format_change(0.01) == "beze změny"
    assert report.person_text("m", 63.6) == "muž · 64 let"
    before = i18n.language()
    with i18n.using("en"):
        assert i18n.language() == "en"
        assert report.format_score(2.34) == "+2.3"
        assert report.format_date("2026-10-14") == "2026-10-14"
        assert report.summary_parts(rows)[0][1] == "Outside the norm"
    assert i18n.language() == before and report.band_label("ok") == "v normě"


def test_options_roundtrip_ignores_unknown_and_wrong_types() -> None:
    options = ReportOptions(detailed=False, trend=True, workplace="Klinika", language="en")
    assert ReportOptions.from_dict(options.to_dict()) == options
    loaded = ReportOptions.from_dict({"detailed": 0, "workplace": 5, "nonsense": True})
    assert loaded.detailed is False and loaded.workplace == "" and loaded.show_patient
    assert ReportOptions.from_dict({"group": "nonsense"}).group == "dimensions"
    assert ReportOptions.from_dict(None) == ReportOptions()  # výchozí je podrobná zpráva
    assert ReportOptions().detailed and Report(ReportOptions()).pages == ["summary", "detail"]


def test_trend_table_keeps_last_visits() -> None:
    from speechscope_app.backend.dimensions import Dimension

    count = report.MAX_TREND_VISITS + 2
    visits = [VisitPoint(str(i), f"2026-01-{i + 1:02d}", 60 + i // 4) for i in range(count)]
    scores = [0.1 * i for i in range(count)]
    row = TrendRow(Dimension("voice", "Fonace", []), scores, ["ok"] * count)
    empty = TrendRow(Dimension("x", "Prázdná", []), [None] * count, [""] * count)
    table = report.trend_table(Timeline(visits, [row, empty]))
    assert table is not None and len(table.dates) == report.MAX_TREND_VISITS
    assert table.total == count and table.dates[-1] == f"{count}. 1. 2026"
    assert [r.name for r in table.rows] == ["Fonace"]  # řádek bez hodnoty se vynechá
    assert table.rows[0].change == pytest.approx(0.1 * (report.MAX_TREND_VISITS - 1))
    assert not table.rows[0].abnormal and table.ages == "60–61 let"
    assert report.trend_table(Timeline(visits[:1], [row])) is None


def test_report_from_page_with_norm_trend_and_english(
    qtbot: QtBot, settings: AppSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.work_root.mkdir(parents=True)
    make_runs(settings.work_root)
    save_norm(settings.norms_dir())
    window = MainWindow(settings)
    qtbot.addWidget(window)
    page = window.assessment_page
    assert not page.report_btn.isEnabled()
    first = page.save_from(page.make_dialog(initial=recording(page, "P-017_fonace.wav")))
    assert first is not None and page.report_btn.isEnabled()

    built = page.build_report(ReportOptions())
    assert built is not None and built.has_norm and built.subject == "P-017"
    assert built.person == "muž · 64 let" and built.date == "14. 10. 2026"
    assert [d.name for d in built.dimensions] == ["Kvalita hlasu"]
    assert built.dimensions[0].band == "bad" and built.groups[0].rows  # položky mimo normu
    assert built.recordings[0].file == "P-017_fonace.wav" and built.tasks_text == "Fonace 1"
    assert "Testovací norma" in built.norm_text and "kontrol" in built.norm_text
    assert built.trend is None and built.pages == ["summary", "detail"]
    assert any("Z-skóre" in line for line in built.method)

    # po úlohách: osy jsou úlohy vyšetření, u položky místo úlohy její dimenze
    by_tasks = page.build_report(ReportOptions(group="tasks"))
    assert by_tasks is not None and by_tasks.by_tasks and not built.by_tasks
    assert [d.name for d in by_tasks.dimensions] == ["Fonace"]
    assert {row.task for row in by_tasks.groups[0].rows} == {"Kvalita hlasu"}
    assert {row.task for row in built.groups[0].rows} == {"Fonace"}
    assert page.spider_group() == "dimensions"  # stránku zpráva nepřepíná
    tasks_pdf = page.save_report(settings.work_root / "ulohy.pdf", ReportOptions(group="tasks"))
    assert tasks_pdf is not None and page_count(tasks_pdf) == 2

    out = page.save_report(settings.work_root / "zprava.pdf", ReportOptions())
    assert out is not None and page_count(out) == 2
    short = page.save_report(settings.work_root / "kratka.pdf", ReportOptions(detailed=False))
    assert short is not None and page_count(short) == 1

    # druhé vyšetření: vývoj v čase jako třetí strana, anglicky z české aplikace
    dialog = page.make_dialog(template=first)
    qtbot.addWidget(dialog)
    dialog.add_recording(recording(page, "P-017_cteni.wav"))
    dialog._set_date("2025-10-14")
    assert page.save_from(dialog) is not None
    options = ReportOptions(trend=True, language="en", show_patient=False, all_items=True)
    with i18n.using("en"):
        english = page.build_report(options)
    assert english is not None and english.trend is not None
    assert len(english.trend.dates) == 2 and english.pages[-1] == "trend"
    assert english.norm_text.startswith("Test norm")  # název normy v jazyce zprávy
    assert not english.hidden_groups  # všechny položky
    trend = page.save_report(settings.work_root / "report.pdf", options)
    assert trend is not None and page_count(trend) == 3 and i18n.language() == "cs"

    # dialog: volby se uloží do nastavení a zpráva jde do vybraného souboru
    target = settings.work_root / "z-dialogu.pdf"
    opened: list[str] = []
    monkeypatch.setattr(ReportDialog, "exec", lambda self: ReportDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        "speechscope_app.ui.pages.assessment.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(target), ""),
    )
    monkeypatch.setattr(
        "speechscope_app.ui.pages.assessment.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()),
    )
    page.set_report_options(ReportOptions(detailed=False, workplace="Klinika"))
    page.set_spider_group("tasks")  # dialog se předvolí podle toho, co je na stránce
    assert page.report_dialog() == target and target.is_file() and len(opened) == 1
    assert settings.report_options["group"] == "tasks"
    assert settings.report_options["workplace"] == "Klinika"
    assert settings.report_options["detailed"] is False


def test_report_without_norm_has_only_values(qtbot: QtBot, settings: AppSettings) -> None:
    settings.work_root.mkdir(parents=True)
    make_runs(settings.work_root)
    window = MainWindow(settings)
    qtbot.addWidget(window)
    page = window.assessment_page
    assert page.save_from(page.make_dialog(initial=recording(page, "P-017_fonace.wav")))
    built = page.build_report(ReportOptions(trend=True))
    assert built is not None and not built.has_norm and not built.dimensions
    assert built.trend is None and built.norm_text == ""
    assert [g.name for g in built.groups] == ["Kvalita hlasu"]
    assert all(row.z is None and row.value for row in built.groups[0].rows)
    assert "Pauzy" in built.missing
    out = page.save_report(settings.work_root / "bez-normy.pdf", ReportOptions())
    assert out is not None and page_count(out) == 1


def test_dialog_options_and_unavailable_trend(qtbot: QtBot) -> None:
    saved = ReportOptions(trend=True, workplace="Klinika", show_patient=False)
    dialog = ReportDialog(saved, title="P-017", has_norm=True, visits=1)
    qtbot.addWidget(dialog)
    assert not dialog.trend.isEnabled() and not dialog.trend.isChecked()
    assert dialog.all_items.isEnabled()
    options = dialog.options()
    assert options.trend  # vývoj teď nejde, dřívější volba zůstává pro pacienta s víc vyšetřeními
    assert options.detailed and not options.show_patient and options.workplace == "Klinika"
    assert options.language == "cs" and options.group == "dimensions"
    dialog.group_switch.set_current("úloh")
    assert dialog.options().group == "tasks"
    dialog.form_switch.set_current("Stručná (1 strana)")
    assert not dialog.all_items.isEnabled() and not dialog.options().detailed
    more = ReportDialog(ReportOptions(), has_norm=True, visits=3)
    qtbot.addWidget(more)
    assert more.trend.isEnabled() and "3" in more.trend.text()
    more.trend.setChecked(True)
    assert more.options().trend
    none = ReportDialog(ReportOptions(), has_norm=False, visits=3)
    qtbot.addWidget(none)
    assert not none.trend.isEnabled() and not none.all_items.isEnabled()
    assert not none.group_switch.isEnabled()  # bez normy vždy po dimenzích
    assert not none.hint.isHidden()


def test_write_pdf_flows_long_tables_over_pages(qtbot: QtBot, tmp_path: Path) -> None:
    rows = [report.ItemRow(f"Položka {i}", "Čtení", "1,0", "2,0 ± 0,5", 1.5, "93.", "warn")
            for i in range(90)]  # fmt: skip
    data = Report(
        ReportOptions(),
        subject="P-1",
        has_norm=True,
        dimensions=[DimensionRow(n, "warn", 1.5, "93.") for n in ("A", "B", "C")],
        groups=[report.ItemGroup("Dlouhá dimenze", "warn", rows)],
        versions="SpeechScope App",
    )
    assert write_pdf(data, tmp_path / "dlouha.pdf") == page_count(tmp_path / "dlouha.pdf") >= 4
