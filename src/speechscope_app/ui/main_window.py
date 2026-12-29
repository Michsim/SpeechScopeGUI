"""Hlavní okno: boční menu a stránky. Tady se skládá běh z protokolu."""

from __future__ import annotations

import datetime as dt
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from pandas import errors as pd_errors
from PySide6.QtCore import QProcess, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QWidget,
)

from .. import __version__, contract
from ..backend import dimensions as dimensions_mod
from ..backend import edition, quality, startup_log, tasks
from ..backend import history as history_mod
from ..backend.assessment_build import (
    PLAN_SUFFIX,
    AssessmentPlan,
    Patient,
    patients_text,
    pending_plans,
)
from ..backend.assessment_build import finish_plan as finish_assessment_plan
from ..backend.assessments import Assessment, AssessmentStore, patient_key
from ..backend.audio import duration_seconds
from ..backend.catalog import Catalog
from ..backend.command import PrepareRequest, extract_args, segment_args, transcribe_args
from ..backend.diagnostics import build_bundle, default_name
from ..backend.history import (
    KIND_ANALYSIS,
    RunGroup,
    RunInfo,
    group_runs,
    list_runs,
    mark_orphans,
    merge_assessment_runs,
    read_run,
    rename_run,
    rename_run_dir,
    retire_assessment_runs,
    trash_all,
    trash_run,
    unique_run_dir,
    write_run_file,
)
from ..backend.library import LibraryError
from ..backend.manifest import Manifest, read_manifest, write_normalized
from ..backend.norm_build import (
    CANCELLED,
    ERROR,
    OK,
    PENDING,
    RUNNING,
    Extension,
    NormPlan,
    extend_plan,
    finish_plan,
    load_plan,
    norm_protocols,
    task_of_key,
)
from ..backend.norms import all_norms, outdated_features, register_custom_tasks
from ..backend.protocol import Protocol, all_protocols, slugify
from ..backend.report import ReportOptions
from ..backend.results import merge_results
from ..backend.settings import AppSettings
from ..backend.trash import send_to_trash
from ..backend.work import collect_prepare_outputs, work_dir_for
from ..i18n import tr
from . import theme
from .assessment_build_dialog import AssessmentBuildWidget, AssessmentFromRecordingsDialog
from .assessment_series import SeriesPatient
from .models_dialog import ModelsDownloadDialog
from .models_install_dialog import ModelsInstallDialog
from .new_norm_dialog import NewNormDialog
from .pages import runs as runs_mod
from .pages.assess import AssessPage
from .pages.assessment import AssessmentPage
from .pages.batch import BatchPage
from .pages.dimensions import DimensionsPage
from .pages.environment import EnvironmentPage
from .pages.home import HomePage, QueueEntry
from .pages.norms import NormsPage
from .pages.protocols import ProtocolsPage
from .pages.results import ResultsPage
from .pages.run import RunPage
from .pages.runs import PROGRESS, RunsPage
from .quality_dialog import QualityThresholdsDialog
from .settings_dialog import SettingsDialog
from .widgets.menu import Menu
from .widgets.sidebar_nav import SidebarNav, parse_progress

# Pořadí v nabídce: od každodenního (analýza) k jednorázovému (prostředí).
(
    PAGE_HOME,
    PAGE_ASSESS,  # Hodnocení pacienta: průvodce z nahrávek (19. 11. 2026, dřív krok 2 Domů)
    PAGE_BATCH,
    PAGE_RESULTS,
    PAGE_ASSESSMENT,  # Pacienti
    PAGE_PROTOCOLS,
    PAGE_NORMS,
    PAGE_DIMENSIONS,
    PAGE_ENV,
) = range(9)
RECENT_ROWS = 3  # řádků „Naposledy dokončeno“ na Domů
# Výpočet je od 31. 10. 2026 záložka Průběh v detailu běhu na Výsledcích (`RunsPage`).
PAGE_RUN = PAGE_RESULTS


@dataclass(slots=True)
class Job:
    """Jedna dávka ve frontě: co spustit, s čím a nad čím."""

    kind: str  # "extract" | "segments" | "transcript"
    proto: Protocol
    inputs: list[Path]
    options: dict = field(default_factory=dict)
    manifest: Manifest | None = None
    language: str = ""
    durations: list[float | None] = field(default_factory=list)  # délky zvuku k inputs
    merge_into: Path | None = None  # znovu chybné: tabulka, do které se řádky vrátí
    label: str = ""  # vlastní název běhu z Analýzy; prázdné = podle protokolu
    plan_kind: str = ""  # dávka plánu: "norm" (nová norma), "assessment"; prázdné = běžná
    plan: Path | None = None  # klíč plánu (složka normy, soubor plánu hodnocení)
    plan_task: str = ""  # klíč dávky v plánu (`TaskPlan.key`: úloha, nebo `úloha@datum`)
    subject: str = ""  # pacient dávky hodnocení (do run.json jako `patient`)
    # běhy dávky patří pod kartu hodnocení v historii (jeden pacient); dávka s víc
    # pacienty zůstává mezi analýzami, vyšetření na ni jen ukazují
    plan_group: bool = True
    plan_type: str = ""  # series | multi: hodnocení s víc vyšetřeními (karta plánu v historii)
    plan_patients: int = 0
    plan_visits: tuple[str, ...] = ()  # data vyšetření plánu jednoho pacienta (název karty)

    def title(self) -> str:
        name = self.label or self.proto.display_name
        if self.kind != "extract":
            what = contract.PROVIDER_SHORT.get(self.kind, self.kind)
            name = tr("Jen {what} · {name}").format(what=what, name=name)
        elif self.merge_into is not None:
            name = tr("Znovu chybné · {name}").format(name=name)
        return tr("{name} ({n} nahrávek)").format(name=name, n=len(self.inputs))


def restart_command() -> tuple[str, list[str]]:
    """Program a argumenty pro nové spuštění: zabalené exe, nebo modul při vývoji.

    Přepínače (`--fake`) se předají dál, `--smoke` ne.
    """
    args = [a for a in sys.argv[1:] if a != "--smoke"]
    if getattr(sys, "frozen", False):
        return sys.executable, args
    return sys.executable, ["-m", "speechscope_app.main", *args]


def _has_models(models_dir: Path) -> bool:
    """Laciný test bez volání knihovny: složka existuje a není prázdná."""
    return models_dir.is_dir() and any(models_dir.iterdir())


def _page_scroll(page: QWidget) -> QScrollArea:
    """Stránka v posuvné ploše bez rámečku: v malém okně se roluje, okno neroste."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(page)
    return area


class MainWindow(QMainWindow):
    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self.settings = settings
        quality.use_user_file(settings.quality_file())  # vlastní prahy kontroly kvality
        tasks.registry().load(settings.tasks_file())  # vlastní úlohy uživatele
        register_custom_tasks(settings.norms_dir())  # a z norem, dřív než se čtou běhy
        self.setWindowTitle(tr("SpeechScope"))
        self.resize(1100, 720)

        self._queue: list[Job] = []
        self._last_progress = ""
        self._running_job: Job | None = None  # dávka, která právě běží
        # hotové úlohy běžícího hodnocení či normy (název, nahrávek, stav), dokud čekají další
        self._plan_done: dict[tuple[str, Path | None], list[tuple[str, int, str]]] = {}
        self.catalog = Catalog(settings.catalog_path())  # pacienti, hodnocení, index běhů
        history_mod.use_catalog(self.catalog)  # RunInfo podle otisku souborů, ne YAML a CSV pokaždé
        self.env_page = EnvironmentPage()
        self.batch_page = BatchPage()
        self.protocols_page = ProtocolsPage()
        self.run_page = RunPage()
        self.results_page = ResultsPage()
        # Výsledky + Výpočet v jedné stránce: přehled běhů a detail Hodnoty · Průběh
        self.runs_page = RunsPage(self.run_page, self.results_page)
        self.runs_page.history.rebuilt.connect(self._refresh_recent)
        self.assessment_page = AssessmentPage()
        self.norms_page = NormsPage()
        self.dimensions_page = DimensionsPage()  # které feature patří do které dimenze
        self.home_page = HomePage()
        self.assess_page = AssessPage()

        self.nav_labels = (
            tr("Domů"),
            tr("Hodnocení pacienta"),
            tr("Analýza nahrávek"),
            tr("Výsledky"),
            tr("Pacienti"),
            tr("Protokoly"),
            tr("Normy"),
            tr("Dimenze"),
            tr("Prostředí"),
        )
        # Protokoly, Normy a Prostředí sedí u dolního okraje, nad nimi je mezera.
        self.nav = SidebarNav(self.nav_labels, bottom_from=PAGE_PROTOCOLS)
        # Každá stránka v posuvné ploše (20. 12. 2026): nejširší stránka jinak určovala
        # minimální šířku okna (1089 bodů, v rozšířeném režimu 1291) a na menší obrazovce
        # nebo vzdálené ploše se okno nevešlo a při změně obsahu se samo roztahovalo.
        self.pages = QStackedWidget()
        for page in (
            self.home_page,
            self.assess_page,
            self.batch_page,
            self.runs_page,
            self.assessment_page,
            self.protocols_page,
            self.norms_page,
            self.dimensions_page,
            self.env_page,
        ):
            self.pages.addWidget(_page_scroll(page))
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.currentRowChanged.connect(self._page_shown)

        self.nav.set_collapsed(self.settings.sidebar_collapsed)
        self.nav.collapsed_changed.connect(self._sidebar_collapsed)
        self.nav.environment_clicked.connect(lambda: self.nav.setCurrentRow(PAGE_ENV))
        self.brand_sub = self.nav.subtitle

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.nav)
        layout.addWidget(self.pages, 1)
        self.setCentralWidget(central)

        menu = Menu(self.menuBar(), tr("Aplikace"))
        self.menuBar().addMenu(menu)
        menu.add(tr("Nastavení…"), lambda: self._open_settings(), icon="settings")
        self.download_action = menu.add(
            tr("Stáhnout modely…"), lambda: self.download_models(), icon="download"
        )
        menu.add(
            tr("Nainstalovat modely ze souboru…"), lambda: self.install_models(), icon="package"
        )
        menu.addSeparator()
        menu.add(
            tr("Prahy kontroly kvality…"), lambda: self.edit_quality_thresholds(), icon="quality"
        )
        menu.addSeparator()
        menu.add(
            tr("Smazat všechny běhy…"), lambda: self.delete_all_runs(), icon="delete", danger=True
        )
        menu.add(
            tr("Smazat pacienty a hodnocení…"),
            lambda: self.clear_patients(),
            icon="delete",
            danger=True,
        )
        menu.addSeparator()
        menu.add(tr("Konec"), lambda: self.close(), icon="exit")

        self.env_page.settings_requested.connect(self._open_settings)
        self.env_page.download_requested.connect(self.download_models)
        self.env_page.install_requested.connect(self.install_models)
        self.env_page.diagnostics_requested.connect(self.save_diagnostics)
        self.env_page.report_changed.connect(self.batch_page.set_doctor)
        self.batch_page.set_check_requester(self.env_page.refresh)
        self.env_page.report_changed.connect(self.home_page.set_report)
        self.env_page.report_changed.connect(self._sidebar_report)
        self.env_page.check_timed.connect(self._log_env_timing)
        self.env_page.clear_patients_requested.connect(lambda: self.clear_patients())
        self.env_page.models_dir_requested.connect(self.change_models_dir)
        self.env_page.work_root_requested.connect(self.change_work_root)
        self.home_page.models_dir_requested.connect(self.change_models_dir)
        self.home_page.work_root_requested.connect(self.change_work_root)
        self.home_page.install_requested.connect(self.install_models)
        self.home_page.analysis_requested.connect(lambda: self.nav.setCurrentRow(PAGE_BATCH))
        self.home_page.assessment_requested.connect(lambda: self.nav.setCurrentRow(PAGE_ASSESS))
        self.assess_page.runs_requested.connect(self.new_assessment_from_runs)
        self.assess_page.next_visit_requested.connect(self.next_visit_from_home)
        self.home_page.recent_requested.connect(self._open_recent)
        self.home_page.work_open_requested.connect(self._open_work_root)
        self.home_page.quality_requested.connect(lambda: self.edit_quality_thresholds())
        self.home_page.settings_requested.connect(lambda: self._open_settings())
        self.assessment_page.new_visit_from_recordings_requested.connect(
            self.new_visit_from_recordings
        )
        self.home_page.environment_requested.connect(lambda: self.nav.setCurrentRow(PAGE_ENV))
        self.home_page.norms_requested.connect(lambda: self.nav.setCurrentRow(PAGE_NORMS))
        self.home_page.run_requested.connect(lambda: self.show_running())
        self.home_page.cancel_requested.connect(lambda: self.run_page.confirm_cancel())
        self.home_page.queue_requested.connect(self._show_queue_overview)
        self.home_page.queue_remove_requested.connect(self.remove_queue_entry)
        self.runs_page.queue_remove_requested.connect(self.remove_queue_entry)
        self.env_page.report_changed.connect(self.protocols_page.set_doctor)
        self.batch_page.set_stats_lookup(self.settings.seconds_per_file)
        self.batch_page.set_rate_lookup(self.settings.seconds_per_audio_minute)
        self.protocols_page.set_stats_lookup(self.settings.seconds_per_file)
        self.results_page.rerun_requested.connect(self.rerun_failed)
        self.results_page.history.delete_requested.connect(self.delete_run)
        self.run_page.history.delete_requested.connect(self.delete_run)
        self.results_page.history.rename_requested.connect(self.rename_run)
        self.run_page.history.rename_requested.connect(self.rename_run)
        for history in (self.results_page.history, self.run_page.history):
            history.set_plans_lookup(self._pending_assessment_tasks)
            history.set_filter(self.settings.history_filter)
            history.filter_changed.connect(self._history_filter_changed)
        self.results_page.open_assessment_requested.connect(self.open_assessment)
        self.assessment_page.open_run_requested.connect(self.open_run)
        # dimenze: vlastní ze stránky Dimenze, jinak přibalené; uložení jde rovnou Pacientům
        dims, dims_error = dimensions_mod.load_effective(self.settings.dimensions_file())
        self.assessment_page.set_dimensions(dims)
        self.dimensions_page.set_source(dims, self.settings.dimensions_file(), dims_error)
        self.dimensions_page.saved.connect(self.assessment_page.set_dimensions)
        task_items, axes_error = dimensions_mod.load_effective_task_items(
            self.settings.task_axes_file()
        )
        self.assessment_page.set_task_items(task_items)
        self.dimensions_page.set_task_source(task_items, self.settings.task_axes_file(), axes_error)
        self.dimensions_page.tasks_saved.connect(self.assessment_page.set_task_items)
        self.assessment_page.set_orientation(self.settings.spider_orientation)
        self.assessment_page.orientation_changed.connect(self._spider_orientation_changed)
        self.assessment_page.set_scale(self.settings.trend_scale, emit=False)
        self.assessment_page.set_spider_group(self.settings.spider_group, emit=False)
        self.runs_page.compare_page.set_sort(self.settings.compare_sort, emit=False)
        self.runs_page.compare_page.sort_changed.connect(
            lambda key: setattr(self.settings, "compare_sort", key)
        )
        self.assessment_page.set_form(self.settings.trend_form, emit=False)
        self.assessment_page.set_trend_selection(
            self.settings.trend_dims, self.settings.trend_items
        )
        self.assessment_page.scale_changed.connect(self._trend_scale_changed)
        self.assessment_page.spider_group_changed.connect(self._spider_group_changed)
        self.assessment_page.set_report_options(
            ReportOptions.from_dict(self.settings.report_options)
        )
        self.assessment_page.report_options_changed.connect(self._report_options_changed)
        self.assessment_page.form_changed.connect(self._trend_form_changed)
        self.assessment_page.trend_selection_changed.connect(self._trend_selection_changed)
        self.assessment_page.norm_choice_changed.connect(self._norm_choice_changed)
        self.assessment_page.eval_defaults_changed.connect(self._eval_defaults_changed)
        self.protocols_page.protocols_changed.connect(self.reload_protocols)
        self.batch_page.run_requested.connect(self._start_batch)
        self.batch_page.prepare_requested.connect(self._start_prepare)
        self.batch_page.runs_requested.connect(self._start_runs)
        self.run_page.finished.connect(self._batch_finished)
        for page in (
            self.batch_page,
            self.run_page,
            self.results_page,
            self.assessment_page,
            self.norms_page,
        ):
            page.notice.connect(lambda text: self.statusBar().showMessage(text, 6000))
        self.results_page.assess_requested.connect(self.show_assessment)
        self.norms_page.norms_changed.connect(self.assessment_page.reload_norms)
        self.norms_page.new_norm_requested.connect(self.new_norm)
        self.norms_page.build_requested.connect(self.build_norm)
        self.norms_page.resume_requested.connect(self.resume_norm)
        self.norms_page.discard_requested.connect(self.discard_norm)
        self.norms_page.recompute_requested.connect(self.recompute_norm)
        self.norms_page.add_controls_requested.connect(self.add_controls)
        self.norms_page.thresholds_requested.connect(lambda: self.edit_quality_thresholds())
        self.assessment_page.new_from_recordings_requested.connect(
            self.new_assessment_from_recordings
        )
        self.assessment_page.build_requested.connect(lambda key: self.build_plan("assessment", key))
        self.assessment_page.resume_requested.connect(
            lambda key: self.resume_plan("assessment", key)
        )
        self.assessment_page.discard_requested.connect(self.discard_assessment_plan)
        self.assessment_page.recompute_requested.connect(self.recompute_assessment)
        self.assessment_page.recompute_norm_requested.connect(
            lambda ids, key: self.recompute_by_norm(list(ids), key)
        )
        self.run_page.progress_changed.connect(self._show_progress)
        self.run_page.file_done.connect(self._file_done)
        self.run_page.queue_remove.connect(self.remove_queued)
        self.run_page.queue_clear.connect(self.clear_queue)

        self._apply_settings()
        mark_orphans(self.settings.work_root)  # po pádu nesmí v historii zůstat „běží“
        self.show_home()

    def show_home(self) -> None:
        """Domů při každém startu; bez knihovny nebo modelů ukáže První nastavení."""
        recommended = self.start_page()
        self.home_page.set_state(
            library_ok=self.library is not None, models_ok=recommended != PAGE_ENV
        )
        self._sidebar_state(self.library is not None, recommended != PAGE_ENV)
        self.nav.setCurrentRow(PAGE_HOME)
        self._refresh_home()
        if self.library is not None:
            # Kontrola prostředí na pozadí hned po startu: Spustit pak nečeká na doctor
            # a lišta jazyků i stav providerů sedí bez návštěvy Prostředí.
            self.env_page.refresh()

    def _page_shown(self, index: int) -> None:
        if index == PAGE_HOME:
            self._refresh_home()
        elif index == PAGE_ASSESS:
            self._show_assess_page()
        elif index == PAGE_RESULTS:
            # přehled začíná vždy na Analýzách (21. 12. 2026): filtr, na který přepnul
            # otevřený běh hodnocení, by jinak zůstal; otevřený detail se nemění
            if not self.runs_page.in_detail() and not self.runs_page.in_compare():
                self.results_page.history.set_filter(KIND_ANALYSIS)
            self._merge_finished_groups()
            self.results_page.refresh()
            self.run_page.refresh_history()
        elif index == PAGE_ASSESSMENT:
            self.assessment_page.refresh()
        elif index == PAGE_NORMS:
            self.norms_page.reload()
        elif index == PAGE_DIMENSIONS:
            self.dimensions_page.set_norms(all_norms(self.settings.norms_dir()))
        elif index == PAGE_ENV:
            self.env_page.refresh_cache()

    def _refresh_home(self) -> None:
        """Stav na Domů: počty do dlaždic a normy, kterým se od spočítání změnila feature."""
        versions = self.norms_page.current_versions()
        norms = all_norms(self.settings.norms_dir())
        names = [
            norm.info.display_name
            for norm in norms
            if versions and outdated_features(norm, versions)
        ]
        self.home_page.set_overview(quality_custom=self.settings.quality_file().exists())
        self.home_page.set_norm_warnings(names)
        self._refresh_recent()

    def _refresh_recent(self) -> None:
        """Naposledy dokončeno na Domů: tři poslední skončené běhy, vyšetření nebo normy."""
        done = [
            entry
            for entry in self.runs_page.history.all_entries()
            if entry.started is not None
            and not runs_mod.entry_running(entry)
            and not (isinstance(entry, RunGroup) and entry.retired)  # nahrazené přepočtem ne
        ]
        done.sort(key=lambda entry: entry.started, reverse=True)
        self.home_page.set_recent([runs_mod.recent_entry(entry) for entry in done[:RECENT_ROWS]])

    def _open_recent(self, run_dir: object) -> None:
        if isinstance(run_dir, Path):
            self.open_run(run_dir)

    def _open_work_root(self) -> None:
        root = self.settings.work_root
        root.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(root)))

    def _show_assess_page(self) -> None:
        """Hodnocení pacienta se zobrazilo: průvodce na úvodní volbě se vyrobí znovu (čerstvé
        protokoly a normy), rozdělaný zůstává, dokud ho uživatel nespustí nebo nezahodí."""
        builder = self.assess_page.builder
        if builder is None or builder.mode() == "choose":
            self.new_assessment_from_home()

    def new_assessment_from_home(self, template: Patient | None = None) -> None:
        """Čerstvý průvodce z nahrávek na stránce Hodnocení pacienta.

        `template` = další vyšetření téhož pacienta (pacient, věk, pohlaví předvyplněné)."""
        if self.library is None:
            self.assess_page.set_builder(None)
            return
        builder = self.make_assessment_build_widget()
        if template is not None:
            builder.prefill(template.subject, template.age, template.sex)
        builder.accepted.connect(lambda: self._start_home_plan(builder))
        # Storno v prvním kroku: rozdělané pryč, průvodce znovu od volby typu
        builder.rejected.connect(lambda: self.new_assessment_from_home())
        self.assess_page.next_visit.hide()
        self.assess_page.set_builder(builder)

    def _start_home_plan(self, builder: AssessmentBuildWidget) -> None:
        plan = builder.plan()
        self._remember_birth_year(builder)
        self.new_assessment_from_home()  # průvodce pryč dřív, než se přepne na Výpočet
        self._last_patient = plan.patient if not plan.multi else None
        if self._last_patient is not None:
            self.assess_page.offer_next_visit(plan.patient.subject)
        self.start_plan("assessment", plan)

    def next_visit_from_home(self) -> None:
        """„Další vyšetření téhož pacienta…“: průvodce s pacientem z minulého Spustit."""
        template = getattr(self, "_last_patient", None)
        self.new_assessment_from_home(template)
        self.nav.setCurrentRow(PAGE_ASSESS)

    def new_visit_from_recordings(self, assessment: Assessment) -> int:
        """Nové vyšetření… na Pacientech, z nahrávek: dialog průvodce s předvyplněným pacientem."""
        if self.library is None:
            QMessageBox.warning(self, tr("SpeechScope"), tr("Knihovna není nastavená."))
            return 0
        dialog = self.make_assessment_build_dialog()
        dialog.prefill(assessment.subject, assessment.age, assessment.sex)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return 0
        self._remember_birth_year(dialog.widget)
        return self.start_plan("assessment", dialog.plan())

    def new_assessment_from_runs(self) -> None:
        """Odkaz „…nebo z hotových běhů“ na stránce Hodnocení pacienta: dialog nad hotovými
        běhy, pak Pacienti."""
        self.nav.setCurrentRow(PAGE_ASSESSMENT)
        self.assessment_page.new_from_runs()

    def new_norm_from_home(self) -> None:
        self.nav.setCurrentRow(PAGE_NORMS)
        self.new_norm()

    def show_assessment(self, run_dir: Path, row: int) -> bool:
        """Z Výsledků: nové hodnocení s nahrávkou řádku; po uložení přepne na Hodnocení."""
        if self.assessment_page.find_recording(run_dir, row) is None:
            self.statusBar().showMessage(
                tr("Nahrávka není v hotovém běhu pacienta (běží, nebo je to běh normy)."), 6000
            )
            return False
        if not self.assessment_page.show_row(run_dir, row):
            return False
        self.nav.setCurrentRow(PAGE_ASSESSMENT)
        return True

    def _pending_assessment_tasks(self) -> dict[str, list[tuple[str, str]]]:
        """Rozpracovaná hodnocení pro historii: id → (úloha, stav dávky)."""
        return {
            plan.id: [(t.task, t.status) for t in plan.tasks]
            for plan in pending_plans(self.settings.assessments_dir())
        }

    def _history_filter_changed(self, kind: str) -> None:
        """Přepínač Analýzy · Hodnocení · Normy je společný oběma historiím a pamatuje se."""
        self.settings.history_filter = kind
        for history in (self.results_page.history, self.run_page.history):
            if history.filter() != kind:
                history.set_filter(kind)

    def _spider_orientation_changed(self, orientation: str) -> None:
        self.settings.spider_orientation = orientation

    def _report_options_changed(self, options: ReportOptions) -> None:
        self.settings.report_options = options.to_dict()

    def _spider_group_changed(self, group: str) -> None:
        self.settings.spider_group = group

    def _trend_scale_changed(self, scale: str) -> None:
        self.settings.trend_scale = scale

    def _trend_form_changed(self, form: str) -> None:
        self.settings.trend_form = form

    def _trend_selection_changed(self, kind: str, keys: object) -> None:
        if kind == "dims":
            self.settings.trend_dims = list(keys)  # type: ignore[arg-type]
        else:
            self.settings.trend_items = list(keys)  # type: ignore[arg-type]

    def _norm_choice_changed(self, choice: str) -> None:
        self.settings.norm_choice = choice

    def _eval_defaults_changed(self, window: int, same_sex: bool) -> None:
        self.settings.eval_window = window
        self.settings.eval_same_sex = same_sex

    def open_assessment(self, assessment_id: str) -> None:
        """Z Výsledků (Otevřít v Hodnocení): stránka Hodnocení s tím hodnocením.

        Karta plánu s víc vyšetřeními (`RunGroup.plan_type`): Vývoj v čase otevře
        pacienta na záložce Vývoj v čase, Víc pacientů přehled pacientů."""
        self.nav.setCurrentRow(PAGE_ASSESSMENT)
        group = next(
            (
                e
                for e in group_runs(list_runs(self.settings.work_root))
                if isinstance(e, RunGroup) and e.key == assessment_id and e.plan_type
            ),
            None,
        )
        if group is None:
            self.assessment_page.refresh(select=assessment_id)
            return
        page = self.assessment_page
        if group.plan_type == "series" and group.patient:
            key = patient_key(group.patient)
            mine = [a for a in self.catalog.assessments() if patient_key(a.subject) == key]
            if len(group.visits) == 1:  # jedno vyšetření: rovnou ono, ne Vývoj v čase
                same_day = [a for a in mine if a.date == group.visits[0]]
                if same_day:
                    page.refresh(select=max(same_day, key=lambda a: a.created).id)
                    return
            if mine:
                latest = max(mine, key=lambda a: (a.date, a.created))
                page.refresh(select=latest.id)
                if len(mine) > 1:
                    page.set_view("trend")
                return
        page.refresh()
        page.show_overview()

    def open_run(self, run_dir: Path) -> bool:
        """Z Hodnocení (Otevřít běh ve Výsledcích): karta běhu, u vyšetření jeho úloha."""
        self.nav.setCurrentRow(PAGE_RESULTS)
        if not self.runs_page.open_run(run_dir, "values"):
            self.statusBar().showMessage(tr("Běh už v historii není."), 6000)
            return False
        return True

    def show_running(self) -> None:
        """Výsledky s detailem běžícího běhu na záložce Průběh (dřív stránka Výpočet)."""
        self.nav.setCurrentRow(PAGE_RESULTS)
        live = getattr(self, "_running_dir", None) if self.run_page.runner.running else None
        self.runs_page.show_running(live)

    def _show_queue_overview(self) -> None:
        """Výsledky s přehledem, kde je oddíl Běží a ve frontě (z fronty na Domů)."""
        self.nav.setCurrentRow(PAGE_RESULTS)
        self.runs_page.show_overview()

    def _go_after_batch(self) -> None:
        """Po poslední dávce: Výsledky s detailem na Hodnotách, po hodnocení Pacienti.

        Jen když se uživatel dívá na Výsledky, Domů nebo cílovou stránku; jinde (třeba
        vyplňuje metadata na Analýze) ho to nepřetáhne, dole se jen nabídne Otevřít
        (2. 11. 2026, rozhodnutí uživatele)."""
        page = self._page_after_batch()
        if self.nav.currentRow() in (PAGE_RESULTS, PAGE_HOME, page):
            self._open_after_batch(page)
        else:
            self._offer_after_batch(page)

    def _open_after_batch(self, page: int) -> None:
        self._hide_done_offer()
        self.nav.setCurrentRow(page)
        if page == PAGE_RESULTS:
            self.runs_page.show_values()

    def _offer_after_batch(self, page: int) -> None:
        """Hláška vpravo ve stavovém řádku „… je hotové · Otevřít ✕“."""
        if getattr(self, "done_offer", None) is None:
            box = QWidget()
            row = QHBoxLayout(box)
            row.setContentsMargins(0, 0, 6, 0)
            row.setSpacing(8)
            self.done_label = QLabel()
            self.done_open_btn = QPushButton(tr("Otevřít"))
            self.done_open_btn.setProperty("role", "primary")
            self.done_open_btn.clicked.connect(
                lambda: self._open_after_batch(getattr(self, "_done_page", PAGE_RESULTS))
            )
            close = QPushButton("✕")
            close.setFlat(True)
            close.setToolTip(tr("Zavřít"))
            close.clicked.connect(lambda: self._hide_done_offer())
            row.addWidget(self.done_label)
            row.addWidget(self.done_open_btn)
            row.addWidget(close)
            self.statusBar().addPermanentWidget(box)
            self.done_offer = box
        self._done_page = page
        self.done_label.setText(
            tr("Hodnocení je hotové.") if page == PAGE_ASSESSMENT else tr("Výpočet je hotový.")
        )
        self.done_offer.show()

    def _hide_done_offer(self) -> None:
        if getattr(self, "done_offer", None) is not None:
            self.done_offer.hide()

    def start_page(self) -> int:
        """Kam uvítání doporučí: Analýza; bez knihovny nebo bez modelů Prostředí."""
        if self.library is None:
            return PAGE_ENV
        if not self.settings.use_fake_library and not _has_models(self.settings.models_dir):
            return PAGE_ENV
        return PAGE_BATCH

    # --- nastavení ------------------------------------------------------------

    def _apply_settings(self) -> None:
        self.library = self.settings.make_library()
        self._library_version: str | None = None
        self.env_page.set_library(self.library)
        self.batch_page.set_library(self.library)
        self.batch_page.set_advanced(self.settings.advanced)
        self.env_page.set_advanced(self.settings.advanced)
        self.download_action.setVisible(self.settings.advanced)
        self.protocols_page.set_library(self.library)
        self.results_page.set_library(self.library)
        self.assessment_page.set_library(self.library)
        self.norms_page.set_library(self.library)
        self.dimensions_page.set_library(self.library)
        self.dimensions_page.set_advanced(self.settings.advanced)
        self.runs_page.set_advanced(self.settings.advanced)
        self._apply_folders()
        self.protocols_page.set_advanced(self.settings.advanced)
        self.reload_protocols(self.settings.last_protocol)
        if self.settings.last_input_dir and self.settings.last_input_dir.is_dir():
            self.batch_page.set_folder(self.settings.last_input_dir)
        self.batch_page.set_language(self.settings.last_language)
        title = "SpeechScope"
        sub = tr("aplikace {version}").format(version=__version__)
        if self.settings.use_fake_library:
            title += tr(" [falešná knihovna]")
            sub += tr(" · falešná knihovna")
        self._base_title = title
        if self.nav.currentRow() == PAGE_ASSESS:
            self._show_assess_page()  # jiná knihovna nebo protokoly: průvodce znovu
        self.setWindowTitle(title)
        self.brand_sub.setText(sub)

    def _file_done(self, processed: int, total: int) -> None:
        """Počet hotových do run.json a do historie; tabulku běhu GUI nečte
        (Windows by knihovně zablokovaly přejmenování `.part`)."""
        run_dir = getattr(self, "_running_dir", None)
        if run_dir is None or not run_dir.is_dir():
            return
        overall = self._plan_overall(processed, total)
        self.home_page.set_progress(*(overall or (processed, total)))
        self.runs_page.set_progress(processed, total, overall)
        try:
            write_run_file(
                run_dir,
                status="running",
                kind=self._running_kind,
                protocol=self._running_name,
                label=getattr(self, "_running_label", ""),
                **self._plan_run_fields(),
                processed=processed,
                total=total,
            )
        except OSError:
            return
        self.run_page.refresh_history()

    def _apply_folders(self) -> None:
        """Složky z nastavení do všech stránek, které je ukazují nebo používají."""
        models_dir, work_root = self.settings.models_dir, self.settings.work_root
        # Skryté stránky se naplní až při zobrazení (`_page_shown`), start tak
        # nečeká na vyhodnocení pacientů ani na průchod složkou work.
        shown = self.pages.currentWidget().widget()
        self.results_page.set_work_root(work_root)
        self.assessment_page.set_catalog(self.catalog)
        self.assessment_page.set_work_root(work_root)
        self.assessment_page.set_assessments_dir(
            self.settings.assessments_dir(), load=shown is self.assessment_page
        )
        self.assessment_page.set_eval_defaults(
            self.settings.eval_window, self.settings.eval_same_sex
        )
        self.assessment_page.set_norm_choice(self.settings.norm_choice)
        self.assessment_page.set_norms_dir(self.settings.norms_dir())
        self.norms_page.set_norms_dir(self.settings.norms_dir(), load=shown is self.norms_page)
        self.run_page.set_work_root(work_root)
        self.batch_page.set_work_root(work_root)
        self.env_page.set_work_dir(work_root / "work", scan=shown is self.env_page)
        self.env_page.set_folders(models_dir, work_root)
        self.home_page.set_folders(models_dir, work_root)

    def change_models_dir(self, chosen: Path | None = None) -> None:
        """Složka modelů: dialog (nebo daná cesta v testech), uložit, znovu spojit knihovnu."""
        if chosen is None:
            text = QFileDialog.getExistingDirectory(
                self, tr("Složka s modely"), str(self.settings.models_dir)
            )
            if not text:
                return
            chosen = Path(text)
        self.settings.models_dir = chosen
        self._apply_settings()  # knihovna dostává --models-dir, protokoly se přepočítají
        models_ok = self.start_page() != PAGE_ENV
        self.home_page.set_state(library_ok=self.library is not None, models_ok=models_ok)
        self._sidebar_state(self.library is not None, models_ok)
        if self.library is not None:
            self.env_page.refresh()

    def change_work_root(self, chosen: Path | None = None) -> None:
        if chosen is None:
            text = QFileDialog.getExistingDirectory(
                self, tr("Složka výsledků"), str(self.settings.work_root)
            )
            if not text:
                return
            chosen = Path(text)
        self.settings.work_root = chosen
        self._apply_folders()
        self.results_page.refresh()
        self.run_page.refresh_history()

    def _show_progress(self, text: str) -> None:
        """Postup běhu v nabídce a v titulku, ať je vidět i z jiné stránky."""
        self._last_progress = text
        rows = getattr(self, "_queue_rows", [])
        if text:
            title = getattr(self, "_running_label", "") or getattr(self, "_running_name", "")
            detail = tr("{progress} nahrávek").format(progress=text) if "/" in text else text
            chips: tuple[tuple[str, str], ...] = ()
            summary = ""
            view = self._plan_view(text)
            if view is not None:
                # hodnocení nebo norma s víc úlohami: jedna věc, ne dávka na úlohu
                title, detail, chips, summary, text = view
            self.home_page.set_running(title, detail, chips, summary)
            self.home_page.set_queue(rows, self._queue_finish(rows))
            self.runs_page.set_running(
                title, detail, getattr(self, "_running_dir", None), chips, summary
            )
        else:
            self.home_page.clear_running()
            self.runs_page.clear_running()
        progress = parse_progress(text) if text else None
        badge = text.split()[0] if progress is not None else text
        if rows:  # počet řádků fronty: zbylé úlohy běžícího hodnocení se nepočítají
            badge = f"{badge} +{len(rows)}" if badge else f"+{len(rows)}"
            text = f"{text} (+{len(rows)})" if text else f"+{len(rows)}"
        self.nav.set_badge(PAGE_RUN, badge, progress)
        self.setWindowTitle(f"{text} · {self._base_title}" if text else self._base_title)

    def _sidebar_collapsed(self, collapsed: bool) -> None:
        self.settings.sidebar_collapsed = collapsed

    def _sidebar_state(self, library_ok: bool, models_ok: bool) -> None:
        """Stav prostředí dole v liště, než doběhne doctor (jako štítek na Domů)."""
        if not library_ok:
            self.nav.set_environment("warn", tr("Knihovna není nastavená"))
        elif not models_ok:
            self.nav.set_environment("warn", tr("Chybí modely"))
        else:
            self.nav.set_environment("", tr("Kontroluji prostředí…"))

    def _sidebar_report(self, report: dict[str, Any] | None) -> None:
        if report is None:
            self.nav.set_environment("missing", tr("Knihovnu nejde spustit"))
        elif report.get("all_ready"):
            self.nav.set_environment("ok", tr("Prostředí v pořádku"))
        else:
            self.nav.set_environment("warn", tr("V prostředí něco chybí"))

    def make_quality_dialog(self) -> QualityThresholdsDialog:
        return QualityThresholdsDialog(self)

    def edit_quality_thresholds(self) -> bool:
        """Prahy kontroly kvality…: po uložení se stránky překreslí, nic se nepřepočítává."""
        if self.make_quality_dialog().exec() != QDialog.DialogCode.Accepted:
            return False
        self.quality_changed()
        return True

    def quality_changed(self) -> None:
        """Nové prahy: Výsledky, Pacienti, Normy a varování na Analýze znovu podle nich."""
        if self.results_page._frame is not None:
            self.results_page._refresh()
        self.assessment_page.refresh()
        self.norms_page.reload(select=self.norms_page._current_path())
        self.batch_page._update_short_warning()

    def _open_settings(self) -> None:
        language_before = self.settings.ui_language
        scale_before = self.settings.font_scale
        dialog = SettingsDialog(self.settings, self)
        accepted = dialog.exec()
        if dialog.quality_edited:
            self.quality_changed()  # prahy se uložily hned, i když se Nastavení zrušilo
        if accepted:
            self._apply_settings()
            if self.settings.font_scale != scale_before:
                app = QApplication.instance()
                if app is not None:
                    theme.apply_scale(app, theme.FONT_SCALES.get(self.settings.font_scale, 1.0))
            if self.settings.ui_language != language_before:
                self._offer_restart()

    def _offer_restart(self) -> None:
        """Jazyk se projeví až po novém spuštění; nabídnout ho hned, ne během výpočtu."""
        if self.run_page.runner.running or self._queue:
            QMessageBox.information(
                self,
                tr("SpeechScope"),
                tr("Jazyk aplikace se změní po novém spuštění, až doběhne výpočet."),
            )
            return
        answer = QMessageBox.question(
            self,
            tr("Změna jazyka"),
            tr("Jazyk aplikace se projeví po novém spuštění. Restartovat teď?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.restart()

    def restart(self) -> bool:
        """Spustí novou instanci se stejnými přepínači a tuhle zavře."""
        program, args = restart_command()
        if not QProcess.startDetached(program, args):
            QMessageBox.warning(
                self, tr("SpeechScope"), tr("Novou instanci se nepodařilo spustit.")
            )
            return False
        QTimer.singleShot(0, self.close)
        return True

    def download_models(self) -> None:
        if self.library is None:
            QMessageBox.warning(self, tr("SpeechScope"), tr("Knihovna není nastavená."))
            return
        dialog = ModelsDownloadDialog(self.library, self.settings.models_dir, self)
        dialog.exec()
        if dialog.downloaded:
            self.library.clear_cache()
        self.env_page.refresh()  # i po neúspěchu: uvítání a Prostředí mají ukázat pravdu

    def install_models(self, archive: Path | None = None) -> None:
        if self.library is None:
            QMessageBox.warning(self, tr("SpeechScope"), tr("Knihovna není nastavená."))
            return
        dialog = ModelsInstallDialog(self.library, self.settings.models_dir, self, archive=archive)
        dialog.exec()
        if dialog.installed:
            self.library.clear_cache()
        self.env_page.refresh()  # i po neúspěchu: uvítání a Prostředí mají ukázat pravdu

    # --- diagnostika -----------------------------------------------------------

    def save_diagnostics(self, target: Path | None = None) -> Path | None:
        """Zip pro podporu: bez dialogu, když je `target` daný (testy)."""
        if target is None:
            chosen, _ = QFileDialog.getSaveFileName(
                self,
                tr("Uložit diagnostický balíček"),
                str(self.settings.work_root / default_name()),
                tr("Zip (*.zip)"),
            )
            if not chosen:
                return None
            target = Path(chosen)
        try:
            members = build_bundle(
                target,
                settings=self.settings,
                library=self.library,
                report=self.env_page.report,
            )
        except OSError as exc:
            QMessageBox.warning(
                self,
                tr("SpeechScope"),
                tr("Balíček se nepodařilo uložit: {error}").format(error=exc),
            )
            return None
        self.statusBar().showMessage(
            tr("Diagnostika uložena: {path} ({n} souborů)").format(path=target, n=len(members)),
            10000,
        )
        return target

    # --- protokoly ------------------------------------------------------------

    def reload_protocols(self, current: str = "") -> None:
        """Znovu načte protokoly z disku do stránek Data i Protokoly."""
        folder = self.settings.protocols_dir()
        protocols = all_protocols(folder)
        if not current:
            chosen = self.batch_page.current_protocol()
            current = chosen.name if chosen is not None else ""
        self.batch_page.set_protocols(protocols, current=current)
        self.protocols_page.set_protocols(
            protocols, folder, current=self.protocols_page.current_name()
        )

    # --- běh ------------------------------------------------------------------

    # --- běh a fronta ------------------------------------------------------------

    # --- běh a fronta ------------------------------------------------------------

    # --- běh a fronta ------------------------------------------------------------

    def _start_batch(self, proto: Protocol, inputs: list[Path]) -> None:
        if self.library is None:
            QMessageBox.warning(self, tr("SpeechScope"), tr("Knihovna není nastavená."))
            return
        self.settings.last_protocol = proto.name
        self.settings.last_language = self.batch_page.language_code()
        if inputs:
            self.settings.last_input_dir = inputs[0].parent
        self._submit(
            Job(
                kind="extract",
                proto=proto,
                inputs=list(inputs),
                manifest=self.batch_page.manifest(),
                language=self.batch_page.language_code(),
                durations=self.batch_page.durations_for(list(inputs)),
                label=self.batch_page.run_label(),
            ),
            home_when_queued=True,
        )

    def _start_prepare(self, kind: str, proto: Protocol, inputs: list[Path], options: dict) -> None:
        """Jen segmentace nebo jen přepis do pracovní složky (rozšířený režim)."""
        if self.library is None:
            QMessageBox.warning(self, tr("SpeechScope"), tr("Knihovna není nastavená."))
            return
        self.settings.last_language = self.batch_page.language_code()
        self._submit(
            Job(
                kind=kind,
                proto=proto,
                inputs=list(inputs),
                options=dict(options),
                language=self.batch_page.language_code(),
                label=self.batch_page.run_label(),
            ),
            home_when_queued=True,
        )

    def _start_runs(self, kind: str, runs: list, options: dict) -> None:
        """Víc úloh z Analýzy (manifest se sloupcem task): samostatný běh na úlohu.

        Rozhodnuto 31. 10. 2026: běhy bez skupiny, s názvem „název · úloha“; bez
        názvu se jmenují podle protokolu jako jindy. Jedna otázka na frontu."""
        if self.library is None:
            QMessageBox.warning(self, tr("SpeechScope"), tr("Knihovna není nastavená."))
            return
        page = self.batch_page
        label = page.run_label()
        language = page.language_code()
        manifest = page.manifest() if kind == "extract" else None
        jobs: list[Job] = []
        for proto, inputs in runs:
            paths = list(inputs)
            jobs.append(
                Job(
                    kind=kind,
                    proto=proto,
                    inputs=paths,
                    options=dict(options),
                    manifest=manifest,
                    language=language,
                    durations=page.durations_for(paths) if kind == "extract" else [],
                    label=tr("{label} · {task}").format(label=label, task=tasks.label(proto.task))
                    if label
                    else "",
                )
            )
        if not jobs:
            return
        self.settings.last_language = language
        if kind == "extract":
            self.settings.last_protocol = jobs[0].proto.name
        if jobs[0].inputs:
            self.settings.last_input_dir = jobs[0].inputs[0].parent
        queued = len(self._queue)
        running = self.run_page.runner.running
        self._submit_all(jobs, home_when_queued=True)
        if not running or len(self._queue) > queued:  # spuštěno nebo zařazeno, ne Ne
            page.clear_run_label()

    def rerun_failed(self, run_dir: Path, paths: list[Path]) -> bool:
        """Stejný protokol jen nad nahrávkami s chybou; výsledek se vloží do původní tabulky."""
        if self.library is None:
            QMessageBox.warning(self, tr("SpeechScope"), tr("Knihovna není nastavená."))
            return False
        try:
            proto = Protocol.load(run_dir / "protocol.yaml")
        except Exception as exc:  # rozbitý soubor  # noqa: BLE001
            QMessageBox.warning(
                self,
                tr("SpeechScope"),
                tr("Protokol běhu nejde načíst: {error}").format(error=exc),
            )
            return False
        missing = [p for p in paths if not p.is_file()]
        inputs = [p for p in paths if p.is_file()]
        if missing:
            QMessageBox.information(
                self,
                tr("SpeechScope"),
                tr("Tyto nahrávky už neexistují a přeskočí se:\n{names}").format(
                    names="\n".join(str(p) for p in missing[:10])
                ),
            )
        if not inputs:
            return False
        manifest_path = run_dir / "manifest.csv"
        manifest = read_manifest(manifest_path) if manifest_path.is_file() else None
        transcript = proto.config.get("transcript", {}) if isinstance(proto.config, dict) else {}
        self._submit(
            Job(
                kind="extract",
                proto=proto,
                inputs=inputs,
                manifest=manifest,
                language=str(transcript.get("language") or ""),
                durations=[duration_seconds(p) for p in inputs],
                merge_into=run_dir / "features.csv",
                label=tr("Znovu chybné · {name}").format(name=origin.display_name)
                if (origin := read_run(run_dir)) is not None
                else "",
            )
        )
        return True

    # --- nová norma -------------------------------------------------------------

    def norm_source_runs(self) -> list[RunInfo]:
        """Hotové běhy výpočtu feature, ze kterých jde normu sestavit nebo doplnit
        (ne běžící, ne jen segmentace či přepis, ne běhy jiné normy)."""
        out = []
        for run in list_runs(self.settings.work_root):
            if run.status == "running" or run.prepare or run.norm or not run.rows:
                continue
            if (run.dir / "features.csv").is_file():
                out.append(run)
        return out

    def make_new_norm_dialog(self, extend: NormPlan | None = None) -> NewNormDialog:
        combo = self.batch_page.language
        languages = [str(combo.itemData(i)) for i in range(combo.count())]
        return NewNormDialog(
            all_protocols(self.settings.protocols_dir()),
            self.settings.norms_dir(),
            advanced=self.settings.advanced,
            languages=languages,
            language=self.batch_page.language_code() or "cs",
            rate_lookup=self.settings.seconds_per_audio_minute,
            runs=self.norm_source_runs(),
            extend=extend,
            patients={p.key for p in self.catalog.patients() if p.visits},
            parent=self,
        )

    def new_norm(self) -> None:
        """Průvodce Nová norma; po Spustit dávky po úlohách do fronty, z hotových běhů
        se norma sestaví hned."""
        if self.library is None:
            QMessageBox.warning(self, tr("SpeechScope"), tr("Knihovna není nastavená."))
            return
        dialog = self.make_new_norm_dialog()
        if dialog.exec():
            self.start_norm(dialog.plan())

    def start_norm(self, plan: NormPlan) -> int:
        """Zařadí dávky plánu; plán bez dávek k výpočtu (z hotových běhů) rovnou sestaví."""
        if not plan.remaining():
            plan.save()
            self._finish_norm(plan)
            return 0
        return self.start_plan("norm", plan)

    def add_controls(self, folder: Path) -> int:
        """Přidat kontroly k vlastní normě (průvodce v režimu doplnění)."""
        if self._plan_busy("norm", folder):
            self.statusBar().showMessage(tr("Dávka normy ještě běží."), 6000)
            return 0
        plan = load_plan(folder)
        if plan is None:
            self.statusBar().showMessage(tr("Norma nemá uložené zdroje, doplnit nejde."), 8000)
            return 0
        dialog = self.make_new_norm_dialog(extend=plan)
        if not dialog.exec():
            return 0
        ext, replace = dialog.extension()
        return self.extend_norm(plan, ext, replace=replace)

    def extend_norm(self, plan: NormPlan, ext: Extension, *, replace: bool) -> int:
        """Přidá kontroly do plánu; z hotových běhů normu hned sestaví znovu, nahrávky
        zařadí jako dávky (norma zůstane použitelná). Vrátí počet zařazených dávek."""
        added, skipped = extend_plan(plan, ext, replace=replace)
        if not added:
            self.statusBar().showMessage(
                tr("Nic se nepřidalo: všech {n} nahrávek už v normě je.").format(n=skipped), 8000
            )
            return 0
        pending = [t for t in plan.tasks if t.added and t.status == PENDING]
        if not pending:
            plan.save()
            self._finish_norm(plan)
            return 0
        self._drop_queued("norm", plan.folder)
        return self.start_plan("norm", plan, only=pending)

    # --- plány dávek (norma) ---------------------------------------------------

    def _plan_load(self, kind: str, key: Path):  # noqa: ANN202
        """Plán podle druhu a klíče; výjimka, když plán mezitím zmizel."""
        if kind == "norm":
            return NormPlan.load(key)
        if kind == "assessment":
            return AssessmentPlan.load(key)
        raise ValueError(tr("Neznámý druh plánu: {kind}").format(kind=kind))

    def _plans_changed(self, kind: str, select: Path | None = None) -> None:
        if kind == "norm":
            self.norms_page.reload(select=select)
        elif kind == "assessment":
            self.assessment_page.refresh(
                select=select.name.removesuffix(PLAN_SUFFIX) if select is not None else None
            )

    def start_plan(self, kind: str, plan, only: list | None = None) -> int:  # noqa: ANN001
        """Uloží plán a zařadí jeho nespočítané dávky (nebo jen `only`); vrátí, kolik
        jich zařadil."""
        plan.save()
        queued = {(j.plan, j.plan_task) for j in self._queue if j.plan_kind == kind}
        running = getattr(self, "_running_plan", None) if self.run_page.runner.running else None
        running_key = (running[1], running[2]) if running and running[0] == kind else None
        jobs = [
            self._plan_job(kind, plan, task)
            for task in (plan.remaining() if only is None else only)
            if (plan.key, task.key) not in queued and (plan.key, task.key) != running_key
        ]
        self._submit_all(jobs)
        self._plans_changed(kind, select=plan.key)
        return len(jobs)

    def _plan_job(self, kind: str, plan, task) -> Job:  # noqa: ANN001
        return Job(
            kind="extract",
            proto=task.proto(),
            inputs=list(task.inputs),
            manifest=plan.manifest_for(task),
            language=plan.language,
            durations=[duration_seconds(p) for p in task.inputs],
            label=plan.title(task),
            plan_kind=kind,
            plan=plan.key,
            plan_task=task.key,
            subject=self._plan_subject(kind, plan),
            plan_group=not getattr(plan, "multi", False),
            plan_type=self._plan_type(kind, plan),
            plan_patients=len(plan.subjects()) if kind == "assessment" and plan.multi else 0,
            plan_visits=self._plan_visits(kind, plan),
        )

    @staticmethod
    def _plan_visits(kind: str, plan) -> tuple[str, ...]:  # noqa: ANN001
        """Data vyšetření plánu jednoho pacienta (do `run.json`, karta ve Výsledcích)."""
        if kind != "assessment" or not getattr(plan, "multi", False):
            return ()
        if len(plan.subjects()) != 1:
            return ()
        return tuple(sorted({p.visit for p in plan.people.values() if p.subject and p.visit}))

    @staticmethod
    def _plan_type(kind: str, plan) -> str:  # noqa: ANN001
        """Hodnocení s víc vyšetřeními: Vývoj v čase (jeden pacient), nebo Víc pacientů."""
        if kind != "assessment" or not getattr(plan, "multi", False):
            return ""
        return "series" if len(plan.subjects()) == 1 else "multi"

    @staticmethod
    def _plan_subject(kind: str, plan) -> str:  # noqa: ANN001
        if kind != "assessment":
            return ""
        if not plan.multi:
            return plan.patient.subject
        subjects = plan.subjects()
        return subjects[0] if len(subjects) == 1 else ""

    def _submit_all(self, jobs: list[Job], *, home_when_queued: bool = False) -> None:
        """Víc dávek naráz (nová norma): jedna otázka na frontu, ne za každou dávku.

        `home_when_queued` (Analýza): po zařazení do fronty přejde na Domů, kde pruh
        „právě běží“ ukáže i frontu; dřív se po Spustit nic viditelného nestalo."""
        if not jobs:
            return
        if self.run_page.runner.running:
            answer = QMessageBox.question(
                self,
                tr("Zařadit do fronty"),
                tr(
                    "Právě běží: {running}.\n"
                    "Zařadit {name} do fronty? Spustí se, až běžící výpočet skončí."
                ).format(running=self._running_name, name=self._queue_title(jobs[0])),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self._queue.extend(jobs)
            self._show_queue()
            self.statusBar().showMessage(
                tr("Zařazeno do fronty: {name}.").format(name=self._queue_title(jobs[0])),
                8000,
            )
            if home_when_queued:
                self.nav.setCurrentRow(PAGE_HOME)
            return
        else:
            self._queue.extend(jobs[1:])
            self._launch(jobs[0])
        self._show_queue()

    def _running_norm_text(self) -> str:
        """Složka plánu normy pro run.json; Hodnocení takové běhy nenabízí."""
        running = getattr(self, "_running_plan", None)
        return str(running[1]) if running and running[0] == "norm" else ""

    def _plan_run_fields(self) -> dict[str, Any]:
        """Do run.json: `norm` u dávky normy, `assessment` a `patient` u dávky hodnocení,
        verze knihovny a feature, kterými se počítalo."""
        running = getattr(self, "_running_plan", None)
        assessment = ""
        plan_type = ""
        if running and running[0] == "assessment":
            # i dávka s víc vyšetřeními patří pod Hodnocení (1. 11. 2026): `assessment` je
            # pak id plánu a `plan_type` říká, že karta je plán, ne jedno vyšetření
            assessment = Path(running[1]).name.removesuffix(PLAN_SUFFIX)
            if not getattr(self, "_running_group", True):
                plan_type = getattr(self, "_running_plan_type", "") or "multi"
        task = task_of_key(str(running[2])) if running else ""  # klíč dávky bez data a pořadí
        return {
            "norm": self._running_norm_text(),
            "assessment": assessment,
            "patient": getattr(self, "_running_subject", "") if assessment else "",
            "plan_type": plan_type,
            "patients": getattr(self, "_running_patients", 0) if plan_type == "multi" else 0,
            "visits": list(getattr(self, "_running_visits", ())) if plan_type == "series" else [],
            # dávka vlastní úlohy: knihovna zná jen základní úlohu, historie a index vlastní
            "task": task if tasks.is_custom(task) else "",
            "library_version": self._library_version_text(),
            "feature_versions": dict(getattr(self, "_running_versions", {}) or {}),
        }

    def _library_version_text(self) -> str:
        """Verze knihovny jednou za nastavení (podproces), do run.json a normy."""
        if self._library_version is None:
            version = ""
            if self.library is not None:
                try:
                    version = self.library.version()
                except LibraryError:
                    version = ""
            self._library_version = version
        return self._library_version

    def _feature_versions(self, proto: Protocol) -> dict[str, str]:
        """Verze feature, které dávka počítá, z katalogu knihovny (do run.json).

        Prázdný výběr v protokolu = všechny feature úlohy. Norma si je pak
        opíše a Hodnocení pozná, že se feature od spočítání kontrol změnila."""
        if self.library is None:
            return {}
        try:
            catalog = self.library.features(proto.task)
        except LibraryError:
            return {}
        wanted = set(proto.features)
        return {
            f.name: f.version for f in catalog if f.version and (not wanted or f.name in wanted)
        }

    def _plan_status(self, status: str, run_dir: Path | None):  # noqa: ANN202
        kind, key, task = self._running_plan or ("", None, "")
        if key is None:
            return None
        try:
            plan = self._plan_load(kind, key)
        except (OSError, ValueError, KeyError):
            return None  # plán mezitím zahozený
        plan.set_status(task, status, run_dir)
        return plan

    def _plan_finished(self, status: str, run_dir: Path | None) -> None:
        kind = self._running_plan[0] if self._running_plan else ""
        plan = self._plan_status(status, run_dir)
        self._running_plan = None
        if plan is not None and plan.complete:
            self._finish_plan(kind, plan)
        self._plans_changed(kind)

    def _finish_plan(self, kind: str, plan) -> bool:  # noqa: ANN001
        if kind == "norm":
            return self._finish_norm(plan)
        if kind == "assessment":
            return self._finish_assessment(plan)
        return False

    def _finish_norm(self, plan: NormPlan) -> bool:
        try:
            norm = finish_plan(plan, self._library_version_text())
        except (ValueError, OSError) as exc:
            self.statusBar().showMessage(
                tr("Normu se nepodařilo sestavit: {error}").format(error=exc), 10000
            )
            return False
        self.statusBar().showMessage(
            tr("Norma {name} je hotová: {n} kontrol.").format(
                name=norm.info.display_name, n=norm.subjects
            ),
            10000,
        )
        self.norms_page.reload(select=plan.folder)
        self.assessment_page.reload_norms()
        return True

    # --- hodnocení z nahrávek -----------------------------------------------------

    def clear_patients(self, *, confirm: bool = True) -> int:
        """Všichni pacienti a hodnocení pryč z katalogu, rozpracované plány do Koše.

        Běhy ve Výsledcích, normy a protokoly zůstanou. Vrátí počet smazaných hodnocení;
        když se hodnocení právě počítá, nic nesmaže."""
        busy = any(j.plan_kind == "assessment" for j in self._queue) or (
            self.run_page.runner.running
            and (getattr(self, "_running_plan", None) or ("",))[0] == "assessment"
        )
        if busy:
            self.statusBar().showMessage(
                tr("Hodnocení se právě počítá, pacienty teď smazat nejde."), 8000
            )
            return 0
        n_assessments = len(self.catalog.assessments())
        n_patients = len(self.catalog.patients())
        if confirm:
            answer = QMessageBox.question(
                self,
                tr("Smazat pacienty a hodnocení"),
                tr(
                    "Smaže se {p} pacientů a {a} hodnocení z katalogu aplikace a rozpracovaná "
                    "hodnocení. Běhy ve Výsledcích, normy a protokoly zůstanou. Smazat?"
                ).format(p=n_patients, a=n_assessments),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return 0
        _patients, deleted = self.catalog.clear_patients()
        for plan in self.settings.assessments_dir().glob(f"*{PLAN_SUFFIX}"):
            try:
                send_to_trash(plan)
            except OSError:
                continue
        self.assessment_page.refresh()
        self.results_page.refresh()
        self.statusBar().showMessage(tr("Smazáno {n} hodnocení.").format(n=deleted), 6000)
        return deleted

    def _log_env_timing(self, values: dict) -> None:
        """Časy kontroly prostředí do startup.log (první po spuštění = „start“)."""
        trigger = "manual" if getattr(self, "_env_logged", False) else "start"
        self._env_logged = True
        startup_log.append(self.settings.startup_log(), startup_log.env_line(trigger, values))

    def _assessment_build_kwargs(self) -> dict[str, Any]:
        combo = self.batch_page.language
        return {
            "advanced": self.settings.advanced,
            "languages": [str(combo.itemData(i)) for i in range(combo.count())],
            "language": self.batch_page.language_code() or "cs",
            "rate_lookup": self.settings.seconds_per_audio_minute,
            "patients_lookup": self._series_patients,
            "run_protocol": self._run_protocol,
            "norms_lookup": self.assessment_page.norms,
            "norm_key_for": self.assessment_page.norm_key_for,
        }

    def _run_protocol(self, key: str) -> Protocol | None:
        """Protokol, kterým se počítal běh (`protocol.yaml`); Vývoj v čase: jako minule."""
        path = self.settings.work_root / key / "protocol.yaml"
        return Protocol.load(path) if path.is_file() else None

    def _series_patients(self) -> list[SeriesPatient]:
        """Pacienti z katalogu s dosavadními vyšetřeními (Vývoj v čase: šedé řádky)."""
        catalog = getattr(self, "catalog", None)
        if catalog is None:
            return []
        visits: dict[str, list[Assessment]] = {}
        for assessment in catalog.assessments():
            visits.setdefault(patient_key(assessment.subject), []).append(assessment)
        return [
            SeriesPatient(row.subject, row.sex, row.birth_year, visits.get(row.key, []))
            for row in catalog.patients()
        ]

    def _remember_birth_year(self, builder: AssessmentBuildWidget) -> None:
        """Rok narození z Vývoje v čase k pacientovi do katalogu (příště se doplní sám)
        a norma z průvodce jako norma pacienta (hodnocení podle normy, 1. 11. 2026)."""
        key = builder.norm_key()
        if key:
            if builder.mode() == "multi":
                subjects = sorted({p.subject for p in builder.people().values() if p.subject})
            elif builder.mode() == "series":
                subjects = [builder.series.subject_text()]
            else:
                subjects = [builder.subject.text().strip()]
            for subject in subjects:
                self.assessment_page.set_patient_norm(subject, key)
        year = builder.birth_year()
        catalog = getattr(self, "catalog", None)
        if year is not None and catalog is not None:
            catalog.set_birth_year(builder.series.subject_text(), year)

    def make_assessment_build_dialog(self) -> AssessmentFromRecordingsDialog:
        return AssessmentFromRecordingsDialog(
            all_protocols(self.settings.protocols_dir()),
            self.settings.assessments_dir(),
            parent=self,
            **self._assessment_build_kwargs(),
        )

    def make_assessment_build_widget(self) -> AssessmentBuildWidget:
        return AssessmentBuildWidget(
            all_protocols(self.settings.protocols_dir()),
            self.settings.assessments_dir(),
            **self._assessment_build_kwargs(),
        )

    def new_assessment_from_recordings(self) -> None:
        """Průvodce Hodnocení z nahrávek; po Spustit dávky po úlohách do fronty."""
        if self.library is None:
            QMessageBox.warning(self, tr("SpeechScope"), tr("Knihovna není nastavená."))
            return
        dialog = self.make_assessment_build_dialog()
        if dialog.exec():
            self._remember_birth_year(dialog.widget)
            self.start_plan("assessment", dialog.plan())

    def recompute_by_norm(self, ids: list[str], norm_key: str, *, confirm: bool = True) -> int:
        """Přepočet hodnocení s protokoly normy (Přepočítat podle této normy…, 1. 11. 2026);
        vrátí počet zařazených dávek."""
        norm = next((n for n in self.assessment_page.norms() if str(n.path) == norm_key), None)
        if norm is None or not ids:
            return 0
        found, missing = norm_protocols(norm, all_protocols(self.settings.protocols_dir()))
        if confirm:
            text = tr(
                "Úlohy, které se počítaly jiným protokolem než kontroly normy {norm}, se "
                "spočítají znovu protokolem normy ({n} vyšetření). Hodnocení se po skončení "
                "přepíší, dosavadní běhy zůstanou ve Výsledcích pod Hodnocením jako nahrazené."
            ).format(norm=norm.info.display_name, n=len(ids))
            if missing:
                text += "\n\n" + tr("Protokol normy tu chybí pro: {tasks}.").format(
                    tasks=", ".join(tasks.label(t) for t in missing)
                )
            answer = QMessageBox.question(
                self,
                tr("Přepočítat podle normy"),
                text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return 0
        total = 0
        for assessment_id in ids:
            total += self.recompute_assessment(
                assessment_id,
                confirm=False,
                protocols=found,
                norm_language=norm.info.language or None,
                norm=norm.info.name,
            )
        return total

    def recompute_assessment(
        self,
        assessment_id: str,
        *,
        confirm: bool = True,
        protocols: dict | None = None,
        norm_language: str | None = None,
        norm: str | None = None,
    ) -> int:
        """Hotové hodnocení spočítat znovu současnou knihovnou; vrátí počet dávek.

        Plán má id hodnocení, po poslední dávce `finish_plan` hodnocení přepíše
        (stejné id, nové odkazy na běhy). Dosavadní běhy zůstávají ve Výsledcích,
        pod Hodnocením jako šedá karta „nahrazeno přepočtem“ (`retire_assessment_runs`)."""
        plan_path = self.settings.assessments_dir() / f"{assessment_id}{PLAN_SUFFIX}"
        if plan_path.exists() or self._plan_busy("assessment", plan_path):
            self.statusBar().showMessage(tr("Hodnocení se už počítá."), 6000)
            return 0
        plan, problems = self.assessment_page.recompute_plan(
            assessment_id, protocols=protocols, norm_language=norm_language, norm=norm
        )
        if plan is None:
            self.statusBar().showMessage(
                tr("Hodnocení nejde přepočítat: {why}").format(why="; ".join(problems)), 10000
            )
            return 0
        if confirm:
            answer = QMessageBox.question(
                self,
                tr("Přepočítat hodnocení"),
                tr(
                    "Nahrávky hodnocení {subject} se spočítají znovu současnou knihovnou "
                    "({n} dávek). Hodnocení se po skončení nahradí, dosavadní běhy zůstanou "
                    "ve Výsledcích pod Hodnocením jako nahrazené."
                ).format(subject=plan.patient.subject, n=len(plan.tasks)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return 0
        retire_assessment_runs(self.settings.work_root, assessment_id)
        return self.start_plan("assessment", plan)

    def _finish_assessment(self, plan: AssessmentPlan) -> bool:
        try:
            assessments = finish_assessment_plan(
                plan, AssessmentStore(self.settings.assessments_dir(), self.catalog)
            )
        except (ValueError, OSError) as exc:
            self.statusBar().showMessage(
                tr("Hodnocení se nepodařilo založit: {error}").format(error=exc), 10000
            )
            return False
        if len(assessments) == 1:
            self.statusBar().showMessage(
                tr("Hodnocení {subject} je hotové.").format(subject=assessments[0].subject), 10000
            )
            # karta běhů nese id plánu; u plánu z mřížky vyšetření je jiné než id hodnocení
            self._merge_finished_groups(only=plan.id)
        else:
            self.statusBar().showMessage(
                tr("Založeno {n} vyšetření ({p}).").format(
                    n=len(assessments), p=patients_text(len({a.subject for a in assessments}))
                ),
                10000,
            )
        self.assessment_page.refresh(select=assessments[0].id)
        if not self._queue:
            self._after_batch_page = PAGE_ASSESSMENT  # _batch_finished místo Výsledků
        return True

    def _merge_finished_groups(self, *, only: str | None = None) -> int:
        """Hotová vyšetření s plochými běhy přesune do jedné složky; vrátí, kolik jich sloučil.

        Rozpracované (plán ještě existuje, dávka běží nebo čeká) se nechají. Když
        přesun nejde (otevřený soubor), zůstanou ploché a zkusí se při příštím
        otevření Výsledků. Plán z mřížky vyšetření (`plan_type` series) se sloučí,
        jen když z něj vzniklo jediné hodnocení (`_single_assessment`); běhy víc
        vyšetření nebo víc pacientů zůstávají ploché."""
        merged = 0
        assessments: list | None = None  # katalog se čte nejvýš jednou a jen když je třeba
        running = getattr(self, "_running_plan", None) if self.run_page.runner.running else None
        for entry in group_runs(list_runs(self.settings.work_root)):
            if not isinstance(entry, RunGroup) or entry.dir is not None:
                continue
            if entry.plan_type == "multi" or entry.retired:
                # běh patří k víc pacientům, nebo ho nahradil přepočet: zůstane plochý,
                # sdruží ho jen karta
                continue
            if only is not None and entry.key != only:
                continue
            if entry.plan_type:
                if assessments is None:
                    assessments = list(self.catalog.assessments())
                if not self._single_assessment(entry, assessments):
                    continue
            plan_path = self.settings.assessments_dir() / f"{entry.key}{PLAN_SUFFIX}"
            if plan_path.exists() or entry.status == "running":
                continue
            if running and running[0] == "assessment" and running[1] == plan_path:
                continue
            if any(j.plan_kind == "assessment" and j.plan == plan_path for j in self._queue):
                continue
            try:
                _group_dir, moved = merge_assessment_runs(self.settings.work_root, entry)
            except OSError as exc:
                self.statusBar().showMessage(
                    tr("Běhy vyšetření {name} zatím nejde sloučit do jedné složky: {error}").format(
                        name=entry.display_name, error=exc
                    ),
                    8000,
                )
                continue
            for old, new in moved:
                self._run_moved(old, new)
            merged += 1
        return merged

    @staticmethod
    def _single_assessment(group: RunGroup, assessments: list) -> bool:
        """Běhy plánu z mřížky vyšetření patří jedinému hodnocení (jedno vyšetření).

        Průvodce jede přes mřížku i pro jedno vyšetření; takové běhy jdou do jedné
        složky jako dřív. Víc dat v plánu, nebo běh, na který ukazuje víc hodnocení
        (dvě vyšetření téhož dne s různou poznámkou) či žádné, zůstává plochý."""
        if len(group.visits) > 1:
            return False
        keys = {run.key for run in group.runs}
        owners = {a.id for a in assessments if any(ref.run in keys for ref in a.recordings)}
        return len(owners) == 1

    def discard_assessment_plan(self, key: Path, *, confirm: bool = True) -> bool:
        """Rozpracované hodnocení zahodit; spočítané běhy zůstávají ve Výsledcích."""
        if self._plan_busy("assessment", key):
            self.statusBar().showMessage(tr("Dávka hodnocení ještě běží, nejdřív ji zrušte."), 6000)
            return False
        if confirm:
            answer = QMessageBox.question(
                self,
                tr("Zahodit hodnocení"),
                tr("Zahodit rozpracované hodnocení? Spočítané běhy zůstanou ve Výsledcích."),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        self._drop_queued("assessment", key)
        try:
            key.unlink(missing_ok=True)
        except OSError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return False
        self.assessment_page.refresh()
        return True

    def _plan_busy(self, kind: str, key: Path) -> bool:
        running = getattr(self, "_running_plan", None)
        return bool(
            self.run_page.runner.running and running and running[0] == kind and running[1] == key
        )

    def _drop_queued(self, kind: str, key: Path) -> None:
        self._queue = [j for j in self._queue if not (j.plan_kind == kind and j.plan == key)]
        self._show_queue()

    def build_norm(self, folder: Path) -> bool:
        return self.build_plan("norm", folder)

    def build_plan(self, kind: str, key: Path) -> bool:
        """Sestavit z hotových dávek (rozpracovaná norma)."""
        if self._plan_busy(kind, key):
            self.statusBar().showMessage(tr("Dávka plánu ještě běží."), 6000)
            return False
        try:
            plan = self._plan_load(kind, key)
        except (OSError, ValueError, KeyError) as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return False
        self._drop_queued(kind, key)
        return self._finish_plan(kind, plan)

    def resume_norm(self, folder: Path) -> int:
        return self.resume_plan("norm", folder)

    def resume_plan(self, kind: str, key: Path) -> int:
        try:
            plan = self._plan_load(kind, key)
        except (OSError, ValueError, KeyError) as exc:
            self.statusBar().showMessage(str(exc), 6000)
            return 0
        queued = self.start_plan(kind, plan)
        if not queued:
            self.statusBar().showMessage(tr("Zbývající dávky už běží nebo čekají ve frontě."), 6000)
        return queued

    def recompute_norm(self, folder: Path, *, confirm: bool = True) -> int:
        """Hotovou normu spočítat znovu současnou knihovnou; vrátí počet zařazených dávek.

        Dávky jdou stejnou cestou jako u nové normy (tytéž protokoly i tabulka
        kontrol), stará norma zůstává použitelná, dokud ji `finish_plan` nepřepíše.
        """
        if self._plan_busy("norm", folder):
            self.statusBar().showMessage(tr("Dávka normy ještě běží."), 6000)
            return 0
        plan = load_plan(folder)
        if plan is None:
            self.statusBar().showMessage(tr("Norma nemá uložené zdroje, přepočítat nejde."), 8000)
            return 0
        missing = plan.missing_inputs()
        if missing:
            self.statusBar().showMessage(
                tr("Chybí {n} nahrávek normy, přepočítat nejde: {first}").format(
                    n=len(missing), first=missing[0]
                ),
                10000,
            )
            return 0
        if confirm:
            answer = QMessageBox.question(
                self,
                tr("Přepočítat normu"),
                tr(
                    "Všechny dávky normy {name} se spočítají znovu současnou knihovnou "
                    "({n} dávek). Nynější norma zůstane použitelná, dokud přepočet "
                    "neskončí, pak se přepíše."
                ).format(name=plan.info.display_name, n=len(plan.tasks)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return 0
        self._drop_queued("norm", folder)
        plan.reset_for_recompute()
        return self.start_plan("norm", plan)

    def discard_norm(self, folder: Path, *, confirm: bool = True) -> bool:
        """Rozpracovanou normu do Koše; spočítané běhy zůstávají ve Výsledcích.

        U normy, která se počítá znovu, jen zruší přepočet a starou normu nechá."""
        if self._plan_busy("norm", folder):
            self.statusBar().showMessage(tr("Dávka normy ještě běží, nejdřív ji zrušte."), 6000)
            return False
        plan = load_plan(folder)
        if plan is not None and plan.recomputing:
            if confirm:
                answer = QMessageBox.question(
                    self,
                    tr("Zrušit přidání kontrol") if plan.extending else tr("Zrušit přepočet"),
                    (
                        tr(
                            "Zrušit přidání kontrol k normě {name}? Norma zůstane beze změny, "
                            "dávky ve frontě se zruší, spočítané běhy zůstanou ve Výsledcích."
                        )
                        if plan.extending
                        else tr(
                            "Zrušit přepočet normy {name}? Dosavadní norma zůstane, dávky "
                            "ve frontě se zruší, spočítané běhy zůstanou ve Výsledcích."
                        )
                    ).format(name=plan.info.display_name),
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return False
            self._drop_queued("norm", folder)
            plan.cancel_recompute()
            self.norms_page.reload(select=folder)
            return True
        if confirm:
            answer = QMessageBox.question(
                self,
                tr("Zahodit normu"),
                tr(
                    "Zahodit rozpracovanou normu? Plán půjde do Koše, spočítané běhy "
                    "zůstanou ve Výsledcích.\n{path}"
                ).format(path=folder),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        self._drop_queued("norm", folder)
        try:
            send_to_trash(folder)
        except OSError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return False
        self.norms_page.reload()
        return True

    # --- mazání běhů ---------------------------------------------------------------

    def rename_run(self, info: RunInfo | RunGroup, label: str | None = None) -> bool:
        """Vlastní název běhu (dialog, nebo daný text v testech); prázdný = podle protokolu."""
        if isinstance(info, RunGroup):
            return False  # vyšetření se jmenuje podle pacienta
        if label is None:
            text, ok = QInputDialog.getText(
                self,
                tr("Přejmenovat běh"),
                tr("Název běhu (prázdný = podle protokolu):"),
                text=info.label,
            )
            if not ok:
                return False
            label = text
        old = info.dir
        try:
            rename_run(old, label)
        except OSError as exc:
            self.statusBar().showMessage(
                tr("Běh se nepodařilo přejmenovat: {error}").format(error=exc), 8000
            )
            return False
        running = self.run_page.runner.running and getattr(self, "_running_dir", None) == old
        new = old
        if running:
            self._running_label = label.strip()  # složku nelze: knihovna do ní právě píše
        else:
            try:
                new = rename_run_dir(old, label)
            except OSError as exc:
                # Typicky features.csv otevřené v Excelu: název zůstane aspoň v run.json.
                self.statusBar().showMessage(
                    tr("Název je uložený, složku ale nejde přejmenovat: {error}").format(error=exc),
                    8000,
                )
        if new != old:
            self._run_moved(old, new)
        self.results_page.refresh()
        self.run_page.refresh_history(select=new if self.run_page.viewing_dir() == new else None)
        if self.results_page.current_dir() == new:
            self.results_page.title_label.setText(label.strip() or info.protocol_name)
        if self.run_page.viewing_dir() == new:
            self.run_page.headline.setText(label.strip() or info.protocol_name)
        return True

    def _run_moved(self, old: Path, new: Path) -> None:
        """Po přejmenování složky běhu: všechny cesty, které na ni ukazovaly, na novou."""
        if getattr(self, "_running_dir", None) == old:
            self._running_dir = new
        out = getattr(self, "_running_out", None)
        if out is not None and out.parent == old:
            self._running_out = new / out.name
        for job in self._queue:
            if job.merge_into is not None and job.merge_into.parent == old:
                job.merge_into = new / job.merge_into.name
        self.results_page.relocate(old, new)
        self.run_page.relocate(old, new)
        self.runs_page.relocate(old, new)
        self.assessment_page.relocate(old, new)

    def delete_run(self, info: RunInfo | RunGroup, *, confirm: bool = True) -> bool:
        """Složka běhu do Koše po potvrzení; běžící běh smazat nejde."""
        if isinstance(info, RunGroup):
            return self._delete_group(info, confirm=confirm)
        running_dir = getattr(self, "_running_dir", None)
        if self.run_page.runner.running and running_dir == info.dir:
            self.statusBar().showMessage(tr("Běžící výpočet smazat nejde."), 6000)
            return False
        if confirm:
            when = info.started.strftime("%d.%m. %H:%M") if info.started else info.dir.name
            answer = QMessageBox.question(
                self,
                tr("Smazat běh"),
                tr(
                    "Smazat běh {name} z {when}?\n"
                    "Celá složka s tabulkou výsledků, protokolem a logem půjde do Koše. "
                    "Nahrávek se to netýká."
                ).format(name=info.protocol_name, when=when),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        try:
            trash_run(info.dir)
        except OSError as exc:
            self.statusBar().showMessage(
                tr("Běh se nepodařilo smazat (otevřený soubor?): {error}").format(error=exc),
                8000,
            )
            return False
        self._after_runs_deleted({info.dir})
        self.statusBar().showMessage(
            tr("Běh přesunut do Koše: {name}").format(name=info.dir.name), 6000
        )
        return True

    def _delete_group(self, group: RunGroup, *, confirm: bool = True) -> bool:
        """Všechny běhy vyšetření (nebo jeho složku) do Koše; hodnocení samo zůstává."""
        if group.status == "running":
            self.statusBar().showMessage(tr("Běžící výpočet smazat nejde."), 6000)
            return False
        if confirm:
            when = group.started.strftime("%d.%m. %H:%M") if group.started else ""
            answer = QMessageBox.question(
                self,
                tr("Smazat vyšetření"),
                tr(
                    "Smazat běhy vyšetření {name} z {when}?\n"
                    "Složky {n} běhů s tabulkami, protokoly a logy půjdou do Koše. "
                    "Uložené hodnocení na stránce Hodnocení zůstane, ale bez nahrávek. "
                    "Nahrávek na disku se to netýká."
                ).format(name=group.display_name, when=when, n=len(group.runs)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        targets = [group.dir] if group.dir is not None else [r.dir for r in group.runs]
        failed: list[str] = []
        for target in targets:
            try:
                trash_run(target)
            except OSError as exc:
                failed.append(str(exc))
        self._after_runs_deleted({r.dir for r in group.runs} | set(targets))
        if failed:
            self.statusBar().showMessage(
                tr("Běh se nepodařilo smazat (otevřený soubor?): {error}").format(error=failed[0]),
                8000,
            )
            return False
        self.statusBar().showMessage(
            tr("Vyšetření {name} přesunuto do Koše.").format(name=group.display_name), 6000
        )
        return True

    def delete_all_runs(self, *, confirm: bool = True) -> int:
        """Všechny složky běhů do Koše; běžící zůstane, mezivýsledky ve work také."""
        runs = self.results_page.history.all_runs()
        running_dir = getattr(self, "_running_dir", None) if self.run_page.runner.running else None
        candidates = [r for r in runs if r.dir != running_dir and r.status != "running"]
        if not candidates:
            self.statusBar().showMessage(tr("Žádné běhy ke smazání."), 6000)
            return 0
        if confirm:
            answer = QMessageBox.question(
                self,
                tr("Smazat všechny běhy"),
                tr(
                    "Smazat všech {n} běhů ze složky {path}?\n"
                    "Složky půjdou do Koše. Mezivýsledky ve složce work zůstanou, "
                    "ty se uklízejí v Prostředí."
                ).format(n=len(candidates), path=self.settings.work_root),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return 0
        done, failed = trash_all(
            self.settings.work_root, keep={running_dir} if running_dir else None
        )
        self._after_runs_deleted({r.dir for r in candidates if r.dir not in failed})
        if failed:
            self.statusBar().showMessage(
                tr("Smazáno {n} běhů, {k} se nepodařilo (otevřený soubor?).").format(
                    n=done, k=len(failed)
                ),
                8000,
            )
        else:
            self.statusBar().showMessage(tr("Do Koše přesunuto {n} běhů.").format(n=done), 6000)
        return done

    def _after_runs_deleted(self, dirs: set[Path]) -> None:
        """Historie obou stránek znovu; smazaný běh nesmí zůstat otevřený."""
        if self.results_page.current_dir() in dirs:
            self.results_page.clear()
        else:
            self.results_page.refresh()
        if self.run_page.viewing_dir() in dirs:
            self.run_page.clear_view()
        self.run_page.refresh_history()

    def _submit(self, job: Job, *, home_when_queued: bool = False) -> None:
        """Spustí hned, nebo se zeptá a zařadí za běžící dávku (z Analýzy pak Domů)."""
        if self.run_page.runner.running:
            answer = QMessageBox.question(
                self,
                tr("Zařadit do fronty"),
                tr(
                    "Právě běží: {running}.\n"
                    "Zařadit {name} do fronty? Spustí se sama, až běžící dávka skončí "
                    "(bude {n}. v pořadí)."
                ).format(running=self._running_name, name=job.title(), n=len(self._queue) + 1),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self._queue.append(job)
            self.batch_page.clear_run_label()
            self._show_queue()
            self.statusBar().showMessage(
                tr("Zařazeno do fronty jako {n}.: {name}").format(
                    n=len(self._queue), name=job.title()
                ),
                8000,
            )
            if home_when_queued:
                self.nav.setCurrentRow(PAGE_HOME)
            return
        self._launch(job)
        self.batch_page.clear_run_label()

    def queued_jobs(self) -> list[Job]:
        return list(self._queue)

    def remove_queued(self, index: int) -> None:
        if 0 <= index < len(self._queue):
            del self._queue[index]
            self._show_queue()

    def clear_queue(self) -> None:
        self._queue.clear()
        self._show_queue()

    def remove_queue_entry(self, indices: tuple[int, ...]) -> None:
        """✕ u řádku fronty na Domů: dávka, nebo všechny dávky hodnocení či normy.

        Víc dávek najednou se potvrzuje; plán zůstane rozpracovaný a jde dopočítat."""
        valid = sorted({i for i in indices if 0 <= i < len(self._queue)}, reverse=True)
        if not valid:
            return
        if len(valid) > 1:
            answer = QMessageBox.question(
                self,
                tr("Vyndat z fronty"),
                tr(
                    "Vyndat z fronty {name} (úloh: {n})? Rozpracované hodnocení nebo normu "
                    "půjde později dopočítat."
                ).format(name=self._queue_title(self._queue[valid[-1]]), n=len(valid)),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        for i in valid:
            del self._queue[i]
        self._show_queue()

    def _queue_entries(self) -> list[QueueEntry]:
        """Fronta po řádcích Domů: po sobě jdoucí dávky jednoho plánu = jeden řádek."""
        entries: list[QueueEntry] = []
        groups: list[list[int]] = []
        mates = {id(job) for job in self._plan_mates()}
        for i, job in enumerate(self._queue):
            if id(job) in mates:
                continue  # zbylé úlohy běžícího hodnocení či normy ukazuje pruh „právě běží“
            prev = self._queue[groups[-1][0]] if groups else None
            same_plan = (
                prev is not None
                and job.plan is not None
                and (prev.plan_kind, prev.plan) == (job.plan_kind, job.plan)
            )
            if same_plan:
                groups[-1].append(i)
            else:
                groups.append([i])
        for group in groups:
            jobs = [self._queue[i] for i in group]
            first = jobs[0]
            seconds: float | None = 0.0
            for job in jobs:
                estimate = self._job_seconds(job)
                seconds = None if estimate is None or seconds is None else seconds + estimate
            chips: list[str] = []
            if first.plan_kind:
                for job in jobs:
                    label = tasks.label(task_of_key(job.plan_task) or job.proto.task)
                    if label not in chips:
                        chips.append(label)
            else:
                chips.append(
                    tr("analýza · {task}").format(task=tasks.label(first.proto.task))
                    if first.kind == "extract"
                    else first.title()
                )
            entries.append(
                QueueEntry(
                    title=self._queue_title(first),
                    chips=tuple(chips),
                    seconds=seconds,
                    indices=tuple(group),
                    warn=first.plan_kind == "norm",
                )
            )
        return entries

    def _queue_title(self, job: Job) -> str:
        if job.plan_kind == "assessment":
            if job.plan_type == "multi" or (not job.subject and job.plan_patients):
                return tr("Hodnocení · {n} pacientů").format(n=job.plan_patients)
            return tr("Hodnocení {subject}").format(subject=job.subject or "?")
        if job.plan_kind == "norm" and job.plan is not None:
            plan = load_plan(job.plan)
            name = plan.info.name if plan is not None else job.plan.name
            return tr("Norma {name}").format(name=name)
        if job.merge_into is not None:
            return tr("Znovu chybné · {name}").format(name=job.label or job.proto.display_name)
        return job.label.strip() or job.proto.display_name

    def _job_seconds(self, job: Job) -> float | None:
        """Odhad dávky ve frontě jako při spuštění; None bez statistiky protokolu."""
        if job.kind != "extract":
            return None
        slug = job.proto.slug()
        durations = job.durations or [None] * len(job.inputs)
        return self._expected_total(slug, durations, self.settings.seconds_per_file(slug))

    def _queue_finish(self, entries: list[QueueEntry]) -> str:
        """HH:MM, kdy bude hotová běžící dávka i celá fronta; prázdné, když něco neznáme."""
        if not entries or any(e.seconds is None for e in entries):
            return ""
        running = self.run_page.remaining_seconds() if self.run_page.runner.running else 0.0
        if running is None:
            return ""
        for job in self._plan_mates():  # zbylé úlohy běžícího hodnocení ve frontě vidět nejsou
            estimate = self._job_seconds(job)
            if estimate is None:
                return ""
            running += estimate
        total = running + sum(e.seconds or 0.0 for e in entries)
        return (dt.datetime.now() + dt.timedelta(seconds=total)).strftime("%H:%M")

    # --- běžící hodnocení nebo norma jako jedna věc -----------------------------------

    def _plan_mates(self) -> list[Job]:
        """Čekající dávky téhož hodnocení či normy, jako je ta, která právě běží."""
        job = getattr(self, "_running_job", None)
        if job is None or job.plan is None:
            return []
        key = (job.plan_kind, job.plan)
        return [j for j in self._queue if (j.plan_kind, j.plan) == key]

    def _plan_parts(self) -> tuple[list[tuple[str, int, str]], Job, list[Job]] | None:
        """Hotové úlohy (název, nahrávek, stav), běžící dávka a čekající úlohy plánu;
        None u běžného běhu a u plánu s jedinou úlohou."""
        job = getattr(self, "_running_job", None)
        if job is None or job.plan is None:
            return None
        done = getattr(self, "_plan_done", {}).get((job.plan_kind, job.plan), [])
        mates = self._plan_mates()
        if not done and not mates:
            return None
        return done, job, mates

    @staticmethod
    def _job_task_label(job: Job) -> str:
        return tasks.label(task_of_key(job.plan_task) or job.proto.task)

    def _plan_overall(self, processed: int, total: int) -> tuple[int, int] | None:
        """Nahrávky celého běžícího hodnocení či normy (hotovo, celkem)."""
        parts = self._plan_parts()
        if parts is None:
            return None
        done, _job, mates = parts
        finished = sum(n for _label, n, _state in done)
        return finished + processed, finished + total + sum(len(j.inputs) for j in mates)

    def _plan_view(
        self, text: str
    ) -> tuple[str, str, tuple[tuple[str, str], ...], str, str] | None:
        """Pruh „právě běží“ pro hodnocení či normu s víc úlohami: název, „úloha 2 ze 4 ·
        DDK · 1/2 nahrávek“, úlohy se stavem, souhrn celku a postup celku pro lištu."""
        parts = self._plan_parts()
        if parts is None:
            return None
        done, job, mates = parts
        chips = tuple(
            [(label, state) for label, _n, state in done]
            + [(self._job_task_label(job), "run")]
            + [(self._job_task_label(j), "wait") for j in mates]
        )
        detail = tr("úloha {i} ze {n} · {task}").format(
            i=len(done) + 1, n=len(chips), task=self._job_task_label(job)
        )
        if "/" in text:
            detail += " · " + tr("{progress} nahrávek").format(progress=text)
        elif text:
            detail += " · " + text
        processed, total = 0, len(job.inputs)
        head = text.split()[0] if text.split() else ""
        if parse_progress(text) is not None:  # „1/2“ = hotové a všechny nahrávky dávky
            processed, total = (int(float(part)) for part in head.split("/", 1))
        overall = self._plan_overall(processed, total) or (processed, total)
        summary = tr("{done} z {total} nahrávek").format(done=overall[0], total=overall[1])
        finish = self._plan_finish(mates)
        if finish:
            summary += " · " + tr("hotovo kolem <b>{time}</b>").format(time=finish)
        return self._queue_title(job), detail, chips, summary, f"{overall[0]}/{overall[1]}"

    def _plan_finish(self, mates: list[Job]) -> str:
        """HH:MM, kdy doběhne celé běžící hodnocení či norma; prázdné, když něco neznáme."""
        if not self.run_page.runner.running:
            return ""
        seconds = self.run_page.remaining_seconds()
        for job in mates:
            estimate = self._job_seconds(job)
            if seconds is None or estimate is None:
                return ""
            seconds += estimate
        if seconds is None:
            return ""
        return (dt.datetime.now() + dt.timedelta(seconds=seconds)).strftime("%H:%M")

    def _plan_closed(self, state: contract.BatchState, ok: bool, cancelled: bool) -> None:
        """Konec dávky hodnocení či normy: zapamatuje hotovou úlohu pro štítky, dokud
        čekají další; Zrušit… ruší celé hodnocení, zbylé úlohy z fronty vypadnou."""
        job = getattr(self, "_running_job", None)
        self._running_job = None
        if job is None or job.plan is None:
            return
        key = (job.plan_kind, job.plan)
        if cancelled:
            self._queue[:] = [j for j in self._queue if (j.plan_kind, j.plan) != key]
        if any((j.plan_kind, j.plan) == key for j in self._queue):
            self._plan_done.setdefault(key, []).append(
                (
                    self._job_task_label(job),
                    state.total or len(job.inputs),
                    "done" if ok else "error",
                )
            )
        else:
            self._plan_done.pop(key, None)
        self._show_queue()

    def _update_cancel_note(self) -> None:
        """Věta do potvrzení Zrušit…: u hodnocení či normy se ruší i čekající úlohy."""
        job = getattr(self, "_running_job", None)
        mates = self._plan_mates()
        self.run_page.cancel_note = (
            tr(
                "Zruší se celé: {name}. Zbývající úlohy ({n}) se nespustí, rozpracované "
                "půjde později dopočítat."
            ).format(name=self._queue_title(job), n=len(mates))
            if job is not None and mates
            else ""
        )

    def _show_queue(self) -> None:
        self._update_cancel_note()
        self.run_page.set_queue([job.title() for job in self._queue])
        self._queue_rows = self._queue_entries()
        self.runs_page.set_queue(self._queue_rows)  # stejné řádky jako na Domů
        self._show_progress(self._last_progress)

    def _launch_next(self) -> None:
        if self._queue and not self.run_page.runner.running:
            self._launch(self._queue.pop(0), show=False)  # sama z fronty: nikam nepřepínat
            self._show_queue()

    def _launch(self, job: Job, *, show: bool = True) -> None:
        """Spustí dávku. `show` = přepnout na Výsledky › Průběh (ruční Spustit); dávka
        z fronty (další úloha hodnocení, normy) stránku nemění, jen kdo se dívá na
        Průběh, uvidí novou dávku (2. 11. 2026: dřív skákala každá úloha na Výsledky)."""
        assert self.library is not None
        watching = (
            self.nav.currentRow() == PAGE_RESULTS
            and self.runs_page.in_detail()
            and self.runs_page.tab() == PROGRESS
        )
        self._hide_done_offer()
        # další úloha téhož hodnocení či normy: nic se nehlásí, pruh jen přejde dál
        continues = job.plan is not None and (job.plan_kind, job.plan) in self._plan_done
        self._running_job = job
        proto, inputs = job.proto, job.inputs
        stamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        slug = proto.slug()  # klíč statistik; složka se jmenuje podle názvu běhu, je-li
        label = contract.PROVIDER_SHORT.get(job.kind, job.kind)
        suffix = "" if job.kind == "extract" else f"-{slugify(label)}"
        if job.merge_into is not None:
            suffix = "-znovu"
        self._running_merge = job.merge_into
        self._running_plan = (
            (job.plan_kind, job.plan, job.plan_task or proto.task) if job.plan else None
        )
        self._running_group = job.plan_group
        self._running_plan_type = job.plan_type
        self._running_patients = job.plan_patients
        self._running_visits = job.plan_visits
        dir_slug = slugify(job.label) if job.label.strip() else slug
        run_dir = unique_run_dir(self.settings.work_root, f"{stamp}_{dir_slug}{suffix}")
        run_dir.mkdir(parents=True, exist_ok=True)
        work_dir = work_dir_for(self.settings.work_root, proto.task)
        config_path: Path | None = None
        if proto.config:
            config_path = run_dir / "config.yaml"
            config_path.write_text(proto.config_yaml(), encoding="utf-8")
        log_file = run_dir / "speechscope.log"

        # Nahrávky jdou knihovně vždy přes manifest ve složce běhu, ne na příkazové řádce:
        # Windows ji omezují na 32 767 znaků a dávka se stovkami nahrávek v hlubší složce
        # se pak vůbec nespustila (QProcess -1, 31. 10. 2026). Jako cesta jde jen složka
        # běhu (knihovna od ní počítá relativní cesty, v manifestu jsou absolutní).
        manifest_path = write_normalized(run_dir / "manifest.csv", inputs, proto.task, job.manifest)
        if job.kind == "extract":
            proto.save(run_dir / "protocol.yaml")  # co přesně se spustilo
            if edition.is_free():
                # Free: knihovně jmenovitě jen povolené feature úlohy; protokol s doménou
                # nebo bez výběru by jinak spočítal všechno, co knihovna umí
                base = tasks.base_task(proto.task)
                chosen = proto.select([f.name for f in self.library.features(base)])
                # prázdný výběr by knihovna četla jako „všechno“: pak jen kontrola kvality
                chosen = chosen or quality.quality_features(proto.task)
                proto = replace(proto, features=chosen, domain=None)
            req = proto.to_request(
                [run_dir],
                out=run_dir / "features.csv",
                work_dir=work_dir,
                config_path=config_path,
                log_file=log_file,
                manifest=manifest_path,
                extra_features=quality.quality_features(
                    proto.task, {f.name for f in self.library.features()}
                ),
            )
            argv = self.library.argv(extract_args(req, models_dir=self.settings.models_dir))
            self._running_slug = slug
            self._running_out = req.out
            self._running_versions = self._feature_versions(proto)
            title = proto.display_name
            expected = self.settings.seconds_per_file(slug)
            expected_total = self._expected_total(slug, job.durations, expected)
        else:
            preq = PrepareRequest(
                inputs=[run_dir],
                work_dir=work_dir,
                manifest=manifest_path,
                config=config_path,
                log_file=log_file,
            )
            if job.kind == "segments":
                args = segment_args(
                    preq,
                    model=str(job.options.get("model") or "conformer"),
                    cut_audio=bool(job.options.get("cut_audio")),
                    models_dir=self.settings.models_dir,
                )
            else:
                transcript = proto.config.get("transcript", {})
                args = transcribe_args(
                    preq,
                    language=str(job.options.get("language") or job.language or "cs"),
                    model=str(transcript.get("model", "large-v3")),
                    models_dir=self.settings.models_dir,
                )
            argv = self.library.argv(args)
            self._running_slug = None
            self._running_out = None
            self._running_versions = {}
            title = tr("Jen {what} · {name}").format(what=label, name=proto.display_name)
            expected = None
            expected_total = None

        self._running_dir = run_dir
        self._running_kind = "extract" if job.kind == "extract" else "prepare"
        self._running_prepare = "" if job.kind == "extract" else job.kind
        self._running_work_dir = work_dir
        self._running_inputs = list(inputs)
        self._running_name = proto.display_name
        self._running_label = job.label.strip()
        self._running_subject = job.subject
        # Stav „běží“ hned: tabulka roste průběžně a bez záznamu by běh vypadal hotový.
        write_run_file(
            run_dir,
            status="running",
            kind=self._running_kind,
            prepare=self._running_prepare,
            work_dir=str(work_dir),
            protocol=proto.display_name,
            label=self._running_label,
            **self._plan_run_fields(),
            total=len(inputs),
        )
        if self._running_plan is not None:
            self._plan_status(RUNNING, run_dir)
        # karta běhu hned, ať vyšetření neukazuje „hotovo“, dokud běží další úloha
        self.run_page.refresh_history(select=run_dir)
        self.results_page.refresh()
        self.runs_page.set_running(self._running_label or title, "", run_dir)
        if show:
            self.nav.setCurrentRow(PAGE_RESULTS)
            self.runs_page.show_running(run_dir)
        elif watching:
            self.runs_page.show_running(run_dir)
        elif not continues:
            self.statusBar().showMessage(
                tr("Začal další výpočet: {name}").format(
                    name=self._queue_title(job) if job.plan is not None else job.title()
                ),
                8000,
            )
        self.run_page.start(
            argv,
            title=self._running_label or title,
            protocol=title if self._running_label else "",
            log_file=log_file,
            inputs=inputs,
            expected_seconds=expected,
            audio_seconds=job.durations,
            expected_total=expected_total,
        )

    def _expected_total(
        self, slug: str, durations: list[float | None], per_file: float | None
    ) -> float | None:
        """Odhad dávky z minut zvuku (přesnější), doplněný dobou na nahrávku tam,
        kde délka není známá. None, když chybí statistika."""
        rate = self.settings.seconds_per_audio_minute(slug)
        known = [d for d in durations if d]
        if not rate or not known:
            return None
        total = rate / 60 * sum(known)
        unknown = len(durations) - len(known)
        if unknown:
            if per_file is None:
                return None
            total += per_file * unknown
        return total

    def _page_after_batch(self) -> int:
        """Kam po poslední dávce: Výsledky, po hotovém hodnocení z nahrávek Hodnocení."""
        page = getattr(self, "_after_batch_page", PAGE_RESULTS)
        self._after_batch_page = PAGE_RESULTS
        return page

    def _batch_finished(self, state: contract.BatchState, code: int, cancelled: bool) -> None:
        self._after_batch_page = PAGE_RESULTS
        self._plan_closed(state, code == 0 and not cancelled, cancelled)
        run_dir = getattr(self, "_running_dir", None)
        if run_dir is not None and run_dir.is_dir():
            if cancelled:
                status = "cancelled"
            elif code != 0:
                status = "error"
            elif self._running_kind == "prepare":
                status = "prepare"
            else:
                status = "ok"
            collected = None
            if self._running_kind == "prepare" and self._running_prepare:
                # Snímek přepisů/segmentace do složky běhu, vyříznutý zvuk tam přesunout.
                collected = collect_prepare_outputs(
                    self._running_work_dir, self._running_prepare, self._running_inputs, run_dir
                )
            write_run_file(
                run_dir,
                status=status,
                kind=self._running_kind,
                prepare=self._running_prepare,
                work_dir=str(self._running_work_dir),
                protocol=self._running_name,
                label=getattr(self, "_running_label", ""),
                **self._plan_run_fields(),
                processed=state.processed,
                total=state.total,
                seconds=self.run_page.elapsed_seconds(),
                out=state.out,
                copied=collected.copied if collected else None,
                moved_cut=collected.moved_cut if collected else None,
            )
        if getattr(self, "_running_plan", None) is not None:
            # stav dávky do plánu dřív, než se karta vyšetření překreslí
            self._plan_finished(
                OK if code == 0 and not cancelled else (CANCELLED if cancelled else ERROR), run_dir
            )
            run_dir = getattr(self, "_running_dir", run_dir)  # po sloučení do složky vyšetření
        self.run_page.refresh_history(select=run_dir)
        self.assessment_page.refresh()
        merged = self._merge_rerun(state)
        per_file = self.run_page.seconds_per_file()
        if per_file is not None and not cancelled and code == 0 and self._running_slug:
            self.settings.set_seconds_per_file(self._running_slug, per_file)
            per_minute = self.run_page.seconds_per_audio_minute()
            if per_minute is not None:
                self.settings.set_seconds_per_audio_minute(self._running_slug, per_minute)
            self.batch_page.refresh_summary()
        # další dávka z fronty; na Výsledky se skáče, jen když už nic nečeká
        more = bool(self._queue)
        if more:
            QTimer.singleShot(0, self._launch_next)
        if merged is not None:
            target, n = merged
            self.results_page.load(
                target,
                note=tr("Znovu spočítané chybné nahrávky: {n} řádků nahrazeno.").format(n=n),
            )
            if not more:
                self._go_after_batch()
            return
        if cancelled or code != 0:
            partial = self._running_out
            if partial is not None and partial.is_file() and state.processed:
                why = tr("zrušení") if cancelled else tr("chybě (kód {code})").format(code=code)
                self.results_page.load(
                    partial,
                    note=tr("Částečný výsledek po {why}: {n} z {total} nahrávek.").format(
                        why=why, n=state.processed, total=state.total
                    ),
                )
                if not more:
                    self._go_after_batch()
            return
        if not state.out:
            return
        # po sloučení vyšetření do jedné složky je tabulka jinde než hlásí knihovna
        out = self._running_out if self._running_out is not None else Path(state.out)
        if out.is_file():
            self.results_page.load(out)
            if not more:
                self._go_after_batch()
        elif out.is_dir():  # jen segmentace nebo přepis: kopie v běhu, živé ve work
            self.statusBar().showMessage(
                tr(
                    "Kopie mezivýsledků jsou ve složce běhu, výpočet feature je bere z {path}"
                ).format(path=out),
                10000,
            )

    def _merge_rerun(self, state: contract.BatchState) -> tuple[Path, int] | None:
        """Po běhu „znovu chybné“ vrátí řádky do původní tabulky; None jinak."""
        target = getattr(self, "_running_merge", None)
        self._running_merge = None
        if target is None or not target.is_file():
            return None
        source = Path(state.out) if state.out else self._running_out
        if source is None or not source.is_file():
            return None
        try:
            n = merge_results(target, source)
        except (OSError, ValueError, pd_errors.ParserError) as exc:
            QMessageBox.warning(
                self,
                tr("SpeechScope"),
                tr("Výsledky se nepodařilo vložit do původní tabulky: {error}").format(error=exc),
            )
            return None
        return target, n

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_F5:
            self.env_page.refresh()
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.env_page.cancel_check()
        super().closeEvent(event)
