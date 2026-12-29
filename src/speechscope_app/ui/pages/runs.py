"""Stránka Výsledky = dřívější Výsledky + Výpočet (31. 10. 2026).

Mockup https://claude.ai/artifact/9oecmvHjjNY99LeW3vvxZb (`docs/mockups/vysledky-vypocet/`
mimo git). Dvě obrazovky v `QStackedWidget`:

- **přehled**: nahoře „Běží a ve frontě“ (běžící dávka s průběhem, Průběh, Zrušit…,
  fronta s Vyndat), pod tím přepínač Analýzy · Hodnocení · Normy, hledání a tabulka
  běhů přes celou šířku; dvojklik (Enter) na řádek otevře detail;
- **detail**: „‹ Výsledky“, šipky na sousední běh a záložky Hodnoty · Průběh. Hodnoty
  jsou dnešní `ResultsPage`, Průběh dnešní `RunPage`, obě vložené bez nadpisu
  a bez vlastní historie (`set_embedded`).

Zdroj seznamu je skrytá historie `ResultsPage.history` (filtr, seskupení vyšetření,
mazání a přejmenování zůstávají tam a hlavní okno je má napojené); přehled ji jen
opisuje po každém `rebuilt`. Hodnoty běžícího běhu jsou neaktivní: knihovna během
běhu přepisuje `features.csv` a otevřený soubor by jí přejmenování zablokoval.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QPointF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QShortcut,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...backend import compare as cmp
from ...backend import tasks
from ...backend.history import (
    KIND_ANALYSIS,
    KIND_ASSESSMENT,
    KIND_NORM,
    KINDS,
    RunGroup,
    RunInfo,
    read_run,
)
from ...i18n import N_, Labels, tr
from .. import theme
from ..widgets.clean_table import card, cell, pill, style_table
from ..widgets.inputs import JoinedButtons
from ..widgets.menu import Menu
from ..widgets.run_history import STATUS_ROLES, Entry, _format_seconds, entry_contains
from .compare import ComparePage
from .home import QueueEntry, RecentEntry, TaskChips, queue_row
from .results import ResultsPage
from .run import RunPage

VALUES, PROGRESS = "values", "progress"
# druh položky jednotným číslem (štítek na Domů)
KIND_LABELS_ONE = Labels(
    {KIND_ANALYSIS: N_("analýza"), KIND_ASSESSMENT: N_("hodnocení"), KIND_NORM: N_("norma")}
)
NAME_MAX = 360  # nejširší sloupec s názvem běhu v px
COLUMNS = (
    tr("běh"),
    tr("úloha"),
    tr("protokol"),
    tr("nahrávky"),
    tr("stav"),
    tr("doba"),
    tr("spuštěno"),
    "",  # šipka ›
)
COL_TASK, COL_FILES, COL_STATUS, COL_WHEN, COL_CHEVRON = 1, 3, 4, 6, 7
TEXT_ROLE = Qt.ItemDataRole.UserRole + 1  # text buňky, kterou kreslí štítek
WEEKDAYS = (tr("po."), tr("út."), tr("st."), tr("čt."), tr("pá."), tr("so."), tr("ne."))
STATUS_COLORS = {
    "ok": theme.OK,
    "accent": theme.ACCENT,
    "warn": theme.WARN,
    "missing": theme.MISSING,
    "neutral": theme.MUTED,
}


def _entry_dir(entry: Entry) -> Path:
    return entry.dir if entry.dir is not None else entry.runs[0].dir


def _when(started: datetime | None, today: date | None = None) -> str:
    """Relativní datum do přehledu: „dnes 14:02“, „včera 9:40“, „čt 30. 10.“, „27. 10.“."""
    if started is None:
        return ""
    today = today or date.today()
    day = started.date()
    clock = f"{started.hour}:{started.minute:02d}"
    if day == today:
        return tr("dnes {time}").format(time=clock)
    if day == today - timedelta(days=1):
        return tr("včera {time}").format(time=clock)
    if 0 < (today - day).days < 7:
        return f"{WEEKDAYS[day.weekday()].rstrip('.')} {day.day}. {day.month}."
    if day.year != today.year:
        return f"{day.day}. {day.month}. {day.year}"
    return f"{day.day}. {day.month}."


def _cells(entry: Entry) -> list[str]:
    """Texty řádku přehledu pro běh nebo vyšetření pacienta."""
    when = _when(entry.started)
    seconds = _format_seconds(entry.seconds) if entry.seconds else ""
    if isinstance(entry, RunGroup):
        task_text = ", ".join(tasks.label(r.task) for r in entry.runs if r.task)
        files = entry.total or entry.processed
        return [
            entry.display_name,
            task_text,
            tr("starší běhy hodnocení")
            if entry.retired
            else tr("hodnocení · {done} z {n} úloh").format(done=entry.done, n=entry.task_count),
            str(files) if files else "",
            entry.status_label,
            seconds,
            when,
            "›",
        ]
    files = ""
    if entry.total:
        files = (
            f"{entry.processed}/{entry.total}"
            if entry.processed is not None and entry.processed != entry.total
            else str(entry.total)
        )
    elif entry.rows is not None:
        files = str(entry.rows)
    protocol = entry.protocol_name
    if entry.norm:
        protocol = tr("{protocol} · kontroly normy").format(protocol=protocol)
    return [
        entry.display_name,
        tasks.label(entry.task) if entry.task else "",
        protocol,
        files,
        entry.status_label,
        seconds,
        when,
        "›",
    ]


def entry_running(entry: Entry) -> bool:
    """Běh, který se počítá, nebo vyšetření s rozpracovaným plánem."""
    return entry.status == "running" or (isinstance(entry, RunGroup) and entry.in_progress)


def recent_entry(entry: Entry) -> RecentEntry:
    """Řádek „Naposledy dokončeno“ na Domů z položky historie."""
    cells = _cells(entry)
    files = tr("nahrávek: {n}").format(n=cells[3]) if cells[3] else ""
    return RecentEntry(
        title=cells[0],
        kind=KIND_LABELS_ONE.get(entry.kind, ""),
        text=" · ".join(part for part in (cells[1], files) if part),
        status=cells[4],
        role=STATUS_ROLES.get(entry.status, "neutral"),
        when=cells[6],
        key=_entry_dir(entry),
    )


class RunsPage(QWidget):
    """Přehled běhů a detail běhu se záložkami Hodnoty · Průběh."""

    queue_remove_requested = Signal(tuple)  # ✕ u řádku fronty: pozice dávek ve frontě
    detail_shown = Signal(str)  # VALUES | PROGRESS po otevření detailu (testy, hlavní okno)

    def __init__(
        self, run_page: RunPage, results_page: ResultsPage, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.run_page = run_page
        self.results_page = results_page
        self.history = results_page.history
        run_page.set_embedded()
        results_page.set_embedded()
        self._advanced = True  # bez hlavního okna vše; `set_advanced` z nastavení
        self._rows: list[Entry] = []  # řádky tabulky = položky historie v pořadí
        self._detail: Entry | None = None
        self._live_dir: Path | None = None
        self._task_run: RunInfo | None = None  # zvolená úloha vyšetření (řada úloh)
        self._tab = VALUES
        self._recorded_pending: RunInfo | None = None  # Průběh k přehrání při přepnutí
        self._open_generation = 0  # odložené otevření z přehledu; novější klik ruší starší

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 24)
        outer.setSpacing(10)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        # --- přehled -----------------------------------------------------------------------
        overview = QWidget()
        ov = QVBoxLayout(overview)
        ov.setContentsMargins(0, 0, 0, 0)
        ov.setSpacing(12)
        head = QHBoxLayout()
        title = QLabel(tr("Výsledky"))
        title.setObjectName("page_title")
        head.addWidget(title)
        self.counts = QLabel("")
        self.counts.setObjectName("muted")
        head.addWidget(self.counts)
        head.addStretch(1)
        self.refresh_btn = QPushButton(tr("Obnovit"))
        self.refresh_btn.clicked.connect(lambda: self.history.refresh())
        head.addWidget(self.refresh_btn)
        ov.addLayout(head)

        # běží a ve frontě
        self.running_card = QFrame()
        self.running_card.setObjectName("card")
        theme.set_role(self.running_card, "accent")
        rc = QVBoxLayout(self.running_card)
        rc.setContentsMargins(14, 10, 14, 10)
        rc.setSpacing(6)
        running_title = QLabel(tr("Běží a ve frontě"))
        running_title.setObjectName("section")
        rc.addWidget(running_title)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.run_title = QLabel("")
        font = self.run_title.font()
        font.setBold(True)
        self.run_title.setFont(font)
        row.addWidget(self.run_title)
        self.run_detail = QLabel("")
        self.run_detail.setObjectName("muted")
        row.addWidget(self.run_detail, 1)
        self.run_open_btn = QPushButton(tr("Průběh"))
        self.run_open_btn.clicked.connect(lambda: self.show_running())
        row.addWidget(self.run_open_btn)
        self.run_cancel_btn = QPushButton(tr("Zrušit…"))
        theme.set_role(self.run_cancel_btn, "danger")
        self.run_cancel_btn.clicked.connect(lambda: self.run_page.confirm_cancel())
        row.addWidget(self.run_cancel_btn)
        rc.addLayout(row)
        self.run_tasks = TaskChips()  # úlohy běžícího hodnocení či normy se stavem
        rc.addWidget(self.run_tasks)
        self.run_bar = QProgressBar()
        self.run_bar.setTextVisible(False)
        self.run_bar.setFixedHeight(8)
        rc.addWidget(self.run_bar)
        # fronta stejnými řádky jako na Domů (22. 12. 2026): dávky jednoho hodnocení nebo
        # normy jsou jeden řádek s úlohami jako štítky, ✕ vyndá celý řádek
        queue_head = QHBoxLayout()
        self.queue_title = QLabel("")
        self.queue_title.setObjectName("muted")
        queue_head.addWidget(self.queue_title, 1)
        self.queue_clear_btn = QPushButton(tr("Vyprázdnit frontu"))
        self.queue_clear_btn.clicked.connect(lambda: self.run_page.queue_clear.emit())
        queue_head.addWidget(self.queue_clear_btn)
        rc.addLayout(queue_head)
        self.queue_box = QWidget()
        self.queue_rows = QVBoxLayout(self.queue_box)
        self.queue_rows.setContentsMargins(0, 0, 0, 0)
        self.queue_rows.setSpacing(0)
        rc.addWidget(self.queue_box)
        self._queue_entries: list[QueueEntry] = []
        self._queue_row_widgets: list[QWidget] = []
        self._queue_widgets = (self.queue_title, self.queue_box, self.queue_clear_btn)
        for widget in self._queue_widgets:
            widget.hide()  # fronta jen, když něco čeká (`set_queue`)
        # karta jen na výšku obsahu: s prázdným filtrem se jinak natáhla přes stránku
        self.running_card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        ov.addWidget(self.running_card)
        self.running_card.hide()

        # filtr, hledání, mazání
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.filter_group = QButtonGroup(self)
        self.filter_buttons: dict[str, QPushButton] = {}
        for kind in KINDS:
            btn = QPushButton(self.history.filter_buttons[kind].text())
            btn.setCheckable(True)
            btn.setToolTip(self.history.filter_buttons[kind].toolTip())
            btn.clicked.connect(lambda _c=False, k=kind: self.history.set_filter(k))
            self.filter_group.addButton(btn)
            self.filter_buttons[kind] = btn
        self.filter_switch = JoinedButtons(list(self.filter_buttons.values()))
        bar.addWidget(self.filter_switch)
        bar.addSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("hledat běh"))
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(280)
        self.search.textChanged.connect(lambda _t: self._apply_search())
        bar.addWidget(self.search)
        bar.addStretch(1)
        # přejmenování bylo jen v pravém tlačítku a pod F2 (1. 11. 2026: nešlo najít)
        self.rename_btn = QPushButton(tr("Přejmenovat…"))
        self.rename_btn.setToolTip(tr("Název vybraného běhu (F2); složka se přejmenuje taky."))
        self.rename_btn.setEnabled(False)
        self.rename_btn.clicked.connect(lambda: self._rename_selected())
        bar.addWidget(self.rename_btn)
        self.delete_btn = QPushButton(tr("Smazat…"))
        self.delete_btn.setToolTip(
            tr("Přesune složku vybraného běhu do Koše. Nahrávek se to netýká.")
        )
        self.delete_btn.clicked.connect(self._delete_selected)
        bar.addWidget(self.delete_btn)
        ov.addLayout(bar)

        # porovnání: Ctrl+klik na víc běhů → „vybráno n · Porovnat…“ (mockup
        # https://claude.ai/artifact/LaQwfCHYfEx4kptyEDoWk3)
        self.compare_bar = QFrame()
        self.compare_bar.setObjectName("card")
        theme.set_role(self.compare_bar, "accent")
        cb = QHBoxLayout(self.compare_bar)
        cb.setContentsMargins(12, 6, 12, 6)
        cb.setSpacing(10)
        self.compare_count = QLabel("")
        bold = self.compare_count.font()
        bold.setBold(True)
        self.compare_count.setFont(bold)
        cb.addWidget(self.compare_count)
        self.compare_reason = QLabel("")
        self.compare_reason.setObjectName("muted")
        cb.addWidget(self.compare_reason, 1)
        self.compare_clear_btn = QPushButton(tr("Zrušit výběr"))
        self.compare_clear_btn.clicked.connect(lambda: self.table.clearSelection())
        cb.addWidget(self.compare_clear_btn)
        self.compare_btn = QPushButton(tr("Porovnat…"))
        theme.set_role(self.compare_btn, "primary")
        self.compare_btn.clicked.connect(lambda: self.compare_selected())
        cb.addWidget(self.compare_btn)
        ov.addWidget(self.compare_bar)
        self.compare_bar.hide()

        # uhlazená tabulka (podoba A, mockup https://claude.ai/artifact/J8iCqC36qpFSDbyip27jb6):
        # bílá karta, záhlaví malými písmeny, štítky stavu a úlohy, průběh v řádku, šipka ›
        self.table = QTableWidget()
        style_table(self.table, list(COLUMNS), selectable=True)
        header = self.table.horizontalHeader()
        # sloupce podle obsahu, volné místo až za posledním (název běhu nesmí odsunout
        # ostatní sloupce doprava); název se při délce nad NAME_MAX zkrátí
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        for col in range(1, len(COLUMNS)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_WHEN, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_CHEVRON, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(COL_CHEVRON, 32)
        header.setStretchLastSection(False)
        # víc řádků (Ctrl/Shift+klik) kvůli porovnání; jinak se chová jako jeden výběr
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.itemSelectionChanged.connect(self._update_compare_bar)
        self.table.itemSelectionChanged.connect(self._update_rename_btn)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.open_row(r))
        self.table.itemActivated.connect(lambda item: self.open_row(item.row()))
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.table, self._delete_selected)
        QShortcut(QKeySequence(Qt.Key.Key_F2), self.table, self._rename_selected)
        table_card = card(self.table)
        ov.addWidget(table_card, 1)
        self.table_card = table_card
        self.empty = QLabel(tr("Zatím žádný běh. Spusťte analýzu na stránce Analýza nahrávek."))
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ov.addWidget(self.empty, 1)  # bez řádků bere volné místo prázdný stav, ne karta běhu
        self.empty.hide()
        hint = QLabel(
            tr(
                "Dvojklik na řádek (nebo Enter) otevře běh. Pravé tlačítko: Otevřít složku, "
                "Přejmenovat…, Smazat…."
            )
        )
        hint.setObjectName("muted")
        ov.addWidget(hint)
        self.stack.addWidget(overview)

        # --- detail ------------------------------------------------------------------------
        detail = QWidget()
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(8)
        nav = QHBoxLayout()
        nav.setSpacing(8)
        self.back_btn = QPushButton(tr("‹ Výsledky"))
        self.back_btn.setFlat(True)
        self.back_btn.setToolTip(tr("Zpět na přehled běhů (Esc)"))
        self.back_btn.clicked.connect(lambda: self.show_overview())
        nav.addWidget(self.back_btn)
        # název běhu je jen tady (21. 12. 2026); karta Hodnot ho už neopakuje
        self.crumb = QLabel("")
        self.crumb.setObjectName("headline")
        nav.addWidget(self.crumb)
        # tužka kreslená v QPainter: znak ✎ se ve stylu tlačítek kreslil jako tečka
        self.rename_detail_btn = QPushButton()
        self.rename_detail_btn.setIcon(_pencil_icon())
        self.rename_detail_btn.setIconSize(QSize(18, 18))
        self.rename_detail_btn.setFlat(True)
        self.rename_detail_btn.setFixedWidth(40)
        self.rename_detail_btn.setToolTip(tr("Přejmenovat běh (F2)"))
        self.rename_detail_btn.clicked.connect(lambda: self._rename_detail())
        nav.addWidget(self.rename_detail_btn)
        nav.addStretch(1)
        self.position = QLabel("")
        self.position.setObjectName("muted")
        nav.addWidget(self.position)
        self.prev_btn = QPushButton("‹")
        self.prev_btn.setToolTip(tr("Předchozí běh"))
        self.prev_btn.setFixedWidth(40)
        self.prev_btn.clicked.connect(lambda: self.step(-1))
        self.next_btn = QPushButton("›")
        self.next_btn.setToolTip(tr("Další běh"))
        self.next_btn.setFixedWidth(40)
        self.next_btn.clicked.connect(lambda: self.step(1))
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.next_btn)
        dl.addLayout(nav)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), detail, lambda: self._escape_detail())
        QShortcut(QKeySequence(Qt.Key.Key_F2), detail, lambda: self._rename_detail())
        # řada úloh vyšetření (z ResultsPage) nad záložkami: platí pro Hodnoty i Průběh
        self.task_bar = results_page.task_bar
        old_layout = self.task_bar.parentWidget().layout() if self.task_bar.parentWidget() else None
        if old_layout is not None:
            old_layout.removeWidget(self.task_bar)
        dl.addWidget(self.task_bar)
        results_page.task_shown.connect(self._task_shown)
        results_page.compare_groups_requested.connect(self._compare_groups)
        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        self.values_tab = QPushButton(tr("Hodnoty"))
        self.progress_tab = QPushButton(tr("Průběh"))
        self.tab_group = QButtonGroup(self)
        for button, tab in ((self.values_tab, VALUES), (self.progress_tab, PROGRESS)):
            button.setCheckable(True)
            self.tab_group.addButton(button)
            button.clicked.connect(lambda _c=False, t=tab: self.set_tab(t))
            tabs.addWidget(button)
        self.tab_note = QLabel("")
        self.tab_note.setObjectName("muted")
        tabs.addSpacing(8)
        tabs.addWidget(self.tab_note, 1)
        tab_rule = QFrame()
        tab_rule.setObjectName("rule")
        tabs_box = QVBoxLayout()  # čára hned pod záložkami
        tabs_box.setSpacing(0)
        tabs_box.addLayout(tabs)
        tabs_box.addWidget(tab_rule)
        dl.addLayout(tabs_box)
        self.detail_stack = QStackedWidget()
        self.detail_stack.addWidget(results_page)
        self.detail_stack.addWidget(run_page)
        dl.addWidget(self.detail_stack, 1)
        self.stack.addWidget(detail)

        # --- porovnání -----------------------------------------------------------------------
        compare_view = QWidget()
        cl = QVBoxLayout(compare_view)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(8)
        compare_nav = QHBoxLayout()
        self.compare_back_btn = QPushButton(tr("‹ Výsledky"))
        self.compare_back_btn.setFlat(True)
        self.compare_back_btn.setToolTip(tr("Zpět na přehled běhů (Esc)"))
        self.compare_back_btn.clicked.connect(lambda: self.show_overview())
        compare_nav.addWidget(self.compare_back_btn)
        compare_nav.addStretch(1)
        cl.addLayout(compare_nav)
        self.compare_page = ComparePage()
        cl.addWidget(self.compare_page, 1)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), compare_view, lambda: self.show_overview())
        self.stack.addWidget(compare_view)

        self.history.rebuilt.connect(self.refresh_list)
        self.history.filter_changed.connect(lambda _k: self._sync_filter())
        self._sync_filter()
        self.refresh_list()

    # --- přehled -----------------------------------------------------------------------

    def in_detail(self) -> bool:
        return self.stack.currentIndex() == 1

    def tab(self) -> str:
        return self._tab

    def _empty_text(self) -> str:
        """Prázdný přehled podle filtru a hledání."""
        if self.search.text().strip():
            return tr("Hledání nic nenašlo.")
        kind = self.history.filter()
        if kind == KIND_ASSESSMENT:
            return tr("Zatím žádné hodnocení. Založte ho na stránce Domů nebo Pacienti.")
        if kind == KIND_NORM:
            return tr("Zatím žádná norma. Založte ji na stránce Normy.")
        return tr("Zatím žádný běh. Spusťte analýzu na stránce Analýza nahrávek.")

    def _sync_filter(self) -> None:
        for kind, btn in self.filter_buttons.items():
            btn.setText(self.history.filter_buttons[kind].text())
            btn.setChecked(kind == self.history.filter())
            theme.set_role(btn, "primary" if kind == self.history.filter() else "")
        self.filter_switch.refit()

    def refresh_list(self) -> None:
        """Tabulka z položek skryté historie; detail zmizelého běhu vrátí přehled."""
        self._sync_filter()
        self._rows = list(self.history.entries())
        self._live_cells: list[tuple[QProgressBar, QLabel, QTableWidgetItem]] = []
        self.table.setRowCount(len(self._rows))
        for r, entry in enumerate(self._rows):
            role = STATUS_ROLES.get(entry.status, "neutral")
            for c, text in enumerate(_cells(entry)):
                item = QTableWidgetItem(text)
                item.setData(TEXT_ROLE, text)  # text buňky i pod štítkem (hledání, testy)
                self.table.removeCellWidget(r, c)
                if c == 0:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setToolTip(str(_entry_dir(entry)))
                    if isinstance(entry, RunGroup) and entry.retired:
                        # nahrazeno přepočtem: celý řádek šedě, hodnocení už počítá s novějšími
                        item.setForeground(QColor(theme.MUTED))
                        item.setToolTip(
                            tr(
                                "Běhy, které nahradil přepočet hodnocení. Hodnocení pacienta už "
                                "počítá s novějšími běhy, tyto jdou smazat."
                            )
                            + "\n"
                            + str(_entry_dir(entry))
                        )
                elif c == COL_TASK and text:
                    item.setText("")  # pod štítkem nic viditelného, ani ve vybraném řádku
                    self.table.setCellWidget(
                        r, c, cell(*(pill(t, "neutral") for t in text.split(", ")))
                    )
                elif c == COL_STATUS:
                    item.setText("")  # pod štítkem nic viditelného, ani ve vybraném řádku
                    self.table.setCellWidget(r, c, cell(pill(text, role)))
                elif c == COL_FILES and entry.status == "running" and entry.total:
                    item.setText("")  # pod štítkem nic viditelného, ani ve vybraném řádku
                    bar = QProgressBar()
                    bar.setTextVisible(False)
                    bar.setFixedSize(56, 6)
                    bar.setRange(0, max(1, entry.total))
                    bar.setValue(entry.processed or 0)
                    count = QLabel(text)
                    self.table.setCellWidget(r, c, cell(bar, count))
                    # průběh v řádku se mění s každou nahrávkou (`set_progress`), ne až
                    # po návratu na stránku
                    self._live_cells.append((bar, count, item))
                elif c in (2, 5, COL_WHEN, COL_CHEVRON):
                    item.setForeground(QColor(theme.MUTED))
                self.table.setItem(r, c, item)
        self.empty.setText(self._empty_text())
        self.empty.setVisible(not self._rows)
        self.table_card.setVisible(bool(self._rows))
        self.table.resizeColumnToContents(0)
        self.table.setColumnWidth(0, min(NAME_MAX, self.table.columnWidth(0) + 16))
        # sloupce se štítky: šířka podle štítku, ne podle schovaného textu pod ním
        header = self.table.horizontalHeader()
        for c in (COL_TASK, COL_FILES, COL_STATUS):
            widths = [header.sectionSizeFromContents(c).width(), self.table.sizeHintForColumn(c)]
            for r in range(self.table.rowCount()):
                widget = self.table.cellWidget(r, c)
                if widget is not None:
                    widths.append(widget.sizeHint().width())
            header.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(c, max(widths) + 8)
        total = len(self.history.all_runs())
        self.counts.setText(tr("{n} běhů").format(n=total) if total else "")
        self._apply_search()
        if self._detail is not None:
            fresh = self._find(_entry_dir(self._detail))
            if fresh is not None:
                self._detail = fresh
                self._update_detail_chrome()
            elif not _entry_dir(self._detail).exists():
                self._detail = None
                self.show_overview()

    def _apply_search(self) -> None:
        needle = self.search.text().strip().lower()
        for r in range(self.table.rowCount()):
            text = " ".join(self.cell_text(r, c) for c in range(3)).lower()
            self.table.setRowHidden(r, bool(needle) and needle not in text)

    def cell_text(self, row: int, column: int) -> str:
        """Text buňky přehledu, i když ji kreslí štítek (uložený v `TEXT_ROLE`)."""
        item = self.table.item(row, column)
        return str(item.data(TEXT_ROLE) or "") if item is not None else ""

    def visible_rows(self) -> list[int]:
        return [r for r in range(self.table.rowCount()) if not self.table.isRowHidden(r)]

    def _find(self, run_dir: Path) -> Entry | None:
        return next((e for e in self._rows if entry_contains(e, run_dir)), None)

    def _row_of(self, entry: Entry | None) -> int:
        if entry is None:
            return -1
        target = _entry_dir(entry)
        return next((r for r, e in enumerate(self._rows) if entry_contains(e, target)), -1)

    def _selected_entry(self) -> Entry | None:
        row = self.table.currentRow()
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def _delete_selected(self) -> None:
        if len(self.selected_entries()) > 1:
            return  # mazání jen po jednom běhu (jako v nabídce)
        entry = self._selected_entry()
        if entry is not None and self.history.can_delete(entry):
            self.history.delete_requested.emit(entry)

    def _rename_selected(self) -> None:
        if len(self.selected_entries()) > 1:
            return
        entry = self._selected_entry()
        if self.history.can_rename(entry):
            self.history.rename_requested.emit(entry)

    def _rename_detail(self) -> None:
        """✎ a F2 v detailu: přejmenuje otevřený běh (vyšetření pacienta se nepřejmenovává)."""
        if self.history.can_rename(self._detail):
            self.history.rename_requested.emit(self._detail)

    def _menu(self, pos) -> None:  # noqa: ANN001
        row = self.table.rowAt(pos.y())
        if not 0 <= row < len(self._rows):
            return
        selected = self.selected_entries()
        if self._rows[row] not in selected or len(selected) < 2:
            self.table.selectRow(row)  # klik mimo víc vybraných běhů vybere jen tento
            selected = [self._rows[row]]
        self.context_menu(row, selected).exec(self.table.viewport().mapToGlobal(pos))

    def context_menu(self, row: int, selected: list[Entry]) -> Menu:
        """Nabídka řádku přehledu; nedostupné Porovnat ukáže důvod pod sebou."""
        entry = self._rows[row]
        menu = Menu(self)
        single = len(selected) == 1
        tip = "" if single else tr("Jen pro jeden běh.")  # víc běhů: jen Porovnat…
        if not single:
            menu.section(tr("vybráno běhů: {n}").format(n=len(selected)))
        menu.add(
            tr("Otevřít"),
            lambda: self.open_row(row),
            icon="open",
            key="Enter",
            enabled=single,
            tip=tip,
        )
        if self._advanced:  # porovnání je funkce rozšířeného režimu (Free ho nemá)
            menu.add(
                tr("Porovnat skupiny…") if len(selected) == 1 else tr("Porovnat…"),
                lambda: self.open_compare([e for e in selected if isinstance(e, RunInfo)]),
                icon="compare",
                reason=self.compare_problem(selected),
            )
        menu.addSeparator()
        menu.add(
            tr("Otevřít složku"),
            lambda: self._open_folder(entry),
            icon="folder",
            enabled=single,
            tip=tip,
        )
        if self.history.can_rename(entry):
            menu.add(
                tr("Přejmenovat…"),
                lambda: self.history.rename_requested.emit(entry),
                icon="rename",
                key="F2",
                enabled=single,
                tip=tip,
            )
        menu.addSeparator()
        menu.add(
            tr("Smazat vyšetření…") if isinstance(entry, RunGroup) else tr("Smazat běh…"),
            lambda: self.history.delete_requested.emit(entry),
            icon="delete",
            key="Delete",
            danger=True,
            enabled=single,
            tip=tip,
            reason="" if self.history.can_delete(entry) or not single else tr("běh právě běží"),
        )
        return menu

    @staticmethod
    def _open_folder(entry: Entry) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(_entry_dir(entry))))

    # --- běží a ve frontě --------------------------------------------------------------

    def set_running(
        self,
        title: str,
        detail: str,
        run_dir: Path | None,
        chips: tuple[tuple[str, str], ...] = (),
        summary: str = "",
    ) -> None:
        """Běžící výpočet; u hodnocení či normy s víc úlohami štítky úloh a souhrn celku."""
        self._live_dir = run_dir
        self.run_title.setText(title)
        self.run_detail.setText(detail)
        self.run_tasks.set(chips, summary)
        self.run_cancel_btn.setEnabled(True)
        self.run_open_btn.setEnabled(True)
        self.running_card.show()
        self._update_detail_chrome()

    def set_progress(
        self, done: int, total: int, overall: tuple[int, int] | None = None
    ) -> None:
        """Postup běžící dávky; `overall` = nahrávky celého hodnocení či normy pro pruh
        nahoře (řádek běhu v tabulce ukazuje dál svou dávku)."""
        bar_done, bar_total = overall or (done, total)
        self.run_bar.setRange(0, max(1, bar_total))
        self.run_bar.setValue(bar_done)
        text = f"{done}/{total}" if done != total else str(total)
        for bar, count, item in getattr(self, "_live_cells", []):
            bar.setRange(0, max(1, total))
            bar.setValue(done)
            count.setText(text)
            item.setData(TEXT_ROLE, text)

    def clear_running(self) -> None:
        self._live_dir = None
        self.run_title.setText("")
        self.run_detail.setText(tr("nic neběží"))
        self.run_tasks.set(())
        self.run_bar.setValue(0)
        self.run_cancel_btn.setEnabled(False)
        self.run_open_btn.setEnabled(False)
        self.running_card.setVisible(bool(self._queue_entries))
        self._update_detail_chrome()

    def set_queue(self, entries: list[QueueEntry]) -> None:
        """Čekající dávky po řádcích jako na Domů (jeden řádek na hodnocení nebo normu)."""
        if entries != self._queue_entries:
            self._queue_entries = list(entries)
            for widget in self._queue_row_widgets:
                widget.hide()  # deleteLater maže až z fronty událostí, napřed skrýt
                widget.deleteLater()
            self._queue_row_widgets = []
            for number, entry in enumerate(entries, start=1):
                row = queue_row(
                    number, entry, lambda indices: self.queue_remove_requested.emit(indices)
                )
                self.queue_rows.addWidget(row)
                self._queue_row_widgets.append(row)
            # počet řádků, ne dávek: hodnocení se čtyřmi úlohami je ve frontě jednou
            self.queue_title.setText(tr("Ve frontě · {n}").format(n=len(entries)))
        for widget in self._queue_widgets:
            widget.setVisible(bool(entries))
        self.running_card.setVisible(bool(entries) or self._live_dir is not None)

    def queue_names(self) -> list[str]:
        """Názvy řádků fronty (pro testy)."""
        return [w.findChild(QLabel, "queue_name").text() for w in self._queue_row_widgets]

    def live_dir(self) -> Path | None:
        return self._live_dir if self.run_page.runner.running else None

    # --- detail ------------------------------------------------------------------------

    def _is_live(self, entry: Entry | None) -> bool:
        live = self.live_dir()
        if entry is None or live is None:
            return False
        if isinstance(entry, RunGroup) and self._task_run is not None:
            return self._task_run.dir == live  # u vyšetření rozhoduje zvolená úloha
        return entry_contains(entry, live)

    def task_run(self) -> RunInfo | None:
        return self._task_run

    def _task_shown(self, run: RunInfo) -> None:
        """Klik na úlohu vyšetření: Hodnoty i Průběh ukazují tutéž úlohu."""
        if not isinstance(self._detail, RunGroup) or not self._detail.contains(run.dir):
            return
        self._task_run = run
        self._defer_recorded(run)
        if self._tab == VALUES and self._is_live(self._detail):
            self.set_tab(PROGRESS)
        else:
            self._update_detail_chrome()

    def open_row(self, row: int, tab: str | None = None) -> None:
        """Klik nebo Enter v přehledu (i ‹ › v detailu): hned přepnout, načíst až potom.

        Na pomalém počítači klik okamžitě ukáže detail s „Načítám…“ a tabulka se načte
        v dalším kroku smyčky událostí (31. 10. 2026, varianta A, bez vláken). Ostatní
        cesty (z Pacientů, po dávce) otevírají synchronně přes `open_entry`.
        """
        if not 0 <= row < len(self._rows):
            return
        entry = self._rows[row]
        self._open_generation += 1
        generation = self._open_generation
        self._detail = entry
        self._task_run = None
        self._recorded_pending = None  # Průběh předchozího běhu už nepatří
        self.table.selectRow(row)
        if not self._is_live(entry):
            self.results_page.show_loading(entry.display_name)
        self.stack.setCurrentIndex(1)
        self.set_tab(tab or (PROGRESS if self._is_live(entry) else VALUES))
        QTimer.singleShot(0, lambda: self._finish_open(generation, entry, tab))

    def _finish_open(self, generation: int, entry: Entry, tab: str | None) -> None:
        if generation != self._open_generation or not self.in_detail():
            return  # mezitím jiný klik, nebo zpět na přehled
        self.open_entry(entry, tab or self._tab)

    def loading(self) -> bool:
        """Pro testy: čeká odložené otevření z přehledu?"""
        return self.results_page.summary.text() == tr("Načítám…")

    def open_entry(self, entry: Entry, tab: str | None = None, prefer: Path | None = None) -> None:
        """Detail běhu: Hodnoty z `ResultsPage`, Průběh z `RunPage` (přehrání z events)."""
        self._open_generation += 1  # synchronní otevření ruší odložené z přehledu
        row = self._row_of(entry)
        self._detail = entry
        self._task_run = None
        if row >= 0 and self.history.current_row() != row:
            self.history.select_row(row)  # ResultsPage.show_run (u vyšetření task_shown)
        else:
            self.results_page.show_run(entry)
        if isinstance(entry, RunGroup) and prefer is not None and entry.contains(prefer):
            self.results_page._show_group(entry, prefer)  # konkrétní úloha vyšetření
        if not isinstance(entry, RunGroup):
            self._defer_recorded(entry)
        if row >= 0:
            self.table.selectRow(row)
        self.stack.setCurrentIndex(1)
        self.set_tab(tab or (PROGRESS if self._is_live(entry) else VALUES))

    def open_run(self, run_dir: Path, tab: str | None = None) -> bool:
        """Detail běhu podle složky (z Hodnocení, po dávce); přepne filtr, je-li třeba."""
        if not self.history.select_dir(run_dir):
            self.history.refresh(select=run_dir)
            if not self.history.select_dir(run_dir):
                return False
        entry = self._find(run_dir) or self.history.current()
        if entry is None:
            return False
        self.open_entry(entry, tab, prefer=run_dir)
        return True

    def show_running(self, run_dir: Path | None = None) -> None:
        """Detail běžícího běhu na Průběhu (Spustit, pruh „právě běží“ na Domů)."""
        target = run_dir or self._live_dir
        if target is not None:
            entry = self._find(target)
            if entry is None:
                self.history.refresh(select=target)
                entry = self._find(target)
            if entry is not None:
                self.open_entry(entry, PROGRESS)
                return
        self.stack.setCurrentIndex(1)
        self.set_tab(PROGRESS)

    def show_values(self) -> None:
        """Po dávce: detail běhu, jehož tabulku Výsledky právě načetly, na Hodnotách."""
        current = self.results_page.current_dir()
        entry = self._find(current) if current is not None else None
        if entry is not None:
            self._detail = entry
            row = self._row_of(entry)
            if row >= 0:
                self.table.selectRow(row)
        self.stack.setCurrentIndex(1)
        self.set_tab(VALUES)

    def show_overview(self) -> None:
        self._open_generation += 1  # rozdělané otevření se už nedokončí
        self.stack.setCurrentIndex(0)

    # --- porovnání ---------------------------------------------------------------------

    def selected_entries(self) -> list[Entry]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self._rows[r] for r in rows if 0 <= r < len(self._rows)]

    def compare_problem(self, entries: list[Entry]) -> str:
        """Proč vybrané běhy nejde porovnat; prázdné = jde."""
        if any(isinstance(e, RunGroup) for e in entries):
            return tr("vyšetření pacienta nejde porovnat, vyberte jednotlivé běhy")
        runs = [e for e in entries if isinstance(e, RunInfo)]
        if any(r.status == "running" or not r.rows or r.prepare for r in runs):
            return tr("vyberte hotové běhy s tabulkou výsledků")
        problem = cmp.task_problem(runs)
        if problem:
            return problem
        if len(runs) == 1:
            try:
                columns = cmp.group_columns([cmp.read_table(runs[0])])
            except (OSError, ValueError):
                columns = {}
            if not columns:
                return tr("jeden běh jde porovnat jen podle sloupce skupiny, tento ho nemá")
        return ""

    def _update_rename_btn(self) -> None:
        selected = self.selected_entries()
        self.rename_btn.setEnabled(len(selected) == 1 and self.history.can_rename(selected[0]))
        self.rename_btn.setToolTip(
            tr("Vyšetření pacienta se jmenuje podle pacienta.")
            if len(selected) == 1 and isinstance(selected[0], RunGroup)
            else tr("Název vybraného běhu (F2); složka se přejmenuje taky.")
        )

    def set_advanced(self, advanced: bool) -> None:
        """Porovnání skupin a běhů je jen v rozšířeném režimu (20. 12. 2026)."""
        self._advanced = advanced
        self.results_page.set_advanced(advanced)
        self._update_compare_bar()
        if not advanced and self.in_compare():
            self.show_overview()

    def _update_compare_bar(self) -> None:
        entries = self.selected_entries()
        # jeden běh = běžný klik; skupiny v něm přes pravé tlačítko
        show = self._advanced and len(entries) >= 2
        self.compare_bar.setVisible(show)
        if not show:
            return
        problem = self.compare_problem(entries)
        self.compare_count.setText(tr("vybráno {n}").format(n=len(entries)))
        if problem:
            self.compare_reason.setText(problem)
        else:
            mode = tr("skupiny podle běhu") if len(entries) > 1 else tr("skupiny podle sloupce")
            names = {tasks.label(e.task) for e in entries if isinstance(e, RunInfo) and e.task}
            self.compare_reason.setText(f"{', '.join(sorted(names))} · {mode}")
        self.compare_btn.setEnabled(not problem)
        self.compare_btn.setToolTip(problem)

    def compare_selected(self) -> bool:
        """Otevře porovnání vybraných běhů (Porovnat…)."""
        entries = self.selected_entries()
        if self.compare_problem(entries):
            return False
        return self.open_compare([e for e in entries if isinstance(e, RunInfo)])

    def _compare_groups(self, run_dir: Path) -> None:
        """Porovnat skupiny… z Hodnot: jeden běh, skupiny podle sloupce (group…)."""
        entry = self._find(run_dir)
        if entry is None:  # běh mimo filtr přehledu (otevřený třeba z Pacientů)
            entry = read_run(run_dir)
        if isinstance(entry, RunInfo):
            self.open_compare([entry])
        elif isinstance(entry, RunGroup):
            run = next((r for r in entry.runs if r.dir == run_dir), None)
            if run is not None:
                self.open_compare([run])

    def open_compare(self, runs: list[RunInfo]) -> bool:
        if not runs:
            return False
        self.compare_page.set_catalog(self.results_page.catalog())
        self.compare_page.set_runs(runs)
        self.stack.setCurrentIndex(2)
        return True

    def in_compare(self) -> bool:
        return self.stack.currentIndex() == 2

    def _defer_recorded(self, run: RunInfo) -> None:
        """Průběh běhu se přehraje až na záložce Průběh, ne při každém otevření Hodnot.

        Přehrání events.jsonl u 500 nahrávek stálo ~0,2 s z každého kliknutí, i když
        uživatel Průběh neotevřel (31. 10. 2026).
        """
        self._recorded_pending = run
        if self._tab == PROGRESS and self.stack.currentIndex() == 1:
            self._show_pending_recorded()

    def _show_pending_recorded(self) -> None:
        run, self._recorded_pending = self._recorded_pending, None
        if run is not None and not self.run_page.runner.running:
            self.run_page.show_recorded(run)

    def set_tab(self, tab: str) -> None:
        if tab == VALUES and self._is_live(self._detail):
            tab = PROGRESS  # tabulka běžícího běhu se neotvírá
        if tab == PROGRESS:
            self._show_pending_recorded()
        self._tab = tab
        self.detail_stack.setCurrentWidget(self.results_page if tab == VALUES else self.run_page)
        self._update_detail_chrome()
        self.detail_shown.emit(tab)

    def _escape_detail(self) -> None:
        """Esc: napřed zavře kartu sloupce v Hodnotách, teprve pak vrátí přehled."""
        if self._tab == VALUES and self.results_page.card_key():
            self.results_page.close_card()
        else:
            self.show_overview()

    def step(self, delta: int) -> None:
        rows = self.visible_rows()
        row = self._row_of(self._detail)
        if row not in rows:
            return
        index = rows.index(row) + delta
        if 0 <= index < len(rows):
            self.open_row(rows[index])

    def relocate(self, old: Path, new: Path) -> None:
        if self._live_dir == old:
            self._live_dir = new
        # přejmenovaný otevřený běh: detail zůstane otevřený, jen na nové složce
        if isinstance(self._detail, RunInfo) and self._detail.dir == old:
            self._detail = replace(self._detail, dir=new)

    def _update_detail_chrome(self) -> None:
        entry = self._detail
        live = self._is_live(entry)
        running_other = self.run_page.runner.running and not live
        self.values_tab.setEnabled(not live)
        self.values_tab.setToolTip(
            tr("Tabulka bude po doběhnutí (soubor se během běhu nesmí otevírat).") if live else ""
        )
        self.progress_tab.setEnabled(not running_other or entry is None)
        self.progress_tab.setToolTip(
            tr("Průběh jiného běhu se ukáže, až doběhne aktuální výpočet.")
            if running_other and entry is not None
            else ""
        )
        (self.values_tab if self._tab == VALUES else self.progress_tab).setChecked(True)
        for button in (self.values_tab, self.progress_tab):
            theme.set_role(button, "tab")
        if live:
            self.tab_note.setText(tr("běží, tabulka hodnot bude po doběhnutí"))
        elif running_other and self._tab == PROGRESS and entry is not None:
            self.tab_note.setText(tr("Průběh ukazuje aktuální výpočet, ne tento běh."))
        else:
            self.tab_note.setText("")
        self.crumb.setText(entry.display_name if entry is not None else self.run_title.text())
        self.rename_detail_btn.setVisible(self.history.can_rename(entry))
        rows = self.visible_rows()
        row = self._row_of(entry)
        position = rows.index(row) if row in rows else -1
        self.position.setText(
            tr("{i} z {n}").format(i=position + 1, n=len(rows)) if position >= 0 else ""
        )
        self.prev_btn.setEnabled(position > 0)
        self.next_btn.setEnabled(0 <= position < len(rows) - 1)


def _pencil_icon() -> QIcon:
    """Tužka pro „Přejmenovat“ (čárová jako ikony lišty, barva textu)."""
    size = 36  # kreslí se dvojnásobně, ikona 18 px je ostrá i na zvětšené obrazovce
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(theme.TEXT), 3.0)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    body = QPolygonF(
        [QPointF(24, 6), QPointF(30, 12), QPointF(13, 29), QPointF(6, 30), QPointF(7, 23)]
    )
    painter.drawPolygon(body)
    painter.drawLine(QPointF(20, 10), QPointF(26, 16))
    painter.end()
    return QIcon(pixmap)


__all__ = ["PROGRESS", "VALUES", "RunsPage"]
