"""Vzhled aplikace: barvy, písmo a stylesheet.

Jeden světlý motiv nad stylem Fusion, aby okno vypadalo stejně na každém
Windows bez ohledu na systémový tmavý režim. Barvy stavů (`OK`, `MISSING`,
`NEUTRAL`) používají stránky pro tečky a štítky, ostatní widgety si vezmou
vzhled ze stylesheetu podle `objectName` a vlastnosti `role`.
"""

from __future__ import annotations

import sys

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QWidget

ACCENT = "#2563eb"
ACCENT_HOVER = "#1d4ed8"
ACCENT_SOFT = "#dbeafe"
OK = "#16a34a"
OK_SOFT = "#dcfce7"
MISSING = "#dc2626"
MISSING_SOFT = "#fee2e2"
WARN = "#d97706"
WARN_SOFT = "#fef3c7"
NEUTRAL = "#6b7280"
NEUTRAL_SOFT = "#f3f4f6"
BG = "#f4f5f7"
CARD = "#ffffff"
SELECTED = "#eff6ff"  # vybraná karta, řádek nebo dlaždice: výplň + tenký modrý rámeček
NOTICE_WARN = "#fffbeb"  # tónované upozornění (varování)
NOTICE_BAD = "#fef2f2"  # tónované upozornění (chyba)
BORDER = "#e5e7eb"
TEXT = "#1f2937"
MUTED = "#6b7280"
SIDEBAR = "#eef3fb"  # světle modrá lišta (varianta 3, 31. 10. 2026)
SIDEBAR_EDGE = "#dbe4f3"
SIDEBAR_BRAND = "#173a6b"  # barva stetoskopu v logu
SIDEBAR_MUTED = "#7c8ba5"

STYLESHEET_TEMPLATE = """
QWidget {{
    color: {TEXT};
    font-size: {base}pt;
}}
QMainWindow, QDialog, QStackedWidget > QWidget, QScrollArea, QScrollArea > QWidget > QWidget {{
    background: {BG};
}}
QMenuBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
QMenuBar::item:selected {{ background: {ACCENT_SOFT}; border-radius: 4px; }}

/* nabídky (2. 11. 2026): bílá karta, řádky ~32 px; widgets/menu.py `Menu` kreslí sám
   (ikony, stín, nebezpečné a nedostupné položky), tady jen rozměry řádků */
QMenu {{ background: {CARD}; border: 1px solid {BORDER}; padding: 6px; }}
QMenu::item {{ padding: 7px 28px 7px 12px; border-radius: 6px; color: {TEXT}; }}
QMenu::item:selected {{ background: #eff5ff; color: {ACCENT}; }}
QMenu::item:disabled {{ color: #9ca3af; background: transparent; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 6px; }}
QMenu#ssMenu {{ background: transparent; border: none; padding: 0px; }}
QMenu#ssMenu::item {{ padding: 7px 28px 7px 38px; }}
QMenu#ssMenu::separator {{ height: 11px; background: transparent; margin: 0px; }}

/* boční lišta (widgets/sidebar_nav.py kreslí položky sama) */
QWidget#sidebar {{ background: {SIDEBAR}; border-right: 1px solid {SIDEBAR_EDGE}; }}
QLabel#brand {{
    color: {SIDEBAR_BRAND}; font-size: {brand}pt; font-weight: 700; background: transparent;
}}
QLabel#brand_sub {{ color: {SIDEBAR_MUTED}; font-size: {small}pt; background: transparent; }}
QLabel#nav_section {{
    color: {SIDEBAR_MUTED}; font-size: {small}pt; font-weight: 600; letter-spacing: 1px;
    background: transparent;
}}

/* stránky */
QLabel#page_title {{ font-size: {title}pt; font-weight: 600; }}
QLabel#page_subtitle {{ color: {MUTED}; }}
QLabel#section {{ font-size: {section}pt; font-weight: 600; color: {TEXT}; margin-top: 6px; }}
QLabel#step_no, QFrame#card QLabel#step_no {{
    background: {ACCENT}; color: white; border-radius: 12px; min-width: 24px; max-width: 24px;
    min-height: 24px; max-height: 24px; font-weight: 700; qproperty-alignment: AlignCenter;
}}
QLabel#step_title {{ font-size: {step}pt; font-weight: 600; color: {TEXT}; }}
QLabel#step_hint {{ color: {MUTED}; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#headline {{ font-size: {headline}pt; font-weight: 600; }}
QLabel#card_title {{ font-weight: 600; }}

/* karty */
QFrame#card {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px;
}}
QFrame#card QLabel {{ background: transparent; border: none; }}
/* Bez barevného pruhu vlevo (21. 12. 2026, mockup jednotny-vzhled): stav nese štítek
   u názvu. Karta, která sama je upozornění, má tónované pozadí; „ok“ a „neutral“
   vypadají jako obyčejná karta. Hlavičky (StatusHeader, plain) se netónují nikdy. */
QFrame#card[role="warn"] {{ background: {NOTICE_WARN}; border: 1px solid #fcd34d; }}
QFrame#card[role="missing"] {{ background: {NOTICE_BAD}; border: 1px solid #fca5a5; }}
QFrame#card[role="accent"] {{ background: {SELECTED}; border: 1px solid #bfdbfe; }}
QFrame#card[role="selected"] {{ background: {SELECTED}; border: 1px solid {ACCENT}; }}
QFrame#card[plain="true"] {{ background: {CARD}; border: 1px solid {BORDER}; }}
/* seznam vlevo (Protokoly, Normy): řádky v jedné kartě s dělicí čarou */
QListWidget#rows {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#row {{
    background: transparent; border: none; border-bottom: 1px solid {BORDER}; border-radius: 0;
}}
QFrame#row[role="selected"] {{
    background: {SELECTED}; border: 1px solid {ACCENT}; border-radius: 6px;
}}
QFrame#row QLabel {{ background: transparent; border: none; }}
/* volba v dialogu: celá karta je přepínač */
QFrame#card[role="option"] {{ border: 1px solid {BORDER}; }}
QFrame#card[role="chosen"] {{ border: 2px solid {ACCENT}; background: #eff6ff; }}
QFrame#card[role="chosen"] QRadioButton {{ background: transparent; }}
QFrame#card QTableView, QFrame#card QTableWidget, QFrame#card QPlainTextEdit {{
    border: none; border-radius: 0; background: transparent;
}}
QFrame#card QHeaderView::section {{ background: transparent; }}
QFrame#card QTableView#frozen {{
    background: {CARD}; border-right: 1px solid {BORDER};
}}
QListWidget#cards {{ background: transparent; border: none; }}
/* řádek úlohy (widgets/task_rows.py) a souhrnný pruh pod úlohami */
QFrame#taskrow {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px;
}}
QFrame#taskrow:hover {{ border-color: #c7d2fe; }}
QFrame#taskrow[state="off"] {{ background: #f9fafb; }}
QFrame#taskrow[state="missing"] {{ background: #fef2f2; border: 1px solid #f87171; }}
QFrame#taskrow QLabel {{ background: transparent; border: none; }}
/* tabulka úloh (Analýza): řádky bez rámečku pod společným záhlavím */
QFrame#tasktable {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#taskhead {{
    background: #f3f5f8; border: none; border-bottom: 1px solid {BORDER};
    border-top-left-radius: 7px; border-top-right-radius: 7px;
}}
QFrame#taskhead QLabel {{ background: transparent; border: none; }}
QFrame#taskrow[look="table"] {{
    background: transparent; border: none; border-top: 1px solid #eceff3; border-radius: 0;
}}
QFrame#taskrow[look="table"][state="off"] {{ background: #f9fafb; }}
QFrame#taskrow[look="table"][state="missing"] {{ background: #fef2f2; }}
QFrame#summarybar {{
    background: #f8fafc; border: 1px solid {BORDER}; border-radius: 10px;
}}
QFrame#summarybar QLabel {{ background: transparent; border: none; }}

/* štítky stavu */
QLabel#pill {{ padding: 2px 9px; border-radius: 9px; font-size: {small}pt; font-weight: 600; }}
QLabel#pill[role="ok"] {{ background: {OK_SOFT}; color: {OK}; }}
QLabel#pill[role="missing"] {{ background: {MISSING_SOFT}; color: {MISSING}; }}
QLabel#pill[role="warn"] {{ background: {WARN_SOFT}; color: {WARN}; }}
QLabel#pill[role="neutral"] {{ background: {NEUTRAL_SOFT}; color: {NEUTRAL}; }}
QLabel#pill[role="accent"] {{ background: {ACCENT_SOFT}; color: {ACCENT}; }}

/* tlačítka */
QPushButton {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 14px;
}}
QPushButton:hover {{ border-color: {ACCENT}; color: {ACCENT}; }}
QPushButton:checked {{
    background: {ACCENT}; color: white; border-color: {ACCENT}; font-weight: 600;
}}
QPushButton:checked:hover {{ background: {ACCENT_HOVER}; color: white; }}
QPushButton:checked {{
    background: {ACCENT}; color: white; border-color: {ACCENT}; font-weight: 600;
}}
QPushButton:checked:hover {{ background: {ACCENT_HOVER}; color: white; }}
QPushButton:disabled {{ color: #9ca3af; background: {NEUTRAL_SOFT}; }}
QPushButton[role="primary"] {{
    background: {ACCENT}; color: white; border: none; font-weight: 600; padding: 7px 18px;
}}
QPushButton[role="primary"]:hover {{ background: {ACCENT_HOVER}; color: white; }}
QPushButton[role="primary"]:disabled {{ background: #93c5fd; color: white; }}
/* záložky pohledu (Hodnoty · Průběh): podtržený text, ne tlačítko */
QPushButton[role="tab"] {{
    background: transparent; color: {MUTED}; border: none; border-radius: 0;
    border-bottom: 2px solid transparent; padding: 6px 2px; margin-right: 14px;
}}
QPushButton[role="tab"]:hover {{ background: transparent; color: {TEXT}; }}
QPushButton[role="tab"]:checked {{
    background: transparent; color: {ACCENT}; font-weight: 600; border-bottom: 2px solid {ACCENT};
}}
QPushButton[role="tab"]:disabled {{ background: transparent; color: #9ca3af; }}
/* drobný přepínací štítek (skupiny měření nad tabulkou Hodnot) */
QPushButton[role="chip"] {{
    background: {CARD}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 13px;
    padding: 3px 12px; min-height: 0;
}}
QPushButton[role="chip"]:hover {{ background: {SELECTED}; color: {TEXT}; }}
QPushButton[role="chip"]:checked {{
    background: {SELECTED}; color: {ACCENT}; border: 1px solid {ACCENT}; font-weight: 600;
}}
QFrame#flat {{ background: transparent; border: none; }}
QFrame#rule {{ background: {BORDER}; border: none; max-height: 1px; min-height: 1px; }}
QPushButton[role="danger"] {{
    background: {MISSING}; color: white; border: none; font-weight: 600; padding: 7px 18px;
}}
QPushButton[role="danger"]:hover {{ background: #b91c1c; color: white; }}
QPushButton[role="danger"]:disabled {{ background: #fca5a5; color: white; }}

/* tabulky a stromy */
QTableView, QTreeView, QTableWidget, QTreeWidget, QPlainTextEdit, QListWidget {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 8px;
    selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
    alternate-background-color: #fafafa;
}}
QTableView::item, QTreeView::item {{ padding: 4px 6px; }}
QTableView#frozen {{ border: none; border-right: 1px solid {BORDER}; border-radius: 0; }}
QHeaderView::section {{
    background: #f9fafb; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
    padding: 6px 8px; font-weight: 600;
}}
QTableCornerButton::section {{ background: #f9fafb; border: none; }}

/* vstupy */
QLineEdit, QSpinBox, QDoubleSpinBox {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 8px;
    selection-background-color: {ACCENT}; selection-color: white;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT}; }}
/* rozbalovací seznamy (widgets/combo_style.py, mockup 31. 10. 2026): šipka, 36 px,
   otevřený seznam jako karta; řádky seznamu kreslí ComboDelegate */
QComboBox {{
    background: {CARD}; border: 1px solid #d1d5db; border-radius: 8px;
    padding: 6px 30px 6px 11px; min-height: 22px;
    selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
    combobox-popup: 0;
}}
QComboBox:hover {{ border-color: #9ca3af; }}
QComboBox:focus, QComboBox:on {{ border-color: {ACCENT}; }}
QComboBox:disabled {{ background: #f9fafb; color: #9ca3af; border-color: {BORDER}; }}
QComboBox::drop-down {{
    subcontrol-origin: padding; subcontrol-position: center right; width: 28px; border: none;
}}
QComboBox::down-arrow {{ image: url("{ARROW_DOWN}"); width: 12px; height: 12px; }}
QComboBox::down-arrow:on {{ image: url("{ARROW_UP}"); }}
QComboBox::down-arrow:disabled {{ image: url("{ARROW_OFF}"); }}
QComboBox QAbstractItemView {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; padding: 5px;
    outline: 0; color: {TEXT};
}}
QProgressBar {{
    background: {BORDER}; border: none; border-radius: 5px; height: 10px; text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #cbd5e1; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #cbd5e1; border-radius: 5px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QSplitter::handle {{ background: {BORDER}; }}
QGroupBox {{
    border: 1px solid {BORDER}; border-radius: 8px; margin-top: 12px; padding-top: 6px;
    background: {CARD};
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; }}
"""


BASE_PT = 11.0  # výchozí velikost textu; „větší“ a „největší“ jsou násobky
# „small“ je původní velikost aplikace (10 bodů)
FONT_SCALES: dict[str, float] = {"small": 10 / 11, "normal": 1.0, "large": 1.15, "largest": 1.3}


def _pt(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def stylesheet(scale: float = 1.0) -> str:
    """Stylesheet s velikostmi písma vynásobenými `scale` (1.0 = 11 bodů)."""
    from .widgets.combo_style import arrow_urls  # až s aplikací (kreslí obrázky šipek)

    base = BASE_PT * scale
    return STYLESHEET_TEMPLATE.format(
        **arrow_urls(),
        TEXT=TEXT,
        BG=BG,
        CARD=CARD,
        SELECTED=SELECTED,
        NOTICE_WARN=NOTICE_WARN,
        NOTICE_BAD=NOTICE_BAD,
        BORDER=BORDER,
        MUTED=MUTED,
        ACCENT=ACCENT,
        ACCENT_HOVER=ACCENT_HOVER,
        ACCENT_SOFT=ACCENT_SOFT,
        OK=OK,
        OK_SOFT=OK_SOFT,
        MISSING=MISSING,
        MISSING_SOFT=MISSING_SOFT,
        WARN=WARN,
        WARN_SOFT=WARN_SOFT,
        NEUTRAL=NEUTRAL,
        NEUTRAL_SOFT=NEUTRAL_SOFT,
        SIDEBAR=SIDEBAR,
        SIDEBAR_EDGE=SIDEBAR_EDGE,
        SIDEBAR_BRAND=SIDEBAR_BRAND,
        SIDEBAR_MUTED=SIDEBAR_MUTED,
        base=_pt(base),
        small=_pt(base * 0.82),
        section=_pt(base * 1.0),
        step=_pt(base * 1.18),
        headline=_pt(base * 1.23),
        brand=_pt(base * 1.2),
        title=_pt(base * 1.64),
    )


STYLESHEET = stylesheet()


def apply(app: QApplication, scale: float = 1.0) -> None:
    """Nastaví styl, paletu, písmo a stylesheet celé aplikace; `scale` násobí písmo."""
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(CARD))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#fafafa"))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(CARD))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("white"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(MUTED))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(CARD))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    app.setPalette(palette)
    font = QFont("Segoe UI" if sys.platform == "win32" else app.font().family())
    font.setPointSizeF(BASE_PT * scale)
    app.setFont(font)
    app.setStyleSheet(stylesheet(scale))
    from .widgets.combo_style import install

    install(app)  # delegát a okno seznamu pro každý QComboBox


def apply_scale(app: QApplication, scale: float) -> None:
    """Změna velikosti písma za běhu (z Nastavení), bez restartu."""
    font = app.font()
    font.setPointSizeF(BASE_PT * scale)
    app.setFont(font)
    app.setStyleSheet(stylesheet(scale))


def set_role(widget: QWidget, role: str) -> None:
    """Přepne vlastnost `role` a donutí stylesheet ji znovu vyhodnotit."""
    widget.setProperty("role", role)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()
