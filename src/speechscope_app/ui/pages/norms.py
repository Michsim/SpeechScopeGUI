"""Stránka Normy: přehled norem zdravých kontrol, import, export a smazání.

Vlevo karty norem (vlastní, pak přibalené), vpravo detail vybrané: původ,
podmínky nahrávání, kontroly po úlohách (osoby, ženy a muži, věk, sloupce),
rozložení věku a varování z `norms.norm_problems`. Přibalené normy jsou
jen ke čtení. Export je jeden soubor (`.ssnorm`, zip s norm.yaml
a controls.csv), import ho uloží jako vlastní normu vedle, nikdy nepřepíše.
Normu ze složek s nahrávkami vyrobí průvodce Nová norma (`ui/new_norm_dialog.py`);
dokud se její dávky počítají, je v seznamu jako rozpracovaná (`NormPlan`) s akcemi
Sestavit z hotových, Dopočítat zbývající a Zahodit. Spouštění řeší hlavní okno.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from ... import contract
from ...backend import quality, tasks
from ...backend.library import Library, LibraryError
from ...backend.norm_build import (
    CANCELLED,
    ERROR,
    OK,
    PENDING,
    RUNNING,
    NormPlan,
    load_plan,
    pending_plans,
)
from ...backend.norms import (
    NORM_SUFFIX,
    Norm,
    TaskSummary,
    age_histogram,
    all_norms,
    export_norm,
    import_norm,
    norm_problems,
    norm_slug,
    outdated_features,
    quality_problems,
    task_summaries,
    trash_norm,
)
from ...i18n import N_, tr
from .. import theme
from ..norm_quality_dialog import NormQualityDialog
from ..widgets.clean_table import card as table_card_of
from ..widgets.clean_table import (
    fit_height,
    fit_widget_column,
    right_header,
    set_pill,
    set_text,
    style_table,
)
from ..widgets.elided_label import ElidedLabel
from ..widgets.menu import Menu
from ..widgets.page_head import page_title
from ..widgets.status_header import StatusHeader

NORM_FILTER = "Norma SpeechScope (*.ssnorm)"


# sloupce přehledu norem
(
    COL_NAME,
    COL_STATE,
    COL_PEOPLE,
    COL_SEX,
    COL_AGE,
    COL_TASKS,
    COL_LANGUAGE,
    COL_CREATED,
    COL_OPEN,
) = range(9)


def _language(code: str) -> str:
    return contract.language_label(code) if code else "–"


def _people_facts(norm: Norm) -> tuple[int, int, tuple[float, float] | None]:
    """Ženy, muži a rozpětí věku kontrol normy (každá osoba jednou)."""
    controls = norm.controls
    if "subject" not in controls:
        return 0, 0, None
    people = controls.drop_duplicates("subject")
    sex = people["sex"] if "sex" in people else None
    female = int((sex == "f").sum()) if sex is not None else 0
    male = int((sex == "m").sum()) if sex is not None else 0
    ages = people["age"].dropna() if "age" in people else None
    span = (float(ages.min()), float(ages.max())) if ages is not None and not ages.empty else None
    return female, male, span


def _scroll(widget: QWidget) -> QScrollArea:
    """Detail stránky v posuvné ploše bez rámečku, jen svisle."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setStyleSheet("QScrollArea { background: transparent; }")
    widget.setObjectName("norm_detail")
    widget.setStyleSheet("#norm_detail { background: transparent; }")
    area.setWidget(widget)
    # posouvá se jen svisle; užší než obsah být nesmí, jinak se ořežou tlačítka hlavičky
    area.setMinimumWidth(
        widget.minimumSizeHint().width() + area.verticalScrollBar().sizeHint().width()
    )
    return area


PLAN_STATUS = {
    PENDING: (N_("čeká"), "neutral"),
    RUNNING: (N_("počítá se"), "accent"),
    OK: (N_("hotovo"), "ok"),
    ERROR: (N_("chyba"), "missing"),
    CANCELLED: (N_("zrušeno"), "warn"),
}


def plan_status_text(status: str) -> str:
    return tr(PLAN_STATUS.get(status, (status, ""))[0])


def plan_pill(plan: NormPlan) -> tuple[str, str]:
    """Štítek rozpracované normy: počítá se, čeká na sestavení, nebo čeká."""
    n, k = len(plan.tasks), plan.done
    if plan.extending:  # počítají se jen přidané dávky
        added = [t for t in plan.tasks if t.added]
        n, k = len(added), sum(1 for t in added if t.finished)
        if any(t.status == RUNNING for t in added):
            return tr("přidávají se kontroly {k} z {n}").format(k=k, n=n), "accent"
        if all(t.finished for t in added):
            return tr("čeká na sestavení"), "warn"
        return tr("přidání kontrol {k} z {n}").format(k=k, n=n), "neutral"
    if any(t.status == RUNNING for t in plan.tasks):
        if plan.recomputing:
            return tr("přepočítává se {k} z {n}").format(k=k, n=n), "accent"
        return tr("počítá se {k} z {n}").format(k=k, n=n), "accent"
    if plan.all_finished:
        return tr("čeká na sestavení"), "warn"
    if plan.recomputing:
        return tr("přepočet {k} z {n}").format(k=k, n=n), "neutral"
    return tr("dávky {k} z {n}").format(k=k, n=n), "neutral"


def make_plan_table() -> QTableWidget:
    """Tabulka dávek rozpracované normy nebo hodnocení (úloha, nahrávek, protokol, stav)."""
    table = QTableWidget()
    style_table(table, [tr("úloha"), tr("nahrávek"), tr("protokol"), tr("stav")])
    right_header(table, 1)
    header = table.horizontalHeader()
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
    header.setStretchLastSection(False)
    return table


def fill_plan_table(table: QTableWidget, plan_tasks) -> None:  # noqa: ANN001
    """Řádek na dávku, stav štítkem jako v Průběhu; výška podle řádků."""
    table.setRowCount(len(plan_tasks))
    for row, task in enumerate(plan_tasks):
        set_text(table, row, 0, tasks.long_label(task.task), bold=True)
        set_text(table, row, 1, str(len(task.inputs)), right=True)
        set_text(table, row, 2, task.proto().display_name, muted=True)
        text, role = PLAN_STATUS.get(task.status, (task.status, "neutral"))
        set_pill(table, row, 3, tr(text), role)
    fit_widget_column(table, 3, extra=16)
    fit_height(table)


def format_age_range(age_range: tuple[float, float] | None) -> str:
    if age_range is None:
        return "–"
    lo, hi = age_range
    return tr("{lo} až {hi}").format(lo=f"{lo:.0f}", hi=f"{hi:.0f}")


def format_date(text: str) -> str:
    try:
        day = dt.date.fromisoformat(text)
    except ValueError:
        return text
    return f"{day.day}. {day.month}. {day.year}"


def outdated_text(norm: Norm, current: dict[str, str]) -> list[str]:
    """Varování, že se feature od spočítání normy v knihovně změnily (po feature, s úlohami)."""
    changed: dict[tuple[str, str, str], list[str]] = {}
    for task, feature, old, new in outdated_features(norm, current):
        changed.setdefault((feature, old, new), []).append(tasks.label(task))
    if not changed:
        return []
    items = ", ".join(
        f"{feature} {old} \u2192 {new} ({', '.join(labels)})"
        for (feature, old, new), labels in changed.items()
    )
    return [
        tr(
            "Od spočítání normy se v knihovně změnilo: {items}. Hodnoty kontrol "
            "už neodpovídají dnešnímu výpočtu, normu je třeba spočítat znovu."
        ).format(items=items)
    ]


def norm_overview(norm: Norm) -> str:
    """Jedna řádka na kartu: osoby, věk, počet úloh."""
    parts = [tr("{n} osob").format(n=norm.subjects)]
    people = norm.controls.drop_duplicates("subject") if "subject" in norm.controls else None
    if people is not None and "age" in people:
        ages = people["age"].dropna()
        if not ages.empty:
            parts.append(
                tr("{lo} až {hi} let").format(lo=f"{ages.min():.0f}", hi=f"{ages.max():.0f}")
            )
    parts.append(tr("úlohy: {n}").format(n=len(norm.tasks)))
    return " · ".join(parts)


class NormCard(QFrame):
    def __init__(self, norm: Norm, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.norm = norm
        self.setObjectName("row")  # řádek v jedné kartě seznamu; stav nese štítek
        problems = norm_problems(norm)
        self._role = ""
        theme.set_role(self, self._role)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = ElidedLabel(norm.info.display_name)
        self.title.setObjectName("card_title")
        head.addWidget(self.title, 1)
        if problems:
            text = tr("varování: {n}").format(n=len(problems))
            role = "warn"
        else:
            text = tr("přibalená") if norm.builtin else tr("připravená")
            role = "neutral" if norm.builtin else "ok"
        self.pill = QLabel(text)
        self.pill.setObjectName("pill")
        theme.set_role(self.pill, role)
        head.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignTop)
        # kontrola kvality kontrol: kolik nahrávek neprošlo a není vyřazených
        open_problems = [c for c in quality_problems(norm) if not c.excluded]
        self.quality_pill = QLabel(tr("kvalita: {n}").format(n=len(open_problems)))
        self.quality_pill.setObjectName("pill")
        theme.set_role(self.quality_pill, "warn")
        self.quality_pill.setToolTip(
            tr("Nahrávky kontrol, které neprošly kontrolou kvality a nejsou vyřazené.")
        )
        if not open_problems:
            self.quality_pill.hide()  # ne setVisible(True): bez rodiče by problikl jako okno
        head.addWidget(self.quality_pill, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        lines = [norm_overview(norm)]
        if norm.info.created:
            lines.append(tr("vznikla {date}").format(date=format_date(norm.info.created)))
        self.detail = QLabel("\n".join(lines))
        self.detail.setObjectName("muted")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)

    def set_current(self, current: bool) -> None:
        theme.set_role(self, "selected" if current else self._role)


class PlanCard(QFrame):
    """Karta rozpracované normy (dávky se počítají nebo čekají)."""

    def __init__(self, plan: NormPlan, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.plan = plan
        self.setObjectName("row")
        text, self._pill_role = plan_pill(plan)
        self._role = ""
        theme.set_role(self, self._role)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = ElidedLabel(plan.info.display_name)
        self.title.setObjectName("card_title")
        head.addWidget(self.title, 1)
        self.pill = QLabel(text)
        self.pill.setObjectName("pill")
        theme.set_role(self.pill, self._pill_role)
        head.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        task_names = ", ".join(tasks.label(t.task) for t in plan.tasks)
        self.detail = QLabel(
            tr("rozpracovaná · {n} kontrol · {tasks}").format(
                n=len(plan.controls), tasks=task_names
            )
        )
        self.detail.setObjectName("muted")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)

    def set_current(self, current: bool) -> None:
        theme.set_role(self, "selected" if current else self._role)


class AgeHistogram(QWidget):
    """Sloupce osob po desetiletích věku; kreslí se přes QPainter."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bins: list[tuple[int, int]] = []
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_bins(self, bins: list[tuple[int, int]]) -> None:
        self._bins = list(bins)
        self.update()

    def bins(self) -> list[tuple[int, int]]:
        return list(self._bins)

    def paintEvent(self, event) -> None:  # noqa: ANN001, N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.CARD))
        if not self._bins:
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr("kontroly nemají věk"))
            painter.end()
            return
        metrics_h = painter.fontMetrics().height()
        top, bottom = metrics_h + 4, self.height() - metrics_h - 6
        width = self.width() / len(self._bins)
        peak = max(count for _start, count in self._bins) or 1
        for i, (start, count) in enumerate(self._bins):
            h = (bottom - top) * count / peak
            bar = QRectF(i * width + 4, bottom - h, width - 8, h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.ACCENT))
            painter.drawRoundedRect(bar, 3, 3)
            painter.setPen(QColor(theme.TEXT))
            painter.drawText(
                QRectF(i * width, bar.top() - metrics_h - 2, width, metrics_h),
                int(Qt.AlignmentFlag.AlignCenter),
                str(count) if count else "",
            )
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(
                QRectF(i * width, bottom + 4, width, metrics_h),
                int(Qt.AlignmentFlag.AlignCenter),
                f"{start}–{start + 9}",
            )
        painter.end()


class NormsPage(QWidget):
    norms_changed = Signal()  # import, smazání, vyřazení: Hodnocení si normy načte znovu
    thresholds_requested = Signal()  # Prahy kvality… z dialogu Kontroly a kvalita
    new_norm_requested = Signal()  # průvodce Nová norma (otevírá hlavní okno)
    build_requested = Signal(object)  # složka plánu: sestavit z hotových dávek
    resume_requested = Signal(object)  # složka plánu: dopočítat zbývající dávky
    discard_requested = Signal(object)  # složka plánu: zahodit rozpracovanou normu
    recompute_requested = Signal(object)  # složka normy: spočítat znovu současnou knihovnou
    add_controls_requested = Signal(object)  # složka normy: průvodce Přidat kontroly
    notice = Signal(str)  # krátká hláška do stavového řádku hlavního okna

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._folder: Path | None = None
        self._loaded = False  # seznam načtený aspoň jednou (`reload`); při startu líně
        self._norms: list[Norm] = []
        self._plans: list[NormPlan] = []
        self._library: Library | None = None
        self._versions: dict[str, str] | None = None  # feature -> verze z katalogu knihovny
        self._cards: list[NormCard | PlanCard] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(10)
        # Přehled řádků a detail přes celou šířku jako Výsledky a Pacienti (21. 12. 2026,
        # mockup jednotny-vzhled, artboardy 5 a 6); dřív seznam vlevo a detail vedle něj.
        self.page_stack = QStackedWidget()
        layout.addWidget(self.page_stack, 1)
        overview = QWidget()
        overview_layout = QVBoxLayout(overview)
        overview_layout.setContentsMargins(0, 0, 0, 0)
        overview_layout.setSpacing(10)
        head = QHBoxLayout()
        title = page_title(
            tr("Normy"),
            tr(
                "Norma je tabulka zdravých kontrol, se kterou Hodnocení srovnává pacienta. "
                "Pacienta počítejte stejnými protokoly a stejnou verzí knihovny jako kontroly."
            ),
        )
        head.addWidget(title, 1)
        self.new_btn = QPushButton(tr("Nová norma…"))
        self.new_btn.setToolTip(tr("Norma ze složek s nahrávkami zdravých kontrol"))
        theme.set_role(self.new_btn, "primary")
        self.new_btn.clicked.connect(self.new_norm_requested.emit)
        head.addWidget(self.new_btn)
        self.import_btn = QPushButton(tr("Import…"))
        self.import_btn.setToolTip(
            tr("Přidat normu ze souboru .ssnorm, třeba od jiného pracoviště")
        )
        self.import_btn.clicked.connect(self.import_file)
        self.folder_btn = QPushButton(tr("Otevřít složku"))
        self.folder_btn.setToolTip(tr("Složka s vlastními normami v Průzkumníku"))
        self.folder_btn.clicked.connect(self.open_folder)
        head.addWidget(self.import_btn)
        head.addWidget(self.folder_btn)
        overview_layout.addLayout(head)

        # přehled: rozpracované nahoře, pak vlastní a přibalené; řádek = řádek seznamu
        self.norm_table = QTableWidget()
        style_table(
            self.norm_table,
            [
                tr("norma"),
                tr("stav"),
                tr("osob"),
                tr("ženy / muži"),
                tr("věk"),
                tr("úlohy"),
                tr("jazyk"),
                tr("vznikla"),
                "",
            ],
            selectable=True,
        )
        right_header(self.norm_table, COL_PEOPLE, COL_SEX)
        norm_header = self.norm_table.horizontalHeader()
        norm_header.setStretchLastSection(False)
        norm_header.setSectionResizeMode(COL_TASKS, QHeaderView.ResizeMode.Stretch)
        norm_header.setSectionResizeMode(COL_OPEN, QHeaderView.ResizeMode.Fixed)
        norm_header.resizeSection(COL_OPEN, 36)
        self.norm_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.norm_table.setToolTip(tr("Dvojklik nebo Enter otevře normu."))
        self.norm_table.currentCellChanged.connect(lambda row, *_a: self._table_row_changed(row))
        self.norm_table.cellDoubleClicked.connect(lambda row, _col: self.open_row(row))
        self.norm_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.norm_table.customContextMenuRequested.connect(self._table_menu)
        self.norm_table.installEventFilter(self)
        self.table_card = table_card_of(self.norm_table)
        self.norm_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        overview_layout.addWidget(self.table_card)
        self._syncing = False

        # skrytý seznam karet zůstává zdrojem výběru (jako na Pacientech), přehled ho opisuje
        left = QWidget(self)
        left.hide()
        left_layout = QVBoxLayout(left)
        self.list = QListWidget()
        self.list.setObjectName("rows")
        self.list.setSpacing(0)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self._row_changed)
        self.list.viewport().installEventFilter(self)
        left_layout.addWidget(self.list, 1)
        self.empty = QLabel(
            tr(
                "Zatím žádná norma. Vyrobte ji z nahrávek zdravých kontrol (Nová norma…), "
                "nebo ji dodá pracoviště jako soubor (Import…)."
            )
        )
        self.empty.setObjectName("muted")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        overview_layout.addWidget(self.empty)
        overview_layout.addStretch(1)  # tabulka je vysoká podle řádků, roluje stránka
        self.page_stack.addWidget(overview)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)
        self.header = StatusHeader(flat=True)
        self._nav: list[tuple[QLabel, QPushButton, QPushButton]] = []
        self.export_btn = QPushButton(tr("Export…"))
        self.export_btn.setToolTip(tr("Norma jako jeden soubor pro kolegu nebo jiné pracoviště"))
        self.export_btn.clicked.connect(self.export_current)
        self.add_btn = QPushButton(tr("Přidat kontroly…"))
        self.add_btn.clicked.connect(lambda: self._add_current())
        self.recompute_btn = QPushButton(tr("Přepočítat…"))
        self.recompute_btn.clicked.connect(lambda: self._recompute_current())
        self.delete_btn = QPushButton(tr("Smazat…"))
        theme.set_role(self.delete_btn, "danger")
        self.delete_btn.clicked.connect(self.delete_current)
        theme.set_role(self.add_btn, "primary")
        # Přepočítat… a Smazat… jsou v nabídce ⋯; tlačítka zůstávají skrytá a nesou stav
        # a důvod nedostupnosti, nabídka je opisuje při otevření (jako u pacienta)
        self.more_btn = QPushButton("⋯")
        self.more_btn.setStyleSheet("QPushButton::menu-indicator { image: none; width: 0px; }")
        self.more_btn.setToolTip(tr("Další akce"))
        self.more_menu = Menu(self.more_btn)
        self._more_actions = [
            (
                self.more_menu.add(tr("Přepočítat…"), self.recompute_btn.click, icon="undo"),
                self.recompute_btn,
            ),
            (
                self.more_menu.add(
                    tr("Smazat…"), self.delete_btn.click, icon="delete", danger=True
                ),
                self.delete_btn,
            ),
        ]
        self.more_menu.aboutToShow.connect(self._sync_more_menu)
        self.more_btn.setMenu(self.more_menu)
        for btn in (self.add_btn, self.export_btn, self.more_btn):
            btn.setMinimumWidth(btn.sizeHint().width())  # v úzkém okně se neořízne text
            self.header.add_button(btn)
        for hidden in (self.recompute_btn, self.delete_btn):
            hidden.setParent(self)
            hidden.hide()
        self._add_nav(self.header)
        right_layout.addWidget(self.header)

        self.problems = QLabel("")
        self.problems.setObjectName("card")
        theme.set_role(self.problems, "warn")
        self.problems.setWordWrap(True)
        self.problems.setContentsMargins(12, 8, 12, 8)
        right_layout.addWidget(self.problems)

        # kontrola kvality nahrávek kontrol (mockup https://claude.ai/artifact/ALTCFxkegtMF7zTpGrxb15)
        self.quality_box = QFrame()
        self.quality_box.setObjectName("card")
        theme.set_role(self.quality_box, "warn")
        quality_layout = QHBoxLayout(self.quality_box)
        quality_layout.setContentsMargins(12, 8, 12, 8)
        quality_layout.setSpacing(10)
        self.quality_text = QLabel("")
        self.quality_text.setWordWrap(True)
        quality_layout.addWidget(self.quality_text, 1)
        self.quality_btn = QPushButton(tr("Kontroly a kvalita…"))
        self.quality_btn.clicked.connect(lambda: self.edit_quality())
        quality_layout.addWidget(self.quality_btn, 0, Qt.AlignmentFlag.AlignTop)
        right_layout.addWidget(self.quality_box)

        table_card = QFrame()
        table_card.setObjectName("card")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(12, 10, 12, 10)
        table_layout.setSpacing(6)
        table_title = QLabel(tr("Kontroly po úlohách"))
        table_title.setObjectName("card_title")
        table_layout.addWidget(table_title)
        self.table = QTableWidget()
        style_table(
            self.table,
            [
                tr("úloha"),
                tr("kontrol"),
                tr("ženy / muži"),
                tr("věk"),
                tr("sloupců"),
                tr("vyřazeno"),
            ],
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(False)
        right_header(self.table, 1, 2, 4, 5)
        table_layout.addWidget(self.table)
        right_layout.addWidget(table_card)

        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        age_card = QFrame()
        age_card.setObjectName("card")
        age_layout = QVBoxLayout(age_card)
        age_layout.setContentsMargins(12, 10, 12, 10)
        age_title = QLabel(tr("Věk kontrol"))
        age_title.setObjectName("card_title")
        age_layout.addWidget(age_title)
        self.histogram = AgeHistogram()
        age_layout.addWidget(self.histogram)
        bottom.addWidget(age_card, 1)
        about_card = QFrame()
        about_card.setObjectName("card")
        about_layout = QVBoxLayout(about_card)
        about_layout.setContentsMargins(12, 10, 12, 10)
        about_title = QLabel(tr("O normě"))
        about_title.setObjectName("card_title")
        about_layout.addWidget(about_title)
        self.about = QLabel("")
        self.about.setObjectName("muted")
        self.about.setWordWrap(True)
        self.about.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.about.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        about_layout.addWidget(self.about, 1)
        bottom.addWidget(about_card, 1)
        right_layout.addLayout(bottom)
        right_layout.addStretch(1)
        # detail v posuvné ploše: v menším okně by tabulka kontrol a histogram byly
        # useknuté bez možnosti posunu
        self.detail = _scroll(right)
        self.plan_detail = _scroll(self._build_plan_detail())
        detail_page = QWidget()
        detail_layout = QVBoxLayout(detail_page)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addWidget(self.detail)
        detail_layout.addWidget(self.plan_detail)
        self.page_stack.addWidget(detail_page)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), detail_page, lambda: self.show_overview())
        QShortcut(QKeySequence("Alt+Left"), detail_page, lambda: self.step(-1))
        QShortcut(QKeySequence("Alt+Right"), detail_page, lambda: self.step(1))
        self._show(None)

    # --- přehled a detail -------------------------------------------------------

    def _add_nav(self, header: StatusHeader) -> None:
        """Návrat před název a „i z n“ se šipkami za tlačítka hlavičky."""
        back = QPushButton(tr("‹ Normy"))
        back.setFlat(True)
        back.setToolTip(tr("Zpět na přehled norem (Esc)"))
        back.clicked.connect(lambda: self.show_overview())
        header.top.insertWidget(0, back)
        position = QLabel("")
        position.setObjectName("muted")
        prev_btn = QPushButton("‹")
        prev_btn.setToolTip(tr("Předchozí norma (Alt+←)"))
        prev_btn.clicked.connect(lambda: self.step(-1))
        next_btn = QPushButton("›")
        next_btn.setToolTip(tr("Další norma (Alt+→)"))
        next_btn.clicked.connect(lambda: self.step(1))
        for widget in (position, prev_btn, next_btn):
            header.nav.addWidget(widget)
        self._nav.append((position, prev_btn, next_btn))

    def _sync_more_menu(self) -> None:
        """Položky ⋯ opíšou dostupnost a důvod ze skrytých tlačítek."""
        for action, button in self._more_actions:
            action.setEnabled(button.isEnabled())
            tip = button.toolTip()
            if not button.isEnabled() and tip:
                self.more_menu.set_reason(action, tip)
            else:
                action.setToolTip(tip)

    def in_detail(self) -> bool:
        return self.page_stack.currentIndex() == 1

    def show_overview(self) -> None:
        self.page_stack.setCurrentIndex(0)
        self.norm_table.setFocus()

    def show_detail(self) -> None:
        """Detail vybrané normy přes celou šířku; bez norem zůstane přehled."""
        if self.list.currentRow() < 0:
            self.show_overview()
            return
        self.page_stack.setCurrentIndex(1)

    def open_row(self, row: int) -> None:
        """Dvojklik nebo Enter na řádek přehledu."""
        if 0 <= row < self.list.count():
            self.list.setCurrentRow(row)
            self.show_detail()

    def step(self, delta: int) -> None:
        row = self.list.currentRow() + delta
        if 0 <= row < self.list.count():
            self.list.setCurrentRow(row)

    def _update_position(self) -> None:
        row, count = self.list.currentRow(), self.list.count()
        for position, prev_btn, next_btn in self._nav:
            position.setText(tr("{i} z {n}").format(i=row + 1, n=count) if row >= 0 else "")
            prev_btn.setEnabled(row > 0)
            next_btn.setEnabled(0 <= row < count - 1)

    def _table_row_changed(self, row: int) -> None:
        if not self._syncing and 0 <= row < self.list.count():
            self.list.setCurrentRow(row)

    def _select_table_row(self) -> None:
        row = self.list.currentRow()
        self._syncing = True
        if 0 <= row < self.norm_table.rowCount():
            self.norm_table.setCurrentCell(row, 0)
        else:
            self.norm_table.clearSelection()
        self._syncing = False

    def _fill_overview(self) -> None:
        """Tabulka přehledu: rozpracované normy a pod nimi hotové, ve stejném pořadí jako seznam."""
        table = self.norm_table
        self._syncing = True
        table.setRowCount(len(self._plans) + len(self._norms))
        for row, plan in enumerate(self._plans):
            text, role = plan_pill(plan)
            set_text(table, row, COL_NAME, plan.info.display_name, bold=True)
            set_pill(table, row, COL_STATE, text, role)
            set_text(table, row, COL_PEOPLE, str(len(plan.controls)), right=True)
            set_text(table, row, COL_SEX, "–", right=True, muted=True)
            set_text(table, row, COL_AGE, "–", muted=True)
            names = ", ".join(dict.fromkeys(tasks.label(t.task) for t in plan.tasks))
            set_text(table, row, COL_TASKS, names, muted=True, tooltip=names)
            set_text(table, row, COL_LANGUAGE, _language(plan.info.language), muted=True)
            set_text(table, row, COL_CREATED, "–", muted=True)
            set_text(table, row, COL_OPEN, "›", muted=True)
        for row, norm in enumerate(self._norms, start=len(self._plans)):
            problems = norm_problems(norm)
            open_quality = [c for c in quality_problems(norm) if not c.excluded]
            if problems:
                text, role = tr("varování: {n}").format(n=len(problems)), "warn"
                tip = "\n".join(problems)
            elif open_quality:
                text, role = tr("kvalita: {n}").format(n=len(open_quality)), "warn"
                tip = tr("Nahrávky kontrol, které neprošly kontrolou kvality a nejsou vyřazené.")
            else:
                text = tr("přibalená") if norm.builtin else tr("připravená")
                role, tip = ("neutral" if norm.builtin else "ok"), ""
            female, male, ages = _people_facts(norm)
            set_text(
                table, row, COL_NAME, norm.info.display_name, bold=True,
                tooltip=norm.info.display_description,
            )  # fmt: skip
            set_pill(table, row, COL_STATE, text, role, tooltip=tip)
            set_text(table, row, COL_PEOPLE, str(norm.subjects), right=True)
            set_text(table, row, COL_SEX, f"{female} / {male}", right=True)
            set_text(table, row, COL_AGE, format_age_range(ages), muted=True)
            names = ", ".join(
                tasks.label(t) for t in sorted(norm.tasks, key=lambda t: (tasks.task_order(t), t))
            )
            set_text(table, row, COL_TASKS, names, muted=True, tooltip=names)
            set_text(table, row, COL_LANGUAGE, _language(norm.info.language), muted=True)
            created = format_date(norm.info.created) if norm.info.created else "–"
            set_text(table, row, COL_CREATED, created, muted=True)
            set_text(table, row, COL_OPEN, "›", muted=True)
        fit_height(table)
        self._syncing = False
        self.table_card.setVisible(table.rowCount() > 0)
        self._select_table_row()
        self._update_position()

    def _table_menu(self, pos) -> None:  # noqa: ANN001
        row = self.norm_table.rowAt(pos.y())
        if not 0 <= row < self.list.count():
            return
        self.list.setCurrentRow(row)
        menu = Menu(self)
        menu.add(tr("Otevřít"), lambda: self.show_detail(), key="Enter")
        norm = self.current()
        if norm is not None:
            menu.add(tr("Export…"), lambda: self.export_current())
            menu.addSeparator()
            delete = menu.add(
                tr("Smazat…"), lambda: self.delete_current(), icon="delete", danger=True
            )
            if not self.delete_btn.isEnabled():
                menu.set_reason(delete, tr("přibalená norma se nemaže"))
        menu.exec(self.norm_table.viewport().mapToGlobal(pos))

    def _build_plan_detail(self) -> QWidget:
        """Detail rozpracované normy: dávky po úlohách se stavem a akce."""
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.plan_header = StatusHeader(flat=True)
        self.build_btn = QPushButton(tr("Sestavit z hotových"))
        self.build_btn.setToolTip(tr("Norma jen z dávek, které doběhly"))
        self.build_btn.clicked.connect(lambda: self._plan_action(self.build_requested))
        self.resume_btn = QPushButton(tr("Dopočítat zbývající"))
        self.resume_btn.setToolTip(tr("Nespuštěné, spadlé a zrušené dávky znovu do fronty"))
        theme.set_role(self.resume_btn, "primary")
        self.resume_btn.clicked.connect(lambda: self._plan_action(self.resume_requested))
        self.discard_btn = QPushButton(tr("Zahodit…"))
        theme.set_role(self.discard_btn, "danger")
        self.discard_btn.clicked.connect(lambda: self._plan_action(self.discard_requested))
        # Zahodit… je v nabídce ⋯ (mazání není vidět rovnou, 21. 12. 2026); skryté tlačítko
        # dál nese text („Zrušit přepočet…“) a stav, nabídka ho opíše při otevření
        self.discard_btn.setParent(self)
        self.discard_btn.hide()
        self.plan_more_btn = QPushButton("⋯")
        self.plan_more_btn.setStyleSheet("QPushButton::menu-indicator { image: none; width: 0px; }")
        self.plan_more_btn.setToolTip(tr("Další akce"))
        self.plan_more_menu = Menu(self.plan_more_btn)
        self.plan_discard_action = self.plan_more_menu.add(
            tr("Zahodit…"), self.discard_btn.click, icon="delete", danger=True
        )
        self.plan_more_menu.aboutToShow.connect(self._sync_plan_menu)
        self.plan_more_btn.setMenu(self.plan_more_menu)
        for btn in (self.resume_btn, self.build_btn, self.plan_more_btn):
            self.plan_header.add_button(btn)
        self._add_nav(self.plan_header)
        layout.addWidget(self.plan_header)
        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 10, 12, 10)
        title = QLabel(tr("Dávky normy"))
        title.setObjectName("card_title")
        card_layout.addWidget(title)
        self.plan_table = make_plan_table()
        card_layout.addWidget(self.plan_table)
        layout.addWidget(card)
        self.plan_note = QLabel("")
        self.plan_note.setObjectName("muted")
        self.plan_note.setWordWrap(True)
        layout.addWidget(self.plan_note)
        layout.addStretch(1)
        return box

    def _sync_plan_menu(self) -> None:
        self.plan_discard_action.setText(self.discard_btn.text())
        self.plan_discard_action.setEnabled(self.discard_btn.isEnabled())

    def _update_recompute(self, norm: Norm | None) -> None:
        """Přepočítat… jen pro normu s uloženým plánem, jehož nahrávky ještě existují;
        Přidat kontroly… pro každou normu s plánem."""
        plan = load_plan(norm.path) if norm is not None and norm.path and not norm.builtin else None
        self.add_btn.setEnabled(plan is not None)
        self.add_btn.setToolTip(
            tr("Další kontroly z nahrávek nebo z hotových běhů; norma se sestaví znovu.")
            if plan is not None
            else tr("Importovanou nebo přibalenou normu doplnit nejde.")
        )
        if plan is None:
            self.recompute_btn.setEnabled(False)
            self.recompute_btn.setToolTip(
                tr(
                    "Norma nemá uložené zdroje (je importovaná, přibalená nebo ze starší "
                    "verze aplikace), přepočítat ji nejde."
                )
                if norm is not None
                else ""
            )
            return
        missing = plan.missing_inputs()
        if missing:
            self.recompute_btn.setEnabled(False)
            self.recompute_btn.setToolTip(
                tr("Chybí {n} nahrávek, přepočítat nejde: {first}").format(
                    n=len(missing), first=missing[0]
                )
            )
            return
        self.recompute_btn.setEnabled(True)
        self.recompute_btn.setToolTip(
            tr(
                "Všechny dávky normy znovu současnou knihovnou (po změně feature); "
                "norma se po skončení přepíše."
            )
        )

    def _add_current(self) -> None:
        norm = self.current()
        if norm is not None and norm.path is not None:
            self.add_controls_requested.emit(norm.path)

    def _recompute_current(self) -> None:
        norm = self.current()
        if norm is not None and norm.path is not None:
            self.recompute_requested.emit(norm.path)

    def _plan_action(self, signal) -> None:  # noqa: ANN001
        plan = self.current_plan()
        if plan is not None:
            signal.emit(plan.folder)

    def _show_plan(self, plan: NormPlan) -> None:
        self.plan_header.title.setText(plan.info.display_name)
        if plan.extending:
            subtitle = tr("Přidávají se kontroly · {n} kontrol")
        elif plan.recomputing:
            subtitle = tr("Přepočet normy · {n} kontrol")
        else:
            subtitle = tr("Rozpracovaná norma · {n} kontrol")
        self.plan_header.subtitle.setText(subtitle.format(n=len(plan.controls)))
        if plan.extending:
            discard = tr("Zrušit přidání…")
        else:
            discard = tr("Zrušit přepočet…") if plan.recomputing else tr("Zahodit…")
        self.discard_btn.setText(discard)
        self.plan_note.setText(
            tr(
                "Přidané kontroly se počítají na stránce Výpočet. Dosavadní norma zůstává "
                "použitelná; po poslední dávce se sestaví znovu i s nimi. Zrušit přidání "
                "ji nechá beze změny."
            )
            if plan.extending
            else tr(
                "Dávky se počítají na stránce Výpočet. Dosavadní norma zůstává použitelná, "
                "dokud přepočet neskončí; po poslední dávce se přepíše. Zrušit přepočet "
                "ji nechá beze změny."
            )
            if plan.recomputing
            else tr(
                "Dávky se počítají na stránce Výpočet. Po poslední se norma sestaví sama. "
                "Když některá spadla nebo se zrušila, dopočítejte ji, nebo normu sestavte "
                "z hotových."
            )
        )
        self.plan_header.subtitle.setToolTip(str(plan.folder))
        text, role = plan_pill(plan)
        self.plan_header.set_pills([(text, role, "", None)])
        self.plan_header.set_role(role)
        fill_plan_table(self.plan_table, plan.tasks)
        running = any(t.status == RUNNING for t in plan.tasks)
        self.build_btn.setEnabled(plan.buildable and not running)
        self.resume_btn.setEnabled(bool(plan.remaining()))
        self.discard_btn.setEnabled(not running)

    # --- napojení -------------------------------------------------------------

    def set_norms_dir(self, folder: Path, *, load: bool = True) -> None:
        """`load=False` seznam nenačte (start aplikace: stránka se naplní při zobrazení,
        `_ensure_loaded` u dotazů odjinud)."""
        self._folder = folder
        if load:
            self.reload()
        else:
            self._loaded = False

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self.reload()

    def set_library(self, library: Library | None) -> None:
        self._library = library
        self._versions = None

    def current_versions(self) -> dict[str, str]:
        """Verze feature v nainstalované knihovně (jednou z katalogu)."""
        if self._versions is None:
            versions: dict[str, str] = {}
            if self._library is not None:
                try:
                    versions = {f.name: f.version for f in self._library.features() if f.version}
                except LibraryError:
                    versions = {}
            self._versions = versions
        return self._versions

    def reload(self, select: Path | None = None) -> None:
        """Znovu načte normy; výběr zůstane na téže složce (nebo na `select`).

        Nahoře rozpracované (počítají se), pak vlastní, nakonec přibalené.
        """
        self._loaded = True
        keep = select or self._current_path()
        self._plans = pending_plans(self._folder) if self._folder is not None else []
        self._norms = all_norms(self._folder) if self._folder is not None else []
        # norma, která se počítá znovu, je v seznamu jen jako rozpracovaná karta
        recomputing = {plan.folder for plan in self._plans if plan.recomputing}
        self._norms = [n for n in self._norms if n.path not in recomputing]
        self._norms.sort(key=lambda n: (n.builtin, n.info.display_name.lower()))
        self.list.blockSignals(True)
        self.list.clear()
        self._cards = []
        row_to_select = 0
        entries: list[tuple[Path | None, NormCard | PlanCard]] = [
            (plan.folder, PlanCard(plan)) for plan in self._plans
        ] + [(norm.path, NormCard(norm)) for norm in self._norms]
        for row, (path, card) in enumerate(entries):
            item = QListWidgetItem()
            item.setSizeHint(card.sizeHint())
            self.list.addItem(item)
            self.list.setItemWidget(item, card)
            self._cards.append(card)
            if keep is not None and path == keep:
                row_to_select = row
        self._fit_cards()
        self.list.blockSignals(False)
        self.empty.setVisible(not entries)
        if entries:
            self.list.setCurrentRow(row_to_select)
            self._row_changed(row_to_select)
        else:
            self._show(None)
            self.show_overview()
        self._fill_overview()

    def _current_path(self) -> Path | None:
        plan = self.current_plan()
        if plan is not None:
            return plan.folder
        norm = self.current()
        return norm.path if norm is not None else None

    def count(self) -> int:
        self._ensure_loaded()
        return self.list.count()

    def card(self, row: int) -> NormCard | PlanCard | None:
        self._ensure_loaded()
        return self._cards[row] if 0 <= row < len(self._cards) else None

    def current_plan(self) -> NormPlan | None:
        self._ensure_loaded()
        row = self.list.currentRow()
        return self._plans[row] if 0 <= row < len(self._plans) else None

    def current(self) -> Norm | None:
        self._ensure_loaded()
        row = self.list.currentRow() - len(self._plans)
        return self._norms[row] if 0 <= row < len(self._norms) else None

    def select(self, path: Path) -> bool:
        self._ensure_loaded()
        paths = [p.folder for p in self._plans] + [n.path for n in self._norms]
        for row, candidate in enumerate(paths):
            if candidate == path:
                self.list.setCurrentRow(row)
                return True
        return False

    # --- seznam ---------------------------------------------------------------

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if (
            obj is getattr(self, "norm_table", None)
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        ):
            self.open_row(self.norm_table.currentRow())
            return True
        if (
            getattr(self, "list", None) is not None
            and obj is self.list.viewport()
            and event.type() == QEvent.Type.Resize
        ):
            self._fit_cards()
        return super().eventFilter(obj, event)

    def _fit_cards(self) -> None:
        width = self.list.viewport().width() - 2 * self.list.spacing() - 4
        if width <= 0:
            return
        for row in range(self.list.count()):
            item = self.list.item(row)
            card = self.list.itemWidget(item)
            if card is not None:
                card.setFixedWidth(width)
                item.setSizeHint(QSize(width, card.sizeHint().height()))

    def _row_changed(self, row: int) -> None:
        for i, card in enumerate(self._cards):
            card.set_current(i == row)
        self._select_table_row()
        self._update_position()
        plan = self.current_plan()
        if plan is not None:
            self.detail.setVisible(False)
            self.plan_detail.setVisible(True)
            self._show_plan(plan)
            return
        self._show(self.current())

    # --- detail ---------------------------------------------------------------

    def _show(self, norm: Norm | None) -> None:
        self.plan_detail.setVisible(False)
        self.detail.setVisible(norm is not None)
        self.export_btn.setEnabled(norm is not None)
        self.delete_btn.setEnabled(norm is not None and not norm.builtin)
        self._update_recompute(norm)
        if norm is None:
            return
        info = norm.info
        self.header.title.setText(info.display_name)
        sub = []
        if info.source:
            sub.append(tr("Zdroj: {text}").format(text=info.source))
        if info.conditions:
            sub.append(tr("Podmínky: {text}").format(text=info.conditions))
        if info.language:
            sub.append(tr("jazyk {lang}").format(lang=contract.language_label(info.language)))
        self.header.subtitle.setText(" · ".join(sub) or info.display_description)
        pills: list = [
            (
                tr("přibalená") if norm.builtin else tr("vlastní"),
                "neutral" if norm.builtin else "accent",
                "",
                None,
            )
        ]
        for summary in task_summaries(norm):
            pills.append((self._task_label(summary), "neutral", "", None))
        self.header.set_pills(pills)
        problems = norm_problems(norm) + outdated_text(norm, self.current_versions())
        self.problems.setVisible(bool(problems))
        self.problems.setText("\n".join(problems))
        self._show_quality(norm)
        self.header.set_role("warn" if problems or not self.quality_box.isHidden() else "neutral")
        self._fill_table(task_summaries(norm))
        self.histogram.set_bins(age_histogram(norm))
        self.about.setText(self._about_text(norm))

    def _show_quality(self, norm: Norm) -> None:
        """Varování o kvalitě nahrávek kontrol s tlačítkem Kontroly a kvalita…."""
        found = quality_problems(norm)
        excluded = len(norm.info.excluded)
        if not found and not excluded:
            self.quality_box.hide()
            return
        open_found = [c for c in found if not c.excluded]
        bad = sum(1 for c in open_found if c.level == quality.BAD)
        lines = []
        if open_found:
            lines.append(
                tr(
                    "{n} nahrávek kontrol neprošlo kontrolou kvality ({bad} nepoužitelných, "
                    "{warn} podezřelých) a v normě se počítají."
                ).format(n=len(open_found), bad=bad, warn=len(open_found) - bad)
            )
            details = [
                f"{tasks.label(c.task)}: {c.subject} {quality.summary(c.issues)}"
                for c in open_found[:4]
            ]
            if len(open_found) > 4:
                details.append("…")
            lines.append(" · ".join(details))
        if excluded:
            lines.append(tr("Vyřazeno z normy: {n} nahrávek.").format(n=excluded))
        self.quality_text.setText("\n".join(lines))
        theme.set_role(self.quality_box, "warn" if open_found else "neutral")
        self.quality_box.show()

    def make_quality_dialog(self, norm: Norm | None = None) -> NormQualityDialog | None:
        norm = norm or self.current()
        if norm is None:
            return None
        dialog = NormQualityDialog(norm, self)
        dialog.thresholds_requested.connect(self.thresholds_requested)
        return dialog

    def edit_quality(self) -> None:
        """Kontroly a kvalita…: vyřazení se uloží do norm.yaml, normy se načtou znovu."""
        dialog = self.make_quality_dialog()
        if dialog is None:
            return
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.editable:
            self.save_excluded(dialog.norm, dialog.excluded())

    def save_excluded(self, norm: Norm, excluded: list) -> None:  # noqa: ANN001
        if norm.path is None:
            return
        if {e.key for e in excluded} == {e.key for e in norm.info.excluded}:
            return
        norm.set_excluded(excluded)
        norm.save(norm.path)
        self.notice.emit(
            tr("Norma {name}: vyřazeno {n} nahrávek.").format(
                name=norm.info.display_name, n=len(excluded)
            )
        )
        self.reload(select=norm.path)
        self.norms_changed.emit()

    @staticmethod
    def _task_label(summary: TaskSummary) -> str:
        return tr("{task}: {n}").format(task=tasks.label(summary.task), n=summary.subjects)

    def _fill_table(self, summaries: list[TaskSummary]) -> None:
        self.table.setRowCount(len(summaries))
        for row, s in enumerate(summaries):
            set_text(self.table, row, 0, tasks.long_label(s.task), bold=True)
            set_text(self.table, row, 1, str(s.subjects), right=True)
            set_text(self.table, row, 2, f"{s.female} / {s.male}", right=True)
            set_text(self.table, row, 3, format_age_range(s.age_range), muted=True, right=True)
            set_text(self.table, row, 4, str(s.columns), right=True)
            set_text(
                self.table, row, 5, str(s.excluded) if s.excluded else "–",
                muted=not s.excluded, right=True,
            )  # fmt: skip
        fit_height(self.table)

    @staticmethod
    def _about_text(norm: Norm) -> str:
        info = norm.info
        lines = []
        if info.display_description:
            lines.append(info.display_description)
        if info.created:
            lines.append(tr("Vznikla {date}.").format(date=format_date(info.created)))
        if info.library_version:
            lines.append(tr("Knihovna {version}.").format(version=info.library_version))
        if info.controls_from == "name":
            lines.append(tr("Kontroly odhadnuté z názvů souborů (bez manifestu)."))
        elif info.controls_from == "manifest":
            lines.append(tr("Kontroly z manifestu."))
        elif info.controls_from == "manual":
            lines.append(tr("Kontroly doplněné ručně."))
        lines.append(
            str(norm.path)
            if norm.path is not None and not norm.builtin
            else tr("přibalená k aplikaci")
        )
        return "\n".join(lines)

    # --- akce -----------------------------------------------------------------

    def export_current(self) -> None:
        norm = self.current()
        if norm is None:
            return
        target, _ = QFileDialog.getSaveFileName(
            self,
            tr("Exportovat normu"),
            norm_slug(norm.info.name) + NORM_SUFFIX,
            NORM_FILTER,
        )
        if target:
            self.export_to(Path(target))

    def export_to(self, target: Path) -> Path | None:
        norm = self.current()
        if norm is None:
            return None
        try:
            export_norm(norm, target)
        except OSError as exc:
            QMessageBox.warning(
                self, tr("SpeechScope"), tr("Normu se nepodařilo uložit: {error}").format(error=exc)
            )
            return None
        self.notice.emit(tr("Norma exportována: {path}").format(path=target))
        return target

    def import_file(self) -> None:
        source, _ = QFileDialog.getOpenFileName(self, tr("Importovat normu"), "", NORM_FILTER)
        if source:
            self.import_from(Path(source))

    def import_from(self, source: Path) -> Norm | None:
        if self._folder is None:
            return None
        try:
            norm = import_norm(source, self._folder)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(
                self,
                tr("SpeechScope"),
                tr("Soubor není platná norma: {error}").format(error=exc),
            )
            return None
        self.notice.emit(tr("Norma importována: {name}").format(name=norm.info.display_name))
        self.reload(select=norm.path)
        self.norms_changed.emit()
        return norm

    def delete_current(self, *, confirm: bool = True) -> bool:
        norm = self.current()
        if norm is None or norm.builtin or norm.path is None:
            return False
        if confirm:
            answer = QMessageBox.question(
                self,
                tr("Smazat normu"),
                tr("Přesunout normu „{name}“ do Koše?\n{path}").format(
                    name=norm.info.display_name, path=norm.path
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        try:
            trash_norm(norm)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(
                self, tr("SpeechScope"), tr("Normu se nepodařilo smazat: {error}").format(error=exc)
            )
            return False
        self.notice.emit(tr("Norma je v Koši: {name}").format(name=norm.info.display_name))
        self.show_overview()
        self.reload()
        self.norms_changed.emit()
        return True

    def open_folder(self) -> None:
        if self._folder is None:
            return
        self._folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._folder)))


__all__ = ["NormsPage", "NormCard", "AgeHistogram", "format_age_range", "norm_overview"]
