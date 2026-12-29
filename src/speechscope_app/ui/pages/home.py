"""Domů: první stránka nabídky, přehled výpočtů (podoba z 21. 12. 2026).

Mockup https://claude.ai/artifact/Uv6aJKJjfSXj3ePJy61Kmb, artboardy 9 a 10 (snímky
`docs/mockups/jednotny-vzhled/` mimo git). Nahoře práce, dole nastavení:

- nadpis a tlačítka Nové hodnocení… (modré) a Nová analýza…;
- žlutý pás jen při problému: prostředí (`env_problem`, text `status`, tlačítko `env_btn`)
  a norma se změněnou feature (`norm_problem`, `norm_warning`, `norms_btn`); když je vše
  v pořádku, o stavu knihovny, modelů a norem tu není nic;
- karta „Běží a ve frontě“ (`jobs_card`): „Nic se nepočítá.“ (`idle`), nebo pruh běžící
  dávky (`running`) s frontou, obojí plní hlavní okno z Výpočtu;
- karta „Naposledy dokončeno“ (`recent_card`, `set_recent`): tři poslední hotové výpočty
  s tlačítkem Otevřít;
- u spodního okraje pod čarou Nastavení dvě karty: Složky (výsledky s volným místem,
  modely) a Kontrola kvality nahrávek (Prahy…), vedle čáry Nastavení aplikace….

Dlaždice Stav a nastavení (knihovna, normy, protokoly, dimenze) a dolní lišta s Novou
normou… zmizely: totéž je v levé liště. Všude obdélníková tlačítka, žádné odkazy v textu.
Stránka sama nic nepočítá, jen volá to, co existuje.

Dokud chybí modely, je pod kartou výpočtů blok „První nastavení“: složka modelů
(návrh vedle aplikace) a složka výsledků, obojí jde změnit, a instalace modelů z balíku.
Stažení z internetu tu není (21. 12. 2026): nestáhne model DDK a klinika má dostat balík;
je jen v Prostředí v rozšířeném režimu. Po instalaci blok zmizí.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ... import __version__
from ...backend.cache import format_size, free_bytes
from ...i18n import N_, tr
from .. import theme
from ..widgets.clean_table import pill
from ..widgets.elided_label import ElidedLabel

LOW_SPACE = 6_000_000_000  # balík modelů má přes 5 GB
QUEUE_ROWS = 3  # řádků fronty na Domů; zbytek je v přehledu Výsledků


def rough_seconds(seconds: float) -> str:
    """Hrubý odhad do fronty: ~1 min, ~14 min, ~2 h 05 min."""
    minutes = max(1, int(round(seconds / 60)))
    if minutes < 60:
        return tr("~{m} min").format(m=minutes)
    if minutes % 60 == 0:
        return tr("~{h} h").format(h=minutes // 60)
    return tr("~{h} h {m:02d} min").format(h=minutes // 60, m=minutes % 60)


@dataclass(frozen=True, slots=True)
class QueueEntry:
    """Řádek fronty na Domů: jedna dávka, nebo všechny dávky jednoho hodnocení či normy."""

    title: str
    chips: tuple[str, ...] = ()  # úlohy, u analýzy „analýza · úloha“
    seconds: float | None = None  # odhad; None = neznámý
    indices: tuple[int, ...] = ()  # pozice dávek ve frontě hlavního okna
    warn: bool = False  # norma: štítek žlutě, bývá dlouhá


def queue_row(
    number: int,
    entry: QueueEntry,
    on_remove: Callable[[tuple[int, ...]], None],
    on_click: Callable[[], None] | None = None,
) -> QWidget:
    """Řádek fronty: pořadí, název, úlohy jako štítky, odhad a ✕; sdílí Domů a Výsledky."""
    row = QWidget()
    row.setMinimumHeight(40)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)
    no = QLabel(str(number))
    no.setObjectName("muted")
    no.setFixedWidth(16)
    no.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    layout.addWidget(no)
    name = QLabel(entry.title)
    name.setObjectName("queue_name")
    bold = name.font()
    bold.setBold(True)
    name.setFont(bold)
    layout.addWidget(name)
    for chip in entry.chips:
        layout.addWidget(
            pill(chip, "warn" if entry.warn else "neutral"), 0, Qt.AlignmentFlag.AlignVCenter
        )
    layout.addStretch(1)
    when = QLabel(rough_seconds(entry.seconds) if entry.seconds is not None else "")
    when.setObjectName("muted")
    layout.addWidget(when)
    remove = QPushButton("✕")
    remove.setFlat(True)
    remove.setFixedWidth(40)
    remove.setToolTip(tr("Vyndat z fronty"))
    remove.setAccessibleName(tr("Vyndat z fronty"))
    indices = entry.indices
    remove.clicked.connect(lambda: on_remove(indices))
    layout.addWidget(remove)
    if on_click is not None:
        row.mousePressEvent = lambda event: (event.accept(), on_click())  # type: ignore[method-assign]
    return row


CHIP_ROLES = {"done": "ok", "run": "accent", "wait": "neutral", "error": "missing"}
CHIP_TIPS = {
    "done": N_("hotovo"),
    "run": N_("běží"),
    "wait": N_("čeká"),
    "error": N_("skončilo chybou"),
}


class TaskChips(QWidget):
    """Úlohy běžícího hodnocení nebo normy jako štítky se stavem a souhrn vpravo.

    Jedno hodnocení je na Domů i ve Výsledcích jedna věc (29. 12. 2026, mockup
    https://claude.ai/artifact/MKkCw9UhTbfnHd1UEw1KX6): hotová úloha zeleně, běžící
    modře, čekající šedě; vpravo nahrávky a čas celého hodnocení. Bez štítků skrytý.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self._layout.addStretch(1)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        self._layout.addWidget(self.summary)
        self._chips: tuple[tuple[str, str], ...] = ()
        self._widgets: list[QLabel] = []
        self.hide()

    def set(self, chips: tuple[tuple[str, str], ...], summary: str = "") -> None:
        """`chips` = (název úlohy, stav done | run | wait | error); štítky jen při změně."""
        self.summary.setText(summary)
        if chips != self._chips:
            self._chips = chips
            for widget in self._widgets:
                widget.hide()  # deleteLater maže až z fronty událostí, napřed skrýt
                self._layout.removeWidget(widget)
                widget.deleteLater()
            self._widgets = []
            for i, (label, state) in enumerate(chips):
                chip = pill(label, CHIP_ROLES.get(state, "neutral"))
                chip.setToolTip(tr(CHIP_TIPS.get(state, "")))
                self._layout.insertWidget(i, chip, 0, Qt.AlignmentFlag.AlignVCenter)
                self._widgets.append(chip)
        self.setVisible(bool(chips))

    def chips(self) -> list[tuple[str, str]]:
        """Štítky a jejich stavy (pro testy)."""
        return list(self._chips)


@dataclass(frozen=True, slots=True)
class RecentEntry:
    """Řádek „Naposledy dokončeno“: hotový běh, vyšetření pacienta nebo norma."""

    title: str
    kind: str  # hodnocení, analýza, norma
    text: str  # úlohy a počet nahrávek
    status: str  # štítek stavu (hotovo, chyby…)
    role: str  # role štítku stavu
    when: str
    key: object = None  # co hlavní okno otevře (`recent_requested`)


class FolderRow:
    """Řádek „Modely   C:\\…\\models   [Změnit…]“ v mřížce."""

    def __init__(self, grid: QGridLayout, row: int, title: str, hint: str) -> None:
        self.title = QLabel(title)
        self.title.setObjectName("card_title")
        self.title.setToolTip(hint)
        self.path = QLabel("")
        self.path.setObjectName("muted")
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.button = QPushButton(tr("Změnit…"))
        grid.addWidget(self.title, row, 0)
        grid.addWidget(self.path, row, 1)
        grid.addWidget(self.button, row, 2)

    def set_path(self, path: Path) -> None:
        # dlouhá cesta se zkrátí uprostřed; celá je v tooltipu
        metrics = self.path.fontMetrics()
        self.path.setText(metrics.elidedText(str(path), Qt.TextElideMode.ElideMiddle, 360))
        self.path.setToolTip(str(path))


def _caps(label: QLabel) -> QLabel:
    """Šedý nadpis velkými písmeny (nadpis skupiny karet, fronta)."""
    label.setObjectName("muted")
    font = label.font()
    font.setBold(True)
    font.setCapitalization(font.Capitalization.AllUppercase)
    label.setFont(font)
    return label


def _card(title: str) -> tuple[QFrame, QVBoxLayout, QHBoxLayout]:
    """Karta s tučným nadpisem vlevo nahoře; vrátí i řádek nadpisu pro tlačítko vpravo."""
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.setSpacing(8)
    head = QHBoxLayout()
    head.setSpacing(10)
    label = QLabel(title)
    label.setObjectName("card_title")
    head.addWidget(label, 1)
    layout.addLayout(head)
    return frame, layout, head


def _problem(button: str) -> tuple[QFrame, QLabel, QPushButton]:
    """Žlutý pás s jednou větou a tlačítkem na stránku, kde se problém řeší."""
    frame = QFrame()
    frame.setObjectName("card")
    theme.set_role(frame, "warn")
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(16, 8, 12, 8)
    layout.setSpacing(12)
    text = QLabel("")
    text.setWordWrap(True)
    layout.addWidget(text, 1)
    btn = QPushButton(button)
    layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
    return frame, text, btn


class HomePage(QWidget):
    assessment_requested = Signal()  # Nové hodnocení… → stránka Hodnocení pacienta
    analysis_requested = Signal()  # Analýza nahrávek → stránka Analýza
    environment_requested = Signal()  # stránka Prostředí
    norms_requested = Signal()  # stránka Normy (varování o změněné feature)
    recent_requested = Signal(object)  # Otevřít u „Naposledy dokončeno“: klíč položky
    work_open_requested = Signal()  # složka výsledků v Průzkumníku
    quality_requested = Signal()  # dialog Prahy kontroly kvality
    settings_requested = Signal()  # dialog Nastavení
    cancel_requested = Signal()  # Zrušit… u běžící dávky (potvrzení řeší Výpočet)
    run_requested = Signal()  # stránka Výpočet (pruh „právě běží“)
    queue_requested = Signal()  # „Zobrazit vše ve Výsledcích“: přehled s frontou
    queue_remove_requested = Signal(object)  # řádek fronty ✕: indexy dávek (tuple[int, ...])
    models_dir_requested = Signal()  # uživatel chce změnit složku modelů
    work_root_requested = Signal()  # … a složku výsledků
    install_requested = Signal()  # modely ze souboru (balík)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        self.headline = QLabel(tr("Přehled"))
        self.headline.setObjectName("page_title")
        titles.addWidget(self.headline)
        head.addLayout(titles, 1)
        # obě tlačítka stejně modrá (rozhodnutí uživatele 19. 11. a znovu 21. 12. 2026)
        self.assess_btn = QPushButton(tr("Nové hodnocení…"))
        self.assess_btn.setToolTip(
            tr(
                "Nahrávky pacienta po úlohách. Výsledkem je pavouk proti normě "
                "a strom hodnot, uložený k pacientovi jako vyšetření."
            )
        )
        theme.set_role(self.assess_btn, "primary")
        self.assess_btn.clicked.connect(self.assessment_requested)
        self.start_btn = QPushButton(tr("Nová analýza…"))
        self.start_btn.setToolTip(
            tr(
                "Složka s nahrávkami, protokol a tabulka feature pro každou nahrávku. "
                "Pro studie a export do statistiky."
            )
        )
        theme.set_role(self.start_btn, "primary")
        self.start_btn.clicked.connect(self.analysis_requested)
        head.addWidget(self.assess_btn, 0, Qt.AlignmentFlag.AlignBottom)
        head.addWidget(self.start_btn, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(head)

        # --- problémy: jen když nějaký je -----------------------------------------------------
        self.env_problem, self.status, self.env_btn = _problem(tr("Prostředí"))
        self.env_btn.clicked.connect(self.environment_requested)
        layout.addWidget(self.env_problem)
        self.norm_problem, self.norm_warning, self.norms_btn = _problem(tr("Normy"))
        self.norms_btn.clicked.connect(self.norms_requested)
        layout.addWidget(self.norm_problem)
        self.norm_problem.hide()
        self.norm_warning.hide()

        # --- běží a ve frontě ----------------------------------------------------------------
        self.jobs_card, jobs_layout, _jobs_head = _card(tr("Běží a ve frontě"))
        self.idle = QLabel(tr("Nic se nepočítá."))
        self.idle.setObjectName("muted")
        jobs_layout.addWidget(self.idle)
        layout.addWidget(self.jobs_card)

        # --- právě běží ------------------------------------------------------------------
        self.running = QFrame()
        self.running.setObjectName("card")
        theme.set_role(self.running, "accent")
        self.running.setCursor(Qt.CursorShape.PointingHandCursor)
        self.running.mousePressEvent = lambda event: self.run_requested.emit()  # type: ignore[method-assign]
        running_box = QVBoxLayout(self.running)
        running_box.setContentsMargins(16, 10, 16, 10)
        running_box.setSpacing(8)
        run_layout = QHBoxLayout()
        run_layout.setSpacing(14)
        running_box.addLayout(run_layout)
        self.running_pill = QLabel(tr("právě běží"))
        self.running_pill.setObjectName("pill")
        theme.set_role(self.running_pill, "accent")
        run_layout.addWidget(self.running_pill, 0, Qt.AlignmentFlag.AlignTop)
        run_text = QVBoxLayout()
        run_text.setSpacing(4)
        run_head = QHBoxLayout()
        self.running_title = ElidedLabel("")
        self.running_title.setObjectName("card_title")
        run_head.addWidget(self.running_title, 1)
        self.running_detail = QLabel("")
        self.running_detail.setObjectName("muted")
        run_head.addWidget(self.running_detail)
        run_text.addLayout(run_head)
        self.running_tasks = TaskChips()  # úlohy běžícího hodnocení či normy se stavem
        run_text.addWidget(self.running_tasks)
        self.running_bar = QProgressBar()
        self.running_bar.setTextVisible(False)
        self.running_bar.setFixedHeight(8)
        self.running_bar.setRange(0, 0)
        run_text.addWidget(self.running_bar)
        run_layout.addLayout(run_text, 1)
        self.run_btn = QPushButton(tr("Průběh"))
        self.run_btn.clicked.connect(self.run_requested)
        run_layout.addWidget(self.run_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self.cancel_btn = QPushButton(tr("Zrušit…"))
        self.cancel_btn.setToolTip(tr("Zastaví výpočet po potvrzení; hotové nahrávky zůstanou."))
        self.cancel_btn.clicked.connect(self.cancel_requested)
        run_layout.addWidget(self.cancel_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        # fronta pod pruhem (3. 11. 2026, podoba A): nejvýš QUEUE_ROWS řádků, dávky
        # jednoho hodnocení či normy jako jeden řádek, ✕ vyndá z fronty
        self.queue_box = QWidget()
        queue_layout = QVBoxLayout(self.queue_box)
        queue_layout.setContentsMargins(0, 4, 0, 0)
        queue_layout.setSpacing(0)
        queue_head = QHBoxLayout()
        self.queue_title = _caps(QLabel(""))
        queue_head.addWidget(self.queue_title)
        queue_head.addStretch(1)
        self.queue_finish = QLabel("")
        self.queue_finish.setObjectName("muted")
        queue_head.addWidget(self.queue_finish)
        queue_layout.addLayout(queue_head)
        self.queue_rows = QVBoxLayout()
        self.queue_rows.setSpacing(0)
        queue_layout.addLayout(self.queue_rows)
        self.queue_more = QPushButton("")
        self.queue_more.clicked.connect(lambda: self.queue_requested.emit())
        queue_layout.addWidget(self.queue_more, 0, Qt.AlignmentFlag.AlignRight)
        running_box.addWidget(self.queue_box)
        self.queue_box.hide()
        self._queue_widgets: list[QWidget] = []
        self._queue_shown: list[QueueEntry] = []
        jobs_layout.addWidget(self.running)
        self.running.hide()

        # --- první nastavení (jen dokud chybí modely) ---------------------------------------
        self.setup = QFrame()
        self.setup.setObjectName("card")
        theme.set_role(self.setup, "warn")
        setup_layout = QVBoxLayout(self.setup)
        setup_layout.setContentsMargins(16, 12, 16, 12)
        setup_layout.setSpacing(8)
        setup_title = QLabel(tr("První nastavení"))
        setup_title.setObjectName("card_title")
        setup_layout.addWidget(setup_title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self.models_row = FolderRow(
            grid,
            0,
            tr("Modely"),
            tr("Kam se nainstalují modely (asi 5 GB). Návrh je složka vedle aplikace."),
        )
        self.work_row = FolderRow(
            grid,
            1,
            tr("Výsledky"),
            tr("Kam se ukládají tabulky výsledků a mezivýsledky, do složky na každý běh."),
        )
        self.models_row.button.clicked.connect(self.models_dir_requested)
        self.work_row.button.clicked.connect(self.work_root_requested)
        setup_layout.addLayout(grid)
        self.space = QLabel("")
        self.space.setObjectName("muted")
        self.space.setWordWrap(True)
        setup_layout.addWidget(self.space)
        self.setup_note = QLabel("")
        self.setup_note.setWordWrap(True)
        setup_layout.addWidget(self.setup_note)
        setup_buttons = QHBoxLayout()
        self.done_btn = QPushButton(tr("Hotovo"))
        self.done_btn.setToolTip(tr("Schová tento blok; složky i modely jdou změnit v Prostředí."))
        self.done_btn.clicked.connect(self.dismiss_setup)
        setup_buttons.addWidget(self.done_btn)
        setup_buttons.addStretch(1)
        self.install_btn = QPushButton(tr("Modely ze souboru…"))
        theme.set_role(self.install_btn, "primary")
        self.install_btn.clicked.connect(self.install_requested)
        setup_buttons.addWidget(self.install_btn)
        setup_layout.addLayout(setup_buttons)
        layout.addWidget(self.setup)
        self.setup.hide()

        # --- naposledy dokončeno ---------------------------------------------------------------
        self.recent_card, recent_layout, recent_head = _card(tr("Naposledy dokončeno"))
        self.results_btn = QPushButton(tr("Výsledky"))
        self.results_btn.setToolTip(tr("Všechny běhy na stránce Výsledky"))
        self.results_btn.clicked.connect(lambda: self.queue_requested.emit())
        recent_head.addWidget(self.results_btn)
        self.recent_rows = QVBoxLayout()
        self.recent_rows.setSpacing(0)
        recent_layout.addLayout(self.recent_rows)
        layout.addWidget(self.recent_card)
        self.recent_card.hide()
        self._recent_widgets: list[QWidget] = []
        self._recent_shown: list[RecentEntry] = []

        layout.addStretch(1)

        # --- dole: nastavení ---------------------------------------------------------------------
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        bottom.addWidget(_caps(QLabel(tr("Nastavení"))))
        rule = QFrame()
        rule.setObjectName("rule")
        bottom.addWidget(rule, 1)
        self.version = QLabel(tr("aplikace {version}").format(version=__version__))
        self.version.setObjectName("muted")
        bottom.addWidget(self.version)
        self.settings_btn = QPushButton(tr("Nastavení aplikace…"))
        self.settings_btn.clicked.connect(self.settings_requested)
        bottom.addWidget(self.settings_btn)
        layout.addLayout(bottom)

        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.folders_card, folders_layout, _folders_head = _card(tr("Složky"))
        folders = QGridLayout()
        folders.setHorizontalSpacing(12)
        folders.setVerticalSpacing(6)
        folders.setColumnStretch(1, 1)
        work_title = QLabel(tr("Výsledky"))
        self.work_path = ElidedLabel("")
        self.work_path.setObjectName("muted")
        self.work_open_btn = QPushButton(tr("Otevřít"))
        self.work_open_btn.setToolTip(tr("Složka výsledků v Průzkumníku"))
        self.work_open_btn.clicked.connect(self.work_open_requested)
        self.work_change_btn = QPushButton(tr("Změnit…"))
        self.work_change_btn.clicked.connect(self.work_root_requested)
        models_title = QLabel(tr("Modely"))
        self.models_path = ElidedLabel("")
        self.models_path.setObjectName("muted")
        self.models_change_btn = QPushButton(tr("Změnit…"))
        self.models_change_btn.clicked.connect(self.models_dir_requested)
        for title in (work_title, models_title):
            bold = title.font()
            bold.setBold(True)
            title.setFont(bold)
        folders.addWidget(work_title, 0, 0)
        folders.addWidget(self.work_path, 0, 1)
        folders.addWidget(self.work_open_btn, 0, 2)
        folders.addWidget(self.work_change_btn, 0, 3)
        folders.addWidget(models_title, 1, 0)
        folders.addWidget(self.models_path, 1, 1, 1, 2)
        folders.addWidget(self.models_change_btn, 1, 3)
        folders_layout.addLayout(folders)
        cards.addWidget(self.folders_card, 3)

        self.quality_card, quality_layout, _quality_head = _card(tr("Kontrola kvality nahrávek"))
        quality_row = QHBoxLayout()
        quality_row.setSpacing(12)
        self.quality_text = QLabel("")
        self.quality_text.setObjectName("muted")
        self.quality_text.setWordWrap(True)
        quality_row.addWidget(self.quality_text, 1)
        self.quality_btn = QPushButton(tr("Prahy…"))
        self.quality_btn.clicked.connect(self.quality_requested)
        quality_row.addWidget(self.quality_btn, 0, Qt.AlignmentFlag.AlignTop)
        quality_layout.addLayout(quality_row)
        quality_layout.addStretch(1)
        cards.addWidget(self.quality_card, 2)
        layout.addLayout(cards)

        self._env_role = ""
        self._recommend_env = False
        self._library_ok = False
        self._models_present = False
        self._dismissed = False  # Hotovo: blok se v tomto běhu už neukáže
        self.set_state(library_ok=False, models_ok=False)

    # --- stav ------------------------------------------------------------------------

    def set_folders(self, models_dir: Path, work_root: Path) -> None:
        self.models_row.set_path(models_dir)
        self.work_row.set_path(work_root)
        self.work_path.setText(str(work_root))
        self.work_path.setToolTip(str(work_root))
        self.models_path.setText(str(models_dir))
        self.models_path.setToolTip(str(models_dir))
        free = free_bytes(models_dir)
        if free is None:
            self.space.setText("")
        elif free < LOW_SPACE:
            self.space.setText(
                tr(
                    "Na disku složky modelů je volných jen {size}; balík modelů potřebuje asi 6 GB."
                ).format(size=format_size(free))
            )
            theme.set_role(self.space, "missing")
        else:
            self.space.setText(tr("Volné místo na disku: {size}.").format(size=format_size(free)))
            theme.set_role(self.space, "")

    def set_state(self, *, library_ok: bool, models_ok: bool) -> None:
        """Laciný stav před kontrolou: je nastavená knihovna a je co v modelech."""
        self._library_ok = library_ok
        self._models_present = models_ok
        if not library_ok:
            self._recommend(True)
            self._set_status("warn", tr("Knihovna SpeechScope není nastavená."))
        elif not models_ok:
            self._recommend(True)
            self._set_status("warn", tr("Modely zatím nejsou nainstalované."))
        else:
            self._recommend(False)
            self._set_status("ok", tr("Modely jsou nainstalované, můžete začít."))
        self._show_setup(not models_ok)

    def set_report(self, report: dict[str, Any] | None) -> None:
        """Zpřesnění z `doctor --json` po kontrole na stránce Prostředí."""
        if report is None:
            self._recommend(True)
            self._set_status("missing", tr("Knihovnu se nepodařilo spustit."))
            self._show_setup(True)
        elif report.get("all_ready"):
            self._recommend(False)
            self._set_status("ok", tr("Prostředí zkontrolováno, vše je připravené."))
            self._show_setup(False)
        else:
            self._recommend(True)
            self._set_status("warn", tr("V prostředí něco chybí, podívejte se na Prostředí."))
            providers = report.get("providers") or {}
            # blok má smysl, dokud není připravený některý provider; balík pro
            # kliniku nemá wavlm ani pyannote a přesto je všechno připravené
            self._models_present = all(p.get("ready") for p in providers.values())
            self._show_setup(not self._models_present)

    def recommends_environment(self) -> bool:
        return self._recommend_env

    def dismiss_setup(self) -> None:
        """Hotovo: blok pryč do dalšího startu; stav zůstane ve štítku."""
        self._dismissed = True
        self._show_setup(False)

    def set_running(
        self,
        title: str,
        detail: str,
        chips: tuple[tuple[str, str], ...] = (),
        summary: str = "",
    ) -> None:
        """Pruh „právě běží“: název a postup; fronta je pod ním (`set_queue`).

        U hodnocení nebo normy s víc úlohami jsou `chips` úlohy se stavem a `summary`
        nahrávky a čas celého hodnocení; běžný běh je nemá."""
        self.running_title.setText(title)
        self.running_detail.setText(detail)
        self.running_tasks.set(chips, summary)
        self.idle.hide()
        self.running.show()

    def set_queue(self, entries: list[QueueEntry], finish: str = "") -> None:
        """Fronta pod pruhem „právě běží“; prázdná = jen pruh jako dřív.

        `finish` je čas, kdy bude hotovo všechno (HH:MM), prázdné = neznámý. Řádky se
        přestaví jen při změně fronty, ne po každé nahrávce běžící dávky.
        """
        self.queue_finish.setText(
            tr("vše hotovo kolem <b>{time}</b>").format(time=finish) if finish else ""
        )
        if entries == self._queue_shown:
            return
        self._queue_shown = list(entries)
        for widget in self._queue_widgets:
            widget.hide()  # deleteLater maže až z fronty událostí, napřed skrýt
            widget.deleteLater()
        self._queue_widgets = []
        self.queue_box.setVisible(bool(entries))
        if not entries:
            return
        # počet řádků, ne dávek: hodnocení se čtyřmi úlohami je ve frontě jednou
        self.queue_title.setText(tr("Ve frontě · {n}").format(n=len(entries)))
        for number, entry in enumerate(entries[:QUEUE_ROWS], start=1):
            row = self._queue_row(number, entry)
            self.queue_rows.addWidget(row)
            self._queue_widgets.append(row)
        hidden = len(entries) - QUEUE_ROWS
        self.queue_more.setText(
            tr("+{n} další · Zobrazit vše ve Výsledcích").format(n=hidden) if hidden > 0 else ""
        )
        self.queue_more.setVisible(hidden > 0)

    def queue_entries(self) -> list[QLabel]:
        """Názvy viditelných řádků fronty (pro testy)."""
        return [w.findChild(QLabel, "queue_name") for w in self._queue_widgets]

    def _queue_row(self, number: int, entry: QueueEntry) -> QWidget:
        # klik na řádek = fronta v přehledu Výsledků (ne Průběh běžící dávky)
        return queue_row(
            number,
            entry,
            lambda indices: self.queue_remove_requested.emit(indices),
            lambda: self.queue_requested.emit(),
        )

    def set_progress(self, processed: int, total: int) -> None:
        if total > 0:
            self.running_bar.setRange(0, total)
            self.running_bar.setValue(processed)
        else:
            self.running_bar.setRange(0, 0)

    def clear_running(self) -> None:
        self.running.hide()
        self.idle.show()
        self.running_bar.setRange(0, 0)

    def set_norm_warnings(self, names: list[str]) -> None:
        """Normy, kterým se od spočítání změnila feature: žlutý pás s tlačítkem Normy."""
        self.norm_problem.setVisible(bool(names))
        self.norm_warning.setVisible(bool(names))
        if names:
            self.norm_warning.setText(
                tr(
                    "Od spočítání normy {names} se v knihovně změnily feature, "
                    "přepočítejte ji na stránce Normy."
                ).format(names=", ".join(f"„{n}“" for n in names))
            )

    def set_overview(self, *, quality_custom: bool) -> None:
        """Karta Kontrola kvality: platí výchozí, nebo upravené prahy."""
        state = tr("Upravené prahy") if quality_custom else tr("Výchozí prahy")
        self.quality_text.setText(
            tr("{state} · délka, znělá část, šum (SNR), přebuzení, počet slov").format(state=state)
        )

    def set_recent(self, entries: list[RecentEntry]) -> None:
        """Naposledy dokončené výpočty (nejnovější první); prázdné = karta se schová."""
        if entries == self._recent_shown:
            return
        self._recent_shown = list(entries)
        for widget in self._recent_widgets:
            widget.hide()  # deleteLater maže až z fronty událostí, napřed skrýt
            widget.deleteLater()
        self._recent_widgets = []
        self.recent_card.setVisible(bool(entries))
        for index, entry in enumerate(entries):
            row = self._recent_row(entry, first=index == 0)
            self.recent_rows.addWidget(row)
            self._recent_widgets.append(row)

    def recent_titles(self) -> list[str]:
        """Názvy řádků „Naposledy dokončeno“ (pro testy)."""
        return [e.title for e in self._recent_shown]

    def recent_button(self, row: int) -> QPushButton:
        return self._recent_widgets[row].findChild(QPushButton, "recent_open")

    def _recent_row(self, entry: RecentEntry, *, first: bool) -> QWidget:
        row = QFrame()
        row.setObjectName("recent_row")
        border = "none" if first else f"1px solid {theme.BORDER}"
        row.setStyleSheet(f"#recent_row {{ border: none; border-top: {border}; }}")
        row.setMinimumHeight(44)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(10)
        name = ElidedLabel(entry.title)
        bold = name.font()
        bold.setBold(True)
        name.setFont(bold)
        name.setMinimumWidth(160)
        layout.addWidget(name, 2)
        layout.addWidget(pill(entry.kind, "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
        text = ElidedLabel(entry.text)
        text.setObjectName("muted")
        layout.addWidget(text, 3)
        if entry.status:
            layout.addWidget(pill(entry.status, entry.role), 0, Qt.AlignmentFlag.AlignVCenter)
        when = QLabel(entry.when)
        when.setObjectName("muted")
        layout.addWidget(when)
        open_btn = QPushButton(tr("Otevřít"))
        open_btn.setObjectName("recent_open")
        key = entry.key
        open_btn.clicked.connect(lambda: self.recent_requested.emit(key))
        layout.addWidget(open_btn)
        return row

    def _show_setup(self, shown: bool) -> None:
        shown = shown and not self._dismissed
        self.setup.setVisible(shown)
        self.install_btn.setEnabled(self._library_ok)
        if not self._library_ok:
            note = tr("Napřed je třeba v Nastavení ukázat na knihovnu SpeechScope.")
        elif self._models_present:
            note = tr("Modely jsou na místě. Blok zavřete tlačítkem Hotovo.")
        else:
            note = tr(
                "Modely zatím nejsou nainstalované. Nainstalujte je z balíku "
                "(zip z USB nebo sdíleného disku)."
            )
        self.setup_note.setText(note)

    def _recommend(self, env: bool) -> None:
        """Bez knihovny nebo modelů je modré tlačítko Prostředí, karty počkají."""
        self._recommend_env = env
        theme.set_role(self.env_btn, "primary" if env else "")

    def _set_status(self, role: str, text: str) -> None:
        """Věta o prostředí; pás je vidět jen při problému (role jiná než ok)."""
        self.status.setText(text)
        self._env_role = role
        self.env_problem.setVisible(role != "ok")

    def env_role(self) -> str:
        return self._env_role
